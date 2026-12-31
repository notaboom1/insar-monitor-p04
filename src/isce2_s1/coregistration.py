"""DEM-aware burst matching, coordinate mapping and overlap ESD refinement."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

_ESD_BLOCK_ROWS = 16

from .errors import ProcessingError, CancelledError
from .filtering import coherence
from .geometry import ecef_to_llh, geo2rdr, incidence_angle, rdr2geo
from .models import Burst, Swath
from .phase import geometric_phase, interferogram, resample_tops
from .runtime import check_cancelled
from .safe import read_burst


@dataclass
class Mapping:
    rows: np.ndarray
    columns: np.ndarray
    xyz: np.ndarray
    reference_times: np.ndarray
    reference_ranges: np.ndarray
    secondary_times: np.ndarray
    secondary_ranges: np.ndarray
    secondary_rows: np.ndarray
    secondary_columns: np.ndarray
    valid: np.ndarray
    flatten_phase: np.ndarray


def validate_pair(reference: Swath, secondary: Swath):
    names = ('platform', 'mode', 'swath', 'polarization', 'relative_orbit', 'direction')
    differing = [name for name in names if getattr(reference, name) != getattr(secondary, name)]
    if differing:
        raise ProcessingError('MIXED_STACK', 'Acquisitions differ in '+', '.join(differing))
    if reference.safe_path.resolve() == secondary.safe_path.resolve():
        raise ProcessingError('SAME_ACQUISITION', 'Reference and secondary must be different acquisitions')
    if reference.acquisition_id == secondary.acquisition_id:
        raise ProcessingError('SAME_ACQUISITION', 'Slices of one acquisition are not separate epochs')
    if reference.absolute_orbit is None or secondary.absolute_orbit is None:
        raise ProcessingError('ABSOLUTE_ORBIT_REQUIRED','Absolute orbit metadata is needed to distinguish slices from epochs')
    if reference.absolute_orbit == secondary.absolute_orbit:
        raise ProcessingError('SAME_ACQUISITION','Slices of one absolute orbit are not separate epochs')


def match_bursts(reference: Swath, secondary: Swath, dem, *, selected=None, cancelled=None):
    """Match ground footprints through the orbit, never blindly by burst index.

    The centre ground point of each reference burst is mapped into the
    secondary acquisition; closest valid centre is selected. Every requested
    reference burst needs a distinct secondary burst and range coverage.
    """
    validate_pair(reference, secondary)
    if selected is None:
        chosen = reference.bursts
    else:
        indices = tuple(selected)
        if not indices or len(set(indices)) != len(indices) or any(type(i) is not int for i in indices):
            raise ProcessingError('BURST_SELECTION', 'Select distinct zero-based reference burst indices')
        by_index = {burst.index: burst for burst in reference.bursts}
        if any(i not in by_index for i in indices):
            raise ProcessingError('BURST_SELECTION', 'Selected burst is absent from the reference')
        chosen = tuple(by_index[i] for i in sorted(indices))
    pairs, used = [], set()
    initial = secondary.bursts[len(secondary.bursts)//2].sensing_mid
    time_bounds = (min(burst.sensing_start for burst in secondary.bursts),
                   max(burst.sensing_stop for burst in secondary.bursts))
    for rb in chosen:
        check_cancelled(cancelled)
        range_mid = rb.starting_range + (rb.samples-1)*rb.range_pixel_spacing/2
        xyz, valid = rdr2geo(reference.orbit, rb.sensing_mid, range_mid, dem, cancelled=cancelled)
        if not bool(valid):
            raise ProcessingError('BURST_GEOMETRY', f'Reference burst {rb.index} centre is outside valid DEM geometry')
        time, distance, valid = geo2rdr(secondary.orbit, xyz, initial_time=initial,
                                        time_bounds=time_bounds, cancelled=cancelled)
        if not bool(valid):
            raise ProcessingError('BURST_NO_MATCH', f'No secondary orbit intersection for burst {rb.index}')
        candidates = []
        for sb in secondary.bursts:
            col = (float(distance)-sb.starting_range)/sb.range_pixel_spacing
            if sb.sensing_start <= time <= sb.sensing_stop and 0 <= col <= sb.samples-1:
                score = abs(float(time)-sb.sensing_mid)/max(sb.azimuth_interval*sb.lines, 1e-12)
                candidates.append((score, sb.index, sb))
        candidates.sort(key=lambda item: item[:2])
        if not candidates or candidates[0][1] in used:
            raise ProcessingError('BURST_NO_MATCH', f'No unique overlapping secondary burst for {rb.index}')
        if len(candidates)>1 and abs(candidates[1][0]-candidates[0][0]) < 1e-8:
            raise ProcessingError('BURST_MATCH_AMBIGUOUS', f'Two secondary burst centres match {rb.index}')
        sb = candidates[0][2]
        used.add(sb.index)
        pairs.append((rb, sb))
    return pairs


def map_to_secondary(reference, secondary, rb, sb, dem, rows, columns, *, azimuth_shift=0.,
                     cancelled=None):
    rows, columns = np.broadcast_arrays(np.asarray(rows, float), np.asarray(columns, float))
    times = rb.sensing_start + rows*rb.azimuth_interval
    ranges = rb.starting_range + columns*rb.range_pixel_spacing
    xyz, good = rdr2geo(reference.orbit, times, ranges, dem, cancelled=cancelled)
    stime, srange, secondary_good = geo2rdr(
        secondary.orbit, xyz, initial_time=sb.sensing_mid,
        time_bounds=(sb.sensing_start, sb.sensing_stop), cancelled=cancelled)
    srows = (stime-sb.sensing_start)/sb.azimuth_interval + azimuth_shift
    scols = (srange-sb.starting_range)/sb.range_pixel_spacing
    good &= secondary_good & np.isfinite(srows) & np.isfinite(scols)
    good &= (rows >= 0) & (rows <= rb.lines-1) & (columns >= 0) & (columns <= rb.samples-1)
    good &= (srows >= 0) & (srows <= sb.lines-1) & (scols >= 0) & (scols <= sb.samples-1)
    flat = geometric_phase(ranges, srange, rb.wavelength, sb.wavelength)
    return Mapping(rows, columns, xyz, times, ranges, stime, srange,
                   srows, scols, good, flat)


def sample_burst(swath, burst, rows, columns, *, half_width=4, backend='auto', max_source_pixels=8_000_000,
                 resampling_kernel='lanczos', memory_limit_mb=256, cancelled=None):
    """Read just required strips, then TOPS-resample a bounded source tile."""
    if cancelled is not None and cancelled():
        raise CancelledError()
    rows, columns = np.broadcast_arrays(np.asarray(rows, float), np.asarray(columns, float))
    in_bounds = (np.isfinite(rows) & np.isfinite(columns) & (rows >= 0) &
                 (rows <= burst.lines-1) & (columns >= 0) & (columns <= burst.samples-1))
    if not in_bounds.any():
        return np.zeros(rows.shape, np.complex64), np.zeros(rows.shape, bool)
    start = max(0, int(np.floor(rows[in_bounds].min()))-half_width-1)
    stop = min(burst.lines, int(np.ceil(rows[in_bounds].max()))+half_width+2)
    left = max(0, int(np.floor(columns[in_bounds].min()))-half_width-1)
    right = min(burst.samples, int(np.ceil(columns[in_bounds].max()))+half_width+2)
    if (stop-start)*(right-left) > max_source_pixels:
        raise ProcessingError('SOURCE_TILE_RESOURCE_LIMIT', 'Mapped secondary tile exceeds the memory budget; reduce tile_rows')
    data, valid = read_burst(burst, start, stop, col_start=left, col_stop=right)
    _, velocity = swath.orbit.interpolate(burst.sensing_mid)
    values, mask = resample_tops(data, burst, float(np.linalg.norm(velocity)),
        np.where(in_bounds, rows, np.nan), np.where(in_bounds, columns, np.nan),
        valid_mask=valid, row_offset=start, column_offset=left, half_width=half_width, backend=backend,
        resampling_kernel=resampling_kernel,memory_limit_mb=memory_limit_mb,cancelled=cancelled)
    return values, mask & in_bounds


def _sample_esd_offsets(swath, burst, rows, columns, epsilon, sampling):
    """Share a source tile when possible, preserving the per-query resource limit."""
    offsets = np.array([-epsilon, 0., epsilon])[:, None, None]
    try:
        return sample_burst(swath, burst, rows[None, ...]+offsets, columns[None, ...], **sampling)
    except ProcessingError as exc:
        if exc.code not in {'SOURCE_TILE_RESOURCE_LIMIT', 'COMPAT_MEMORY'}:
            raise
        # A combined tile can exceed the budget even when individual queries fit.
        samples = [sample_burst(swath, burst, rows+offset, columns, **sampling)
                   for offset in (-epsilon, 0., epsilon)]
        return np.stack([value for value, _ in samples]), np.stack([mask for _, mask in samples])


def mapping_geometry(reference, secondary, mapping, *, cancelled=None):
    """Return geographic lookup, LOS angles and signed perpendicular baseline.

    azimuthAngle is ground-to-satellite LOS, anti-clockwise from north, as used
    by MintPy. It is not satellite heading. No shadow/layover mask is invented.
    """
    check_cancelled(cancelled)
    m = mapping
    lat, lon, height = ecef_to_llh(m.xyz)
    rt = np.where(m.valid, m.reference_times, reference.orbit.times[0])
    st = np.where(m.valid, m.secondary_times, secondary.orbit.times[0])
    rp, rv = reference.orbit.interpolate(rt)
    sp, _ = secondary.orbit.interpolate(st)
    toward = rp - m.xyz
    with np.errstate(invalid='ignore', divide='ignore'):
        toward /= np.linalg.norm(toward, axis=-1)[..., None]
        along = rv/np.linalg.norm(rv, axis=-1)[..., None]
    baseline=sp-rp
    outward=-toward
    parallel=np.sum(baseline*outward,axis=-1)
    sign=np.sign(np.sum(np.cross(outward,baseline)*rv,axis=-1))
    bperp=sign*np.sqrt(np.maximum(0,np.sum(baseline*baseline,axis=-1)-parallel*parallel))
    phi, lam = np.deg2rad(lat), np.deg2rad(lon)
    east = np.stack((-np.sin(lam), np.cos(lam), np.zeros_like(lam)), axis=-1)
    north = np.stack((-np.sin(phi)*np.cos(lam), -np.sin(phi)*np.sin(lam), np.cos(phi)), axis=-1)
    azimuth = -np.rad2deg(np.arctan2(np.sum(toward*east, axis=-1), np.sum(toward*north, axis=-1)))
    inc = incidence_angle(reference.orbit, rt, m.xyz, cancelled=cancelled)
    return {name: np.where(m.valid, value, np.nan) for name, value in {
        'latitude': lat, 'longitude': lon, 'height': height,
        'incidenceAngle': inc, 'azimuthAngle': azimuth, 'bperp': bperp}.items()}


def _esd_roi_mask(roi, mapping, bottom_rows, bottom_columns):
    """Require common overlap support inside the selected reference area."""
    from .pixel_roi import inside
    if roi['space'] == 'radar':
        return (inside(roi, mapping.rows, mapping.columns, None, None)
                & inside(roi, bottom_rows, bottom_columns, None, None))
    lat, lon, _ = ecef_to_llh(mapping.xyz)
    return inside(roi, mapping.rows, mapping.columns, lat, lon)


def refine_esd(reference, secondary, matches, dem, *, maximum_shift=.1,
               minimum_coherence=.3, min_samples=32, half_width=4, backend='auto',
               range_step=16, azimuth_step=4, max_samples=200_000,
               cancelled=None, progress=None, applied_shift=0.,resampling_kernel='lanczos',
               memory_limit_mb=256, pixel_roi=None):
    """Estimate a global secondary sampling correction from actual burst overlaps.

    For each overlap both observations are sampled onto one reference time/range
    grid. ESD sensitivity is the symmetric finite-difference derivative of the
    actual resampled double-difference, not a guessed frequency separation.
    The caller supplies a coarse-alignment prior narrower than half a cycle;
    this routine refuses ambiguity or missing overlap support.
    """
    from .esd import estimate_esd, esd_preflight
    if pixel_roi is not None:
        from .pixel_roi import normalize_roi
        pixel_roi = normalize_roi(pixel_roi)
    if len(matches) < 2:
        raise ProcessingError('ESD_OVERLAP_REQUIRED', 'ESD requires at least two matching adjacent bursts; explicitly choose geometry for single-burst processing')
    if range_step < 1 or azimuth_step < 1 or max_samples < min_samples:
        raise ProcessingError('ESD_CONFIG', 'Invalid ESD sampling budget')
    total = 0
    accumulated = []
    support_counts = dict(reference_mapping=0, common_slc=0, roi_common=0,
                          derivative_support=0, coherence_support=0)
    eps = .002
    sampling = dict(half_width=half_width, backend=backend,
                    resampling_kernel=resampling_kernel, memory_limit_mb=memory_limit_mb,
                    cancelled=cancelled, max_source_pixels=max(1, memory_limit_mb*1024**2//64))
    for (rtop, stop), (rbot, sbot) in zip(matches, matches[1:]):
        if cancelled is not None and cancelled():
            raise CancelledError()
        start_time = max(rtop.sensing_start, rbot.sensing_start)
        end_time = min(rtop.sensing_stop, rbot.sensing_stop)
        if end_time <= start_time:
            continue
        first = max(0, int(np.ceil((start_time-rtop.sensing_start)/rtop.azimuth_interval)))
        last = min(rtop.lines, int(np.floor((end_time-rtop.sensing_start)/rtop.azimuth_interval))+1)
        columns = np.arange(half_width+1, rtop.samples-half_width-1, range_step, dtype=float)
        all_rows = np.arange(first, last, azimuth_step, dtype=float)
        for offset in range(0, len(all_rows), _ESD_BLOCK_ROWS):
            if cancelled is not None and cancelled():
                raise CancelledError()
            # Coherence uses a 3x3 neighbourhood on the sampled grid. Include
            # one adjacent sampled row on each side, within this overlap only.
            core_stop = min(offset + _ESD_BLOCK_ROWS, len(all_rows))
            halo_start, halo_stop = max(0, offset - 1), min(len(all_rows), core_stop + 1)
            core = slice(offset - halo_start, core_stop - halo_start)
            yy, xx = np.meshgrid(all_rows[halo_start:halo_stop], columns, indexing='ij')
            if not yy.size:
                continue
            core_size = yy[core].size
            if total+core_size > max_samples:
                raise ProcessingError('ESD_RESOURCE_LIMIT', 'Overlap samples exceed budget; increase ESD strides or max_samples')
            m = map_to_secondary(reference, secondary, rtop, stop, dem, yy, xx,
                                 azimuth_shift=applied_shift, cancelled=cancelled)
            rb_rows = (m.reference_times-rbot.sensing_start)/rbot.azimuth_interval
            rb_cols = (m.reference_ranges-rbot.starting_range)/rbot.range_pixel_spacing
            sb_rows = (m.secondary_times-sbot.sensing_start)/sbot.azimuth_interval+applied_shift
            sb_cols = (m.secondary_ranges-sbot.starting_range)/sbot.range_pixel_spacing
            top_ref, a = sample_burst(reference, rtop, yy, xx, **sampling)
            bot_ref, b = sample_burst(reference, rbot, rb_rows, rb_cols, **sampling)
            # The centre and finite-difference queries share the same source
            # tile. Read and deramp it once for each secondary burst.
            top_values, top_valid = _sample_esd_offsets(secondary, stop,
                m.secondary_rows, m.secondary_columns, eps, sampling)
            bot_values, bot_valid = _sample_esd_offsets(secondary, sbot,
                sb_rows, sb_cols, eps, sampling)
            top_sec, bot_sec = top_values[1], bot_values[1]
            c, d = top_valid[1], bot_valid[1]
            good = m.valid & a & b & c & d
            support_counts['reference_mapping'] += int(np.count_nonzero(m.valid[core]))
            support_counts['common_slc'] += int(np.count_nonzero(good[core]))
            if pixel_roi is not None:
                good &= _esd_roi_mask(pixel_roi, m, rb_rows, rb_cols)
            support_counts['roi_common'] += int(np.count_nonzero(good[core]))
            top_ifg, _ = interferogram(top_ref, top_sec, valid=good, flatten_phase=m.flatten_phase)
            bot_ifg, _ = interferogram(bot_ref, bot_sec, valid=good, flatten_phase=m.flatten_phase)
            ct, ctgood = coherence(top_ref, top_sec, valid=good, window=(3,3), min_samples=3, flatten_phase=m.flatten_phase)
            cb, cbgood = coherence(bot_ref, bot_sec, valid=good, window=(3,3), min_samples=3, flatten_phase=m.flatten_phase)
            good &= top_valid[0] & bot_valid[0] & top_valid[2] & bot_valid[2]
            support_counts['derivative_support'] += int(np.count_nonzero(good[core]))
            double = [(top_ref*np.conj(top_values[i]))*np.conj(bot_ref*np.conj(bot_values[i]))
                      for i in (0, 2)]
            sensitivity = np.angle(double[1]*np.conj(double[0]))/(2*eps)
            good &= ctgood & cbgood & np.isfinite(sensitivity)
            support_counts['coherence_support'] += int(np.count_nonzero(good[core]))
            accumulated.append((top_ifg[core].ravel(), bot_ifg[core].ravel(), sensitivity[core].ravel(),
                                good[core].ravel(), np.minimum(ct,cb)[core].ravel()))
            total += core_size
        if progress:
            progress({'stage':'esd_overlap', 'burst':rtop.index, 'sampled_pixels':total})
    if not accumulated:
        raise ProcessingError('ESD_OVERLAP_REQUIRED', 'Selected bursts have no temporal overlap')
    top, bottom, sensitivity, good, coh = [np.concatenate([part[i] for part in accumulated]) for i in range(5)]
    diagnostic = esd_preflight(top, bottom, sensitivity, valid=good, coherence=coh,
        minimum_coherence=minimum_coherence, max_abs_shift=maximum_shift, min_samples=min_samples)
    diagnostic['selection_counts'] = support_counts
    if progress:
        progress({'stage': 'esd_preflight', **diagnostic,
                  'applied_shift_pixels': float(applied_shift)})
    estimate = estimate_esd(top, bottom, sensitivity, valid=good, coherence=coh,
        minimum_coherence=minimum_coherence, max_abs_shift=maximum_shift, min_samples=min_samples)
    return estimate

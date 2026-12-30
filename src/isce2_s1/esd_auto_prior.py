"""Bounded amplitude-only coarse alignment for the desktop ESD prior.

The prediction envelope is an empirical screening rule, not an independently
validated confidence bound. ESD's separate sensitivity/ambiguity gates still
apply. No overlap phase is used to select the coarse shift.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path

import numpy as np
from scipy.ndimage import map_coordinates, minimum_filter, spline_filter
from scipy.optimize import minimize
from scipy.stats import t

from .coregistration import map_to_secondary, sample_burst
from .errors import ProcessingError
from .runtime import check_cancelled, write_json
from .safe import read_burst

METHOD = "amplitude_ncc_spatial_holdout_v1"
KIND = "internal_amplitude_estimator"
# Computational search and sampling design, not a geodetic accuracy claim.
AZ_SEARCH, RANGE_SEARCH = 3, 2
PATCH_ROWS, PATCH_COLS = 48, 64
MAX_PATCHES = 16
# SARPROZ example Correl Thres; applies to amplitude patches only.
MIN_AMPLITUDE_CORRELATION = 0.3
PREDICTION_LEVEL = 0.99
RESOLUTION = 1 / 64


def _fail(message):
    raise ProcessingError("ESD_AUTO_PRIOR_UNRELIABLE", message)


def _patch_shift(reference, secondary, valid, *, min_samples):
    """Estimate the secondary-image sampling lag on one mapped patch.

    Positive lag means sampling the secondary at a larger row coordinate.
    The common support is identical for all tested shifts.
    """
    reference = np.asarray(reference, dtype=float)
    secondary = np.asarray(secondary, dtype=float)
    valid = np.asarray(valid, dtype=bool) & np.isfinite(secondary)
    py, px = AZ_SEARCH + 2, RANGE_SEARCH + 2
    h, w = reference.shape
    if secondary.shape != (h + 2*py, w + 2*px) or valid.shape != secondary.shape:
        raise ValueError("Invalid padded amplitude patch")
    support = minimum_filter(valid.astype("u1"), size=(2*py+1, 2*px+1),
                             mode="constant", cval=0)[py:py+h, px:px+w].astype(bool)
    support &= np.isfinite(reference) & (reference > 0)
    if np.count_nonzero(support) < min_samples:
        return None
    yy, xx = np.nonzero(support)
    a = np.sqrt(reference[yy, xx])
    a = a - a.mean()
    an = np.sqrt(np.sum(a * a))
    if not np.isfinite(an) or an == 0:
        return None
    image = np.sqrt(np.where(valid, np.maximum(secondary, 0), 0))
    # Cubic interpolation otherwise filters the entire patch on every
    # optimizer evaluation. Match map_coordinates' constant-mode prefilter.
    spline = spline_filter(image, order=3, mode="constant")
    coords = np.array([yy + py, xx + px], dtype=float)
    def score(offset, order):
        b = map_coordinates(spline if order == 3 else image, coords + np.asarray(offset)[:, None],
                            order=order, mode="constant", cval=0, prefilter=False)
        b -= b.mean()
        norm = np.sqrt(np.sum(b * b))
        return float(np.sum(a * b) / (an * norm)) if np.isfinite(norm) and norm > 0 else -1.0

    grid = np.array([[score((dy, dx), 1) for dx in range(-RANGE_SEARCH, RANGE_SEARCH+1)]
                     for dy in range(-AZ_SEARCH, AZ_SEARCH+1)])
    iy, ix = np.unravel_index(int(np.argmax(grid)), grid.shape)
    if iy in (0, grid.shape[0]-1) or ix in (0, grid.shape[1]-1) or grid[iy, ix] <= 0:
        return None
    # A competing non-neighbouring peak must not be numerically indistinguishable.
    yygrid, xxgrid = np.indices(grid.shape)
    other = grid[(abs(yygrid-iy)>1) | (abs(xxgrid-ix)>1)]
    if not other.size or grid[iy, ix] <= np.max(other):
        return None
    peak = np.array([iy-AZ_SEARCH, ix-RANGE_SEARCH], dtype=float)
    estimates = []
    for order in (1, 3):
        result = minimize(lambda v: -score(v, order), peak, method="Powell",
                          bounds=[(v-.75, v+.75) for v in peak],
                          options={"xtol": RESOLUTION/8, "ftol": 1e-9, "maxiter": 40})
        if not result.success or not np.all(np.isfinite(result.x)):
            return None
        estimates.append(result.x)
    raw = np.where(valid, np.maximum(secondary, 0), 0)
    matched = map_coordinates(raw, coords + estimates[1][:, None], order=3, mode="constant", cval=0)
    matched = np.maximum(matched, 0)
    target = reference[yy, xx]
    target = target - target.mean()
    matched = matched - matched.mean()
    denominator = np.linalg.norm(target) * np.linalg.norm(matched)
    amplitude_correlation = (float(np.dot(target, matched) / denominator)
                             if np.isfinite(denominator) and denominator > 0 else -1.0)
    return dict(amplitude_correlation=amplitude_correlation, azimuth=float(estimates[1][0]), range=float(estimates[1][1]),
                interpolation_difference=float(abs(estimates[1][0]-estimates[0][0])),
                range_interpolation_difference=float(abs(estimates[1][1]-estimates[0][1])),
                correlation=float(-result.fun), samples=int(support.sum()),
                integer_peak=float(grid[iy, ix]), competing_peak=float(np.max(other)))


def _patch_diagnostics(observations):
    """Retain bounded, JSON-safe evidence when an amplitude screen rejects."""
    fields = ('burst', 'row', 'column', 'samples', 'correlation', 'amplitude_correlation', 'azimuth', 'range',
              'reference_range_shift', 'range_interpolation_error')
    return [{key: (float(p[key]) if np.isfinite(p[key]) else None)
             for key in fields if key in p} for p in observations[:MAX_PATCHES]]


def _envelope(observations, max_shift, tolerance):
    """Fit on spatially alternating patches and screen on held-out patches."""
    if len(observations) < 8:
        error = ProcessingError("ESD_AUTO_PRIOR_UNRELIABLE",
            "Fewer than eight usable, spatially separated amplitude patches")
        error.esd_diagnostics = {"patch_count": len(observations), "minimum_patches": 8,
                                 "patches": _patch_diagnostics(observations)}
        raise error
    train, test = observations[::2], observations[1::2]
    values = np.array([p["secondary_shift"] for p in train], dtype=float)
    center = float(values.mean())
    spread = float(values.std(ddof=1))
    ranges = np.array([p["reference_range_shift"] for p in train], dtype=float)
    range_center = float(ranges.mean())
    range_spread = float(t.ppf((1+PREDICTION_LEVEL)/2, len(ranges)-1) * ranges.std(ddof=1)
                         * np.sqrt(1+1/len(ranges)))
    range_interpolation = float(max(p["range_interpolation_error"] for p in observations))
    range_width = range_spread + range_interpolation + RESOLUTION
    finite_range = bool(np.isfinite(range_width) and np.isfinite(range_center))
    range_nonzero = finite_range and abs(range_center) > range_width
    range_limit = finite_range and abs(range_center)+range_width >= .5
    range_holdout = finite_range and any(
        abs(p["reference_range_shift"]-range_center) > range_width for p in test)
    if not finite_range or range_nonzero or range_limit or range_holdout:
        reasons = [name for name, active in (
            ("nonfinite", not finite_range), ("nonzero_offset", range_nonzero),
            ("half_pixel_limit", range_limit), ("holdout_disagreement", range_holdout)) if active]
        error = ProcessingError("ESD_AUTO_PRIOR_UNRELIABLE",
            "Range alignment rejected (" + ", ".join(reasons) + ")")
        error.esd_diagnostics = {"range_screen": {
            "reasons": reasons, "patch_count": len(observations),
            "center_pixels": range_center if finite_range else None,
            "half_width_pixels": range_width if finite_range else None,
            "spread_term_pixels": range_spread if np.isfinite(range_spread) else None,
            "interpolation_term_pixels": range_interpolation if np.isfinite(range_interpolation) else None,
            "absolute_limit_pixels": .5, "prediction_level": PREDICTION_LEVEL},
            "patches": _patch_diagnostics(observations)}
        raise error
    model_error = max(p["interpolation_error"] for p in observations)
    # A conventional two-sided prediction interval is only an empirical screen:
    # spatial correlation and model bias can invalidate its nominal coverage.
    width = float(t.ppf((1+PREDICTION_LEVEL)/2, len(values)-1) * spread *
                  np.sqrt(1+1/len(values)) + model_error + RESOLUTION)
    if not np.isfinite(width) or width <= 0 or abs(center)+width > max_shift:
        _fail("Amplitude prediction envelope exceeds the configured ESD shift budget")
    if width <= tolerance:
        # Keep the interval wider than the requested residual tolerance.
        width = float(np.nextafter(tolerance, np.inf))
        if abs(center)+width > max_shift:
            _fail("Residual tolerance does not fit inside the ESD shift budget")
    if any(abs(p["secondary_shift"]-center)+p["interpolation_error"] > width for p in test):
        _fail("Held-out amplitude patches disagree with the coarse prediction envelope")
    return dict(center_pixels=center, half_width_pixels=width,
                training_patches=len(train), holdout_patches=len(test),
                prediction_level=PREDICTION_LEVEL, range_center=range_center, range_half_width=range_width,
                interpretation="empirical_screen_not_validated_coverage")


def estimate_pair(reference, secondary, matches, dem, config, windows=None, roi=None, cancelled=None, progress=None, sampling_attempt=0):
    """Read bounded patches within requested reference windows; never use ESD phase."""
    patch_rows, patch_cols = PATCH_ROWS, PATCH_COLS
    py, px = AZ_SEARCH+2, RANGE_SEARCH+2
    candidates = []
    for rb, sb in matches:
        y0, y1, x0, x1 = (windows or {}).get(rb.index, (0, rb.lines, 0, rb.samples))
        # Leave both the search halo and interpolation kernel inside the source.
        hy, hx = py + config.half_width + 2, px + config.half_width + 2
        if sampling_attempt == 0:
            ys = np.linspace(y0+hy, y1-hy-patch_rows, 4).astype(int)
            xs = np.linspace(x0+hx, x1-hx-patch_cols, 4).astype(int)
        elif sampling_attempt == 1:
            # Shift the grid without changing patch size, gates or search bounds.
            fractions = (np.arange(4)+0.5)/4
            ys = (y0+hy + fractions*(y1-y0-2*hy-patch_rows)).astype(int)
            xs = (x0+hx + fractions*(x1-x0-2*hx-patch_cols)).astype(int)
        else:
            raise ValueError('Only two ESD sampling attempts are supported')
        if y1-y0 < patch_rows+2*hy or x1-x0 < patch_cols+2*hx:
            continue
        for y in ys:
            for x in xs:
                candidates.append((rb, sb, int(y), int(x)))
    # Deterministic spread, with no overlapping reference patches.
    unique = []
    for rb, sb, y, x in candidates:
        if all(rb.index != b.index or y+patch_rows+2*py <= by-py or
               by+patch_rows+2*py <= y-py or x+patch_cols+2*px <= bx-px or
               bx+patch_cols+2*px <= x-px for b, _, by, bx in unique):
            unique.append((rb, sb, y, x))
    if len(unique) > MAX_PATCHES:
        unique = [unique[i] for i in np.linspace(0, len(unique)-1, MAX_PATCHES).astype(int)]
    observations = []
    correlation_rejections = []
    for index, (rb, sb, y, x) in enumerate(unique):
        check_cancelled(cancelled)
        if progress: progress(dict(stage="esd_auto_prior", completed_items=index, total_items=len(unique)))
        rows, cols = np.broadcast_arrays(np.arange(y-py, y+patch_rows+py)[:, None],
                                         np.arange(x-px, x+patch_cols+px)[None, :])
        mapping = map_to_secondary(reference, secondary, rb, sb, dem, rows, cols, cancelled=cancelled)
        support = mapping.valid.copy()
        if roi is not None:
            from .geometry import ecef_to_llh
            from .pixel_roi import inside
            lat, lon, _ = ecef_to_llh(mapping.xyz)
            support &= inside(roi, rows, cols, lat, lon)
        sec, smask = sample_burst(secondary, sb, mapping.secondary_rows, mapping.secondary_columns,
            half_width=config.half_width, backend=config.backend, resampling_kernel=config.resampling_kernel,
            memory_limit_mb=config.memory_limit_mb, cancelled=cancelled)
        ref, rmask = read_burst(rb, y, y+patch_rows, col_start=x, col_stop=x+patch_cols)
        shift = _patch_shift(np.where(rmask, abs(ref), np.nan), abs(sec),
                             smask & support, min_samples=config.esd_minimum_samples)
        if shift is None:
            continue
        if shift["amplitude_correlation"] < MIN_AMPLITUDE_CORRELATION:
            correlation_rejections.append(dict(burst=rb.index, row=y, column=x,
                correlation=shift["amplitude_correlation"]))
            continue
        # Convert reference-grid lag to secondary sampling-row units locally.
        gradient = np.diff(mapping.secondary_rows, axis=0)
        good = (mapping.valid[:-1] & mapping.valid[1:] & np.isfinite(gradient))
        if not np.any(good):
            continue
        scale = float(np.median(gradient[good]))
        cross = np.diff(mapping.secondary_rows, axis=1)
        cross_good = support[:, :-1] & support[:, 1:] & np.isfinite(cross)
        if not np.any(cross_good):
            continue
        cross_scale = float(np.median(cross[cross_good]))
        if not np.isfinite(scale) or scale <= 0:
            continue
        observations.append(dict(**shift, burst=rb.index, row=y, column=x,
            secondary_shift=shift["azimuth"]*scale + shift["range"]*cross_scale,
            interpolation_error=shift["interpolation_difference"]*scale +
                                shift["range_interpolation_difference"]*abs(cross_scale),
            reference_range_shift=shift["range"],
            range_interpolation_error=shift["range_interpolation_difference"]))
    gate = dict(metric="amplitude_pearson_ncc", minimum=MIN_AMPLITUDE_CORRELATION,
                rejected=len(correlation_rejections), patches=correlation_rejections[:MAX_PATCHES])
    try:
        result = _envelope(observations, config.esd_maximum_shift, config.esd_residual_tolerance_pixels)
    except ProcessingError as exc:
        diagnostics = getattr(exc, "esd_diagnostics", {}) or {}
        exc.esd_diagnostics = {**diagnostics, "amplitude_correlation_gate": gate}
        raise
    return {**result, "reference_acquisition_id": reference.acquisition_id,
            "secondary_acquisition_id": secondary.acquisition_id, "patches": observations,
            "candidate_patches": len(unique), "patch_shape": [patch_rows, patch_cols],
            "amplitude_correlation_gate": gate}


def make_prior(reference, secondaries, matches_by_date, dem, config, windows, evidence_path,
               *, roi=None, cancelled=None, progress=None):
    from .esd_auto_retry import resolve_pair
    reports, failures = [], []
    diagnostic_path = Path(evidence_path).with_name('esd-auto-retry.json')
    diagnostics = dict(schema_version='sarvex-esd-auto-retry/1', scientific_acceptance=False,
                       status='IN_PROGRESS', pairs=[])
    write_json(diagnostic_path, diagnostics)
    for date, secondary in secondaries:
        item = dict(reference_acquisition_id=reference.acquisition_id,
                    secondary_acquisition_id=secondary.acquisition_id, attempts=[])
        diagnostics['pairs'].append(item)
        def record_attempt(entry):
            item['attempts'].append(entry)
            write_json(diagnostic_path, diagnostics)
        def pair_progress(event):
            if progress:
                progress({**event, 'reference_acquisition_id': reference.acquisition_id,
                          'secondary_acquisition_id': secondary.acquisition_id})
        def estimate(attempt):
            def sampling_progress(event):
                pair_progress({**event, 'attempt': attempt+1})
            return estimate_pair(reference, secondary, matches_by_date[date], dem, config,
                windows=windows, roi=roi, cancelled=cancelled, progress=sampling_progress, sampling_attempt=attempt)
        try:
            reports.append(resolve_pair(reference, secondary, matches_by_date[date], dem, config, estimate,
                cancelled=cancelled, progress=pair_progress, record_attempt=record_attempt, roi=roi))
            item['status'] = 'ACCEPTED'
            write_json(diagnostic_path, diagnostics)
        except ProcessingError as exc:
            item['status'] = 'FAILED'
            item['error'] = dict(code=exc.code, message=str(exc))
            diagnostics['status'] = 'FAILED'
            write_json(diagnostic_path, diagnostics)
            if exc.code == 'ESD_AUTO_RETRY_FAILED':
                # Evaluate remaining pairs for diagnostics; a complete stack is
                # still required before any joint inversion can be published.
                failures.append(secondary.acquisition_id)
                continue
            raise ProcessingError(exc.code, f'{reference.acquisition_id} → {secondary.acquisition_id}: {exc}') from exc
    if failures:
        raise ProcessingError('ESD_AUTO_RETRY_FAILED',
            f'{len(failures)} required pair(s) rejected: {", ".join(failures)}. See esd-auto-retry.json')
    diagnostics['status'] = 'COMPLETED'
    write_json(diagnostic_path, diagnostics)
    report = dict(schema_version="sarvex-esd-amplitude-evidence/1", method=METHOD,
                  created_utc=datetime.now(timezone.utc).isoformat(),
                  scientific_acceptance=False, pairs=reports, retry_diagnostics=diagnostics)
    write_json(evidence_path, report)
    digest = hashlib.sha256(Path(evidence_path).read_bytes()).hexdigest()
    return dict(schema_version="isce2-s1-esd-prior/1", axis="secondary_azimuth_sampling_row",
                source=dict(kind=KIND, method=METHOD, reference="sha256:"+digest,
                            created_utc=report["created_utc"], evidence_path=str(Path(evidence_path).resolve())),
                pairs=[{k:p[k] for k in ("reference_acquisition_id", "secondary_acquisition_id",
                                         "center_pixels", "half_width_pixels")} for p in reports])

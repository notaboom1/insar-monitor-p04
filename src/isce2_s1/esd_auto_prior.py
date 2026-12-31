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
    if all("validation_group" in p for p in observations):
        train = [p for p in observations if p["validation_group"] % 2 == 0]
        test = [p for p in observations if p["validation_group"] % 2 == 1]
        if len(train) < 2 or not test:
            _fail("Insufficient separate spatial groups for amplitude holdout")
    else:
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
    def reject_envelope(reason):
        error = ProcessingError("ESD_AUTO_PRIOR_UNRELIABLE", reason)
        error.esd_diagnostics = dict(patch_count=len(observations), training_patches=len(train),
            holdout_patches=len(test), center_pixels=center if np.isfinite(center) else None,
            half_width_pixels=width if np.isfinite(width) else None,
            interpolation_term_pixels=model_error if np.isfinite(model_error) else None,
            maximum_shift_pixels=max_shift, patches=_patch_diagnostics(observations))
        return error
    if not np.isfinite(width) or width <= 0 or abs(center)+width > max_shift:
        raise reject_envelope("Amplitude prediction envelope exceeds the configured ESD shift budget")
    if width <= tolerance:
        # Keep the interval wider than the requested residual tolerance.
        width = float(np.nextafter(tolerance, np.inf))
        if abs(center)+width > max_shift:
            raise reject_envelope("Residual tolerance does not fit inside the ESD shift budget")
    if any(abs(p["secondary_shift"]-center)+p["interpolation_error"] > width for p in test):
        raise reject_envelope("Held-out amplitude patches disagree with the coarse prediction envelope")
    return dict(center_pixels=center, half_width_pixels=width,
                training_patches=len(train), holdout_patches=len(test),
                prediction_level=PREDICTION_LEVEL, range_center=range_center, range_half_width=range_width,
                interpretation="empirical_screen_not_validated_coverage")


def _axis_positions(start, stop, size, halo, attempt):
    """Place at most four patches with disjoint guard regions on one axis."""
    first, last = start + halo, stop - halo - size
    span = last - first
    if span < 0:
        return []
    spacing = size + 3 * (AZ_SEARCH + 2 if size == PATCH_ROWS else RANGE_SEARCH + 2)
    count = min(4, 1 + span // spacing)
    if attempt == 0:
        return np.linspace(first, last, count).round().astype(int).tolist() if count > 1 else [first + span // 2]
    # Place the same number of patches in the available slack. If there is no
    # slack, the retry has the same coordinates and is reported as such.
    slack = span - (count - 1) * spacing
    return [first + i * spacing + (i + 1) * slack // (count + 1) for i in range(count)]


def _patch_grid(matches, windows, config, attempt):
    if attempt not in (0, 1):
        raise ValueError('Only two ESD sampling attempts are supported')
    py, px = AZ_SEARCH + 2, RANGE_SEARCH + 2
    hy, hx = py + config.half_width + 2, px + config.half_width + 2
    per_burst = []
    for rb, sb in matches:
        y0, y1, x0, x1 = (windows or {}).get(rb.index, (0, rb.lines, 0, rb.samples))
        ys = _axis_positions(y0, y1, PATCH_ROWS, hy, attempt)
        xs = _axis_positions(x0, x1, PATCH_COLS, hx, attempt)
        per_burst.append([(rb, sb, y, x) for y in ys for x in xs])

    # Interleave bursts before enforcing the global budget.
    unique = []
    for i in range(max(map(len, per_burst), default=0)):
        for group in per_burst:
            if i >= len(group):
                continue
            rb, sb, y, x = group[i]
            unique.append((rb, sb, y, x))
    if len(unique) > MAX_PATCHES:
        unique = [unique[i] for i in np.linspace(0, len(unique)-1, MAX_PATCHES).round().astype(int)]
    return unique


def _geographic_patch_grid(reference, matches, dem, windows, config, roi, attempt, cancelled=None):
    """Select separated patches using reference geometry only, before reading SLCs.

    A geographic AOI can occupy a small, slanted part of its radar bounding
    rectangle. Probe a bounded set of locations to avoid spending the patch
    budget outside that footprint. These probes are only a placement heuristic.
    """
    from .geometry import ecef_to_llh, rdr2geo
    from .pixel_roi import inside

    if attempt not in (0, 1):
        raise ValueError('Only two ESD sampling attempts are supported')
    py, px = AZ_SEARCH + 2, RANGE_SEARCH + 2
    hy, hx = py + config.half_width + 2, px + config.half_width + 2
    spacing_y, spacing_x = PATCH_ROWS + 3*py, PATCH_COLS + 3*px
    candidates = []
    for rb, sb in matches:
        check_cancelled(cancelled)
        y0, y1, x0, x1 = (windows or {}).get(rb.index, (0, rb.lines, 0, rb.samples))
        def proposals(start, stop, size, halo):
            first, last = start + halo, stop - halo - size
            if last < first:
                return np.empty(0, dtype=int)
            # Offset the second lattice so the retry can examine new ground.
            fractions = (np.arange(12) + (.25 if attempt == 0 else .75)) / 12
            return np.unique(np.rint(first + fractions*(last-first)).astype(int))

        ys = proposals(max(0, y0), min(rb.lines, y1), PATCH_ROWS, hy)
        xs = proposals(max(0, x0), min(rb.samples, x1), PATCH_COLS, hx)
        if not len(ys) or not len(xs):
            candidates.append([])
            continue
        yy, xx = np.meshgrid(ys, xs, indexing='ij')
        yy, xx = yy.ravel(), xx.ravel()
        # Sample the interior that can remain after the shift-support erosion.
        dy = np.rint(np.linspace(py, PATCH_ROWS-1-py, 5)).astype(int)
        dx = np.rint(np.linspace(px, PATCH_COLS-1-px, 5)).astype(int)
        rows, cols = np.broadcast_arrays(yy[:, None, None] + dy[None, :, None],
                                         xx[:, None, None] + dx[None, None, :])
        xyz, valid = rdr2geo(reference.orbit, rb.sensing_start + rows*rb.azimuth_interval,
                             rb.starting_range + cols*rb.range_pixel_spacing, dem, cancelled=cancelled)
        lat, lon, _ = ecef_to_llh(xyz)
        valid &= inside(roi, rows, cols, lat, lon)
        valid &= ((rb.first_valid[rows] >= 0) & (cols >= rb.first_valid[rows])
                  & (cols <= rb.last_valid[rows]))
        scores = valid.mean(axis=(1, 2))
        span_y, span_x = max(1, y1-y0), max(1, x1-x0)
        candidates.append([(int(y), int(x), float(score), (y-y0)/span_y, (x-x0)/span_x)
                           for y, x, score in zip(yy, xx, scores) if score > 0])

    selected = [[] for _ in matches]
    result = []
    while len(result) < MAX_PATCHES:
        added = False
        for index, (rb, sb) in enumerate(matches):
            available = [p for p in candidates[index] if all(
                abs(p[0]-q[0]) >= spacing_y or abs(p[1]-q[1]) >= spacing_x
                for q in selected[index])]
            if not available:
                continue
            def priority(p):
                if selected[index]:
                    distance = min(np.hypot(p[3]-q[3], p[4]-q[4]) for q in selected[index])
                    return p[2] * (.25 + distance)
                target = .5 if attempt == 0 else .25
                return p[2] / (1 + np.hypot(p[3]-target, p[4]-(1-target)))
            point = max(available, key=priority)
            selected[index].append(point)
            result.append((rb, sb, point[0], point[1]))
            added = True
            if len(result) == MAX_PATCHES:
                break
        if not added:
            break
    return result


def _validation_groups(grid):
    """Keep overlapping ground support in the same training or holdout group."""
    py, px = AZ_SEARCH + 2, RANGE_SEARCH + 2
    boxes = []
    for rb, _, y, x in grid:
        if all(hasattr(rb, name) for name in ('sensing_start', 'azimuth_interval',
                                             'starting_range', 'range_pixel_spacing')):
            boxes.append((rb.sensing_start + (y-py)*rb.azimuth_interval,
                rb.sensing_start + (y+PATCH_ROWS+py)*rb.azimuth_interval,
                rb.starting_range + (x-px)*rb.range_pixel_spacing,
                rb.starting_range + (x+PATCH_COLS+px)*rb.range_pixel_spacing))
        else:
            boxes.append(None)
    parent = list(range(len(grid)))
    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for i, a in enumerate(boxes):
        for j, b in enumerate(boxes[:i]):
            if a is not None and b is not None and a[0] < b[1] and b[0] < a[1] and a[2] < b[3] and b[2] < a[3]:
                parent[root(i)] = root(j)
    labels = {}
    return [labels.setdefault(root(i), len(labels)) for i in range(len(grid))]


def estimate_pair(reference, secondary, matches, dem, config, windows=None, roi=None, cancelled=None, progress=None, sampling_attempt=0, grid_cache=None):
    """Read bounded patches within requested reference windows; never use ESD phase."""
    patch_rows, patch_cols = PATCH_ROWS, PATCH_COLS
    py, px = AZ_SEARCH+2, RANGE_SEARCH+2
    def select_grid(attempt):
        if roi is None or roi['space'] != 'wgs84':
            return _patch_grid(matches, windows, config, attempt)
        key = (tuple(rb.index for rb, _ in matches), attempt)
        if grid_cache is not None and key in grid_cache:
            coordinates = grid_cache[key]
        else:
            chosen = _geographic_patch_grid(reference, matches, dem, windows, config, roi, attempt, cancelled)
            coordinates = [(rb.index, y, x) for rb, _, y, x in chosen]
            if grid_cache is not None:
                grid_cache[key] = coordinates
        bursts = {rb.index: (rb, sb) for rb, sb in matches}
        return [(*bursts[index], y, x) for index, y, x in coordinates]

    unique = select_grid(sampling_attempt)
    groups = _validation_groups(unique)
    other = select_grid(1-sampling_attempt)
    grid = [(rb.index, y, x) for rb, _, y, x in unique]
    same_grid = grid == [(rb.index, y, x) for rb, _, y, x in other]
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
            validation_group=groups[index],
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
        exc.esd_diagnostics = {**diagnostics, "amplitude_correlation_gate": gate,
                              "candidate_grid": grid, "same_retry_grid": same_grid}
        raise
    return {**result, "reference_acquisition_id": reference.acquisition_id,
            "secondary_acquisition_id": secondary.acquisition_id, "patches": observations,
            "candidate_patches": len(unique), "patch_shape": [patch_rows, patch_cols],
            "candidate_grid": grid, "same_retry_grid": same_grid,
            "training_grid": [(p["burst"], p["row"], p["column"]) for p in observations if p["validation_group"] % 2 == 0],
            "holdout_grid": [(p["burst"], p["row"], p["column"]) for p in observations if p["validation_group"] % 2 == 1],
            "amplitude_correlation_gate": gate}


def make_prior(reference, secondaries, matches_by_date, dem, config, windows, evidence_path,
               *, roi=None, cancelled=None, progress=None):
    from .esd_auto_retry import resolve_pair
    reports, failures = [], []
    diagnostic_path = Path(evidence_path).with_name('esd-auto-retry.json')
    diagnostics = dict(schema_version='sarvex-esd-auto-retry/1', scientific_acceptance=False,
                       status='IN_PROGRESS', pairs=[])
    write_json(diagnostic_path, diagnostics)
    # Reference geometry and the requested AOI are shared across pairs.
    grid_cache = {}
    for date, secondary in secondaries:
        item = dict(reference_acquisition_id=reference.acquisition_id,
                    secondary_acquisition_id=secondary.acquisition_id,
                    swath=getattr(reference, 'swath', None), pixel_roi=roi,
                    windows=windows, burst_pairs=[(a.index, b.index) for a, b in matches_by_date[date]],
                    config={name: getattr(config, name) for name in (
                        'half_width', 'backend', 'resampling_kernel', 'memory_limit_mb',
                        'esd_maximum_shift', 'esd_minimum_coherence', 'esd_minimum_samples',
                        'esd_range_step', 'esd_azimuth_step', 'esd_maximum_samples',
                        'esd_residual_tolerance_pixels', 'esd_maximum_iterations')},
                    attempts=[])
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
                windows=windows, roi=roi, cancelled=cancelled, progress=sampling_progress,
                sampling_attempt=attempt, grid_cache=grid_cache)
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

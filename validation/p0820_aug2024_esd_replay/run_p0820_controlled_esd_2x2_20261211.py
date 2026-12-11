from __future__ import annotations

import hashlib
import json
import math
import sys
from datetime import datetime
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np


ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent
NPZ_PATH = ROOT / "diagnostics" / "p0820_esd_failure_arrays.npz"
PRE_ESD_DIM = ROOT / "snap_data" / "snap_esd_overlap_iq_pre_esd_20261211.dim"
PRE_ESD_DATA = PRE_ESD_DIM.with_suffix(".data")
SNAP_ESD_DIR = WORKSPACE / "validation_data" / "snap-positive-control-20240808-20240820"
SNAP_DIM = SNAP_ESD_DIR / "snap_esd_coregistered_two_burst.dim"
SNAP_GRAPH = SNAP_ESD_DIR / "snap_positive_control_graph.xml"
SNAP_LOG = SNAP_ESD_DIR / "esd_logs_matched" / "IW2_VV_mst_08Aug2024_IW2_VV_slv1_20Aug2024_azimuth_shift.txt"
SNAP_OVERALL = ROOT / "snap_data" / "snap_esd_azimuth_shifts.json"
RESULT_PATH = ROOT / "diagnostics" / "p0820_controlled_esd_2x2_results_20261211.json"
SNAP_DENSE_AUDIT_PATH = ROOT / "diagnostics" / "p0820_snap_average_faithful_audit_20261211.json"
SAMPLES_PATH = ROOT / "diagnostics" / "p0820_controlled_esd_2x2_samples_20261211.npz"
CONFIG_PATH = ROOT / "diagnostics" / "p0820_controlled_esd_2x2_config_20261211.json"
REPORT_PATH = ROOT / "reports" / "swepos-native-diagnostics-20261210" / "p0820_controlled_esd_2x2_20261211_UK.md"

HEIGHT, WIDTH = 648, 26547
SUBSET_Y, BURST_ORIGIN = 1230, 1519
OVERLAP_TOP_LOCAL, OVERLAP_LINES = 1343, 176
BLOCK_WIDTH, N_BLOCKS = WIDTH // 10, 10
ROI_X, ROI_Y, ROI_W, ROI_H = 7994, 1230, 6006, 648
AZ_DT = 0.002055556299999998
LINES_PER_BURST = 1519
OVERLAP_LINES_FOR_K = 176
T_CYCLE = (LINES_PER_BURST - OVERLAP_LINES_FOR_K) * AZ_DT
SLANT_RANGE_TIME_0 = 5.650030054652221e-3
RANGE_PIXEL_SPACING = 2.329562114715323
RADAR_FREQUENCY = 5.405000454334350e9
AZIMUTH_STEERING_RATE_DEG_S = 0.979863325
C = 299792458.0
SNAP_SOURCE_COMMIT = "6387edc05608223129712f67e1eb2bd18ba8c34c"
SNAP_OPERATOR_JAR = Path(r"C:\Program Files\esa-snap\microwavetbx\modules\eu-esa-microwavetbx-sar-op-sentinel1.jar")
SNAP_VERSION_FILE = Path(r"C:\Program Files\esa-snap\VERSION.txt")
NATIVE_REPO_SRC = Path(r"E:\project_insar\workspace\insar_monitor_codex_handoff\insar-monitor-p04\src")

SNAP_BLOCK_SHIFTS = np.array([
    0.146916, -0.019878, -0.024084, -0.024963, -0.023338,
    -0.013301, -0.013568, -0.016857, -0.016145, -0.016939,
], dtype=np.float64)
SNAP_OVERALL_CORRECTION = 0.007326719367568332
NATIVE_APPLIED_PRIOR_CENTER = 0.0
NATIVE_PRIOR_HALF_WIDTH = 0.022
NATIVE_REJECTED_RESIDUAL = -0.002530758974418246


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_band(name: str, dtype: str) -> np.ndarray:
    return np.fromfile(PRE_ESD_DATA / name, dtype=dtype).reshape(HEIGHT, WIDTH)


def load_complex(prefix: str, dtype: str) -> np.ndarray:
    i_name = f"i_IW2_VV_{prefix}.img"
    q_name = f"q_IW2_VV_{prefix}.img"
    return load_band(i_name, dtype).astype(np.float32) + 1j * load_band(q_name, dtype).astype(np.float32)


def role_array(z: np.lib.npyio.NpzFile, role: int, field: str) -> np.ndarray:
    return np.concatenate([z[f"sample_{i}_{field}"].reshape(-1) for i in (role, role + 8, role + 16)])


def bilinear(image: np.ndarray, y: np.ndarray, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    y = np.asarray(y, dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    in_bounds = np.isfinite(y) & np.isfinite(x) & (y >= 0) & (x >= 0) & (y <= image.shape[0] - 1) & (x <= image.shape[1] - 1)
    safe_y = np.where(in_bounds, y, 0.0)
    safe_x = np.where(in_bounds, x, 0.0)
    y0 = np.floor(safe_y).astype(np.int64)
    x0 = np.floor(safe_x).astype(np.int64)
    y1 = np.minimum(y0 + 1, image.shape[0] - 1)
    x1 = np.minimum(x0 + 1, image.shape[1] - 1)
    fy = safe_y - y0
    fx = safe_x - x0
    v = ((1 - fy) * (1 - fx) * image[y0, x0] +
         (1 - fy) * fx * image[y0, x1] +
         fy * (1 - fx) * image[y1, x0] +
         fy * fx * image[y1, x1])
    ok = in_bounds & np.isfinite(v) & (np.abs(v) > 0) & (np.abs(v) < 1e8)
    return v.astype(np.complex128, copy=False), ok


def snap_coherence_centres(master: np.ndarray, slave: np.ndarray, y: np.ndarray, x: np.ndarray, blocks: np.ndarray):
    cy = np.rint(y).astype(np.int64)
    cx = np.rint(x).astype(np.int64)
    cross = np.zeros(y.shape, dtype=np.complex128)
    mpower = np.zeros(y.shape, dtype=np.float64)
    spower = np.zeros(y.shape, dtype=np.float64)
    count = np.zeros(y.shape, dtype=np.int16)
    for dy in range(-2, 3):
        yy = cy + dy
        row_ok = (yy >= SUBSET_Y * 0 + (OVERLAP_TOP_LOCAL - SUBSET_Y)) & (yy < OVERLAP_TOP_LOCAL - SUBSET_Y + OVERLAP_LINES)
        for dx in range(-2, 3):
            xx = cx + dx
            lo = blocks * BLOCK_WIDTH
            hi = lo + BLOCK_WIDTH
            ok = row_ok & (xx >= lo) & (xx < hi) & (yy >= 0) & (yy < HEIGHT) & (xx >= 0) & (xx < WIDTH)
            idx = np.flatnonzero(ok)
            if not idx.size:
                continue
            mv = master[yy[idx], xx[idx]].astype(np.complex128)
            sv = slave[yy[idx], xx[idx]].astype(np.complex128)
            cross[idx] += mv * np.conj(sv)
            mpower[idx] += np.abs(mv) ** 2
            spower[idx] += np.abs(sv) ** 2
            count[idx] += 1
    with np.errstate(divide="ignore", invalid="ignore"):
        coherence = np.abs(cross) / np.sqrt(mpower * spower)
    coherence[(count == 0) | (mpower == 0) | (spower == 0)] = np.nan
    return coherence, cross, mpower, spower, count


def snap_k_from_metadata(columns: np.ndarray) -> tuple[np.ndarray, np.ndarray, dict]:
    root = ET.parse(SNAP_DIM).getroot()

    def tag(e):
        return e.tag.split("}")[-1]

    fm_record = None
    for elem in root.iter():
        if tag(elem) == "MDElem" and elem.attrib.get("name", "").lower() == "azimuthfmratelist":
            records = [v for v in elem if tag(v) == "MDElem" and v.attrib.get("name", "").lower() == "azimuthfmrate"]
            parsed = []
            for rec in records:
                attrs = {c.attrib.get("name", ""): (c.text or "").strip() for c in rec if tag(c) == "MDATTR"}
                poly = next(c for c in rec.iter() if tag(c) == "MDATTR" and c.attrib.get("name") == "azimuthFmRatePolynomial")
                parsed.append({"azimuth_time": attrs.get("azimuthTime"), "t0_s": float(attrs["t0"]), "coefficients": np.fromstring(poly.text, sep=" ")})
            # Selected burst 1 has midpoint 05:14:44.434829, matching annotation record 8.
            fm_record = parsed[8]
            fm_records = [{"azimuth_time": r["azimuth_time"], "t0_s": r["t0_s"], "coefficients": r["coefficients"].tolist()} for r in parsed]
            break
    if fm_record is None:
        raise RuntimeError("SNAP DIMAP has no azimuth FM-rate list")

    velocity = None
    orbit_epoch_times = []
    orbit_velocities = []
    for elem in root.iter():
        if tag(elem) == "MDElem" and elem.attrib.get("name", "").lower() == "orbitlist":
            for rec in list(elem)[1:]:
                time_node = next((c for c in rec if tag(c) == "MDATTR" and c.attrib.get("name") == "time"), None)
                vel_node = next((c for c in rec if tag(c) == "MDElem" and c.attrib.get("name") == "velocity"), None)
                if time_node is None or vel_node is None:
                    continue
                vv = {c.attrib.get("name", ""): float((c.text or "0").strip()) for c in vel_node if tag(c) == "MDATTR"}
                if all(k in vv for k in ("x", "y", "z")):
                    orbit_epoch_times.append(datetime.fromisoformat((time_node.text or "").strip()))
                    orbit_velocities.append([vv["x"], vv["y"], vv["z"]])
            break
    if not orbit_epoch_times:
        raise RuntimeError("SNAP DIMAP has no usable orbit velocities")
    target_time = datetime.fromisoformat("2024-08-08T05:14:44.434829")
    epoch = orbit_epoch_times[0]
    seconds = np.array([(t - epoch).total_seconds() for t in orbit_epoch_times])
    target_seconds = (target_time - epoch).total_seconds()
    vv = np.asarray(orbit_velocities, dtype=np.float64)
    velocity_vector = np.array([np.interp(target_seconds, seconds, vv[:, i]) for i in range(3)])
    speed = float(np.linalg.norm(velocity_vector))

    c0, c1, c2 = fm_record["coefficients"]
    slant_time = SLANT_RANGE_TIME_0 + 2.0 * np.asarray(columns, dtype=np.float64) * RANGE_PIXEL_SPACING / C
    dr = slant_time - fm_record["t0_s"]
    fm_rate = c0 + c1 * dr + c2 * dr**2
    steering = math.radians(AZIMUTH_STEERING_RATE_DEG_S)
    wavelength = C / RADAR_FREQUENCY
    k_rotation = 2.0 * speed * steering / wavelength
    doppler_rate = fm_rate * k_rotation / (fm_rate - k_rotation)
    spectral_separation = doppler_rate * T_CYCLE
    signed_k = -2.0 * math.pi * spectral_separation * AZ_DT
    provenance = {
        "formula": "k_snap = -2*pi*(doppler_rate*T_cycle)*azimuth_time_interval; doppler_rate = FM_rate*krot/(FM_rate-krot); krot=2*|v|*steering_rate_rad/(c/radar_frequency)",
        "signed_phase_model": "wrapped(phi_esd + k_snap * residual_secondary_azimuth_shift_pixels)",
        "selected_overlap_index": 0,
        "selected_first_burst_fm_rate_annotation_index": 8,
        "selected_first_burst_fm_rate_time": fm_record["azimuth_time"],
        "selected_first_burst_midpoint_used_for_orbit_velocity": target_time.isoformat(),
        "orbit_velocity_m_per_s": velocity_vector.tolist(),
        "orbit_speed_m_per_s": speed,
        "fm_rate_coefficients": fm_record["coefficients"].tolist(),
        "fm_rate_t0_s": fm_record["t0_s"],
        "steering_rate_rad_per_s": steering,
        "wavelength_m": wavelength,
        "azimuth_time_interval_s": AZ_DT,
        "overlap_lines_from_burst_timing": OVERLAP_LINES_FOR_K,
        "lines_per_burst": LINES_PER_BURST,
        "t_cycle_s": T_CYCLE,
        "doppler_rate_abs_rad_per_s2_range_quantiles": np.quantile(np.abs(doppler_rate), [0, .5, 1]).tolist(),
        "spectral_separation_hz_quantiles": np.quantile(spectral_separation, [0, .5, 1]).tolist(),
        "source_annotation_records": fm_records,
    }
    return signed_k, spectral_separation, provenance


def wrap(phase: np.ndarray) -> np.ndarray:
    return (phase + np.pi) % (2 * np.pi) - np.pi


def weighted_resultant(phase: np.ndarray, k: np.ndarray, weights: np.ndarray, correction: float) -> float:
    return float(abs(np.dot(weights, np.exp(1j * wrap(phase + k * correction))) / weights.sum()))


def weighted_stats(values: np.ndarray, weights: np.ndarray | None = None) -> dict:
    values = np.asarray(values)
    if weights is None:
        weights = np.ones(values.shape, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    ok = np.isfinite(values) & np.isfinite(weights) & (weights > 0)
    x, w = values[ok], weights[ok]
    if not x.size:
        return {"n": 0}
    return {
        "n": int(x.size),
        "mean": float(np.average(x, weights=w)),
        "median": float(np.median(x)),
        "p05": float(np.quantile(x, .05)),
        "p95": float(np.quantile(x, .95)),
        "minimum": float(np.min(x)),
        "maximum": float(np.max(x)),
        "weight_sum": float(w.sum()),
        "effective_samples": float(w.sum() ** 2 / np.dot(w, w)),
    }


def weight_summary(weights: np.ndarray) -> dict:
    """Describe the actual fit weights and their effective sample size."""
    w = np.asarray(weights, dtype=np.float64)
    w = w[np.isfinite(w) & (w > 0)]
    if not w.size:
        return {"n": 0, "sum_weights": 0.0, "effective_sample_size": 0.0}
    return {
        "n": int(w.size),
        "mean_weight": float(np.mean(w)),
        "median_weight": float(np.median(w)),
        "p05_weight": float(np.quantile(w, .05)),
        "p95_weight": float(np.quantile(w, .95)),
        "minimum_weight": float(np.min(w)),
        "maximum_weight": float(np.max(w)),
        "sum_weights": float(w.sum()),
        "effective_sample_size": float(w.sum() ** 2 / np.dot(w, w)),
    }


def weighted_quantile(values: np.ndarray, weights: np.ndarray, quantile: float) -> float:
    values = np.asarray(values, dtype=np.float64)
    weights = np.asarray(weights, dtype=np.float64)
    ok = np.isfinite(values) & np.isfinite(weights) & (weights > 0)
    values, weights = values[ok], weights[ok]
    if not values.size:
        return float("nan")
    order = np.argsort(values)
    values, weights = values[order], weights[order]
    index = min(int(np.searchsorted(np.cumsum(weights), quantile * weights.sum(), side="left")), values.size - 1)
    return float(values[index])


def weighted_correlation(x: np.ndarray, y: np.ndarray, weights: np.ndarray) -> float | None:
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    w = np.asarray(weights, dtype=np.float64)
    weight_sum = float(w.sum())
    mx, my = float(np.dot(w, x) / weight_sum), float(np.dot(w, y) / weight_sum)
    dx, dy = x - mx, y - my
    denominator = math.sqrt(float(np.dot(w, dx * dx) * np.dot(w, dy * dy)))
    if denominator <= 0:
        return None
    return float(np.dot(w, dx * dy) / denominator)


def complex_comparison(reference: np.ndarray, comparison: np.ndarray, weights: np.ndarray) -> dict:
    ok = np.isfinite(reference) & np.isfinite(comparison) & (np.abs(reference) > 0) & (np.abs(comparison) > 0) & (weights > 0)
    a, b, w = reference[ok], comparison[ok], weights[ok]
    if not a.size:
        return {"n": 0}
    weighted_cross = np.sum(w * np.conj(a) * b)
    reference_power = float(np.sum(w * np.abs(a) ** 2))
    comparison_power = float(np.sum(w * np.abs(b) ** 2))
    alpha = weighted_cross / reference_power
    delta = wrap(np.angle(b * np.conj(a)))
    absolute_delta = np.abs(delta)
    return {
        "n": int(a.size),
        "complex_correlation": float(abs(weighted_cross) / np.sqrt(reference_power * comparison_power)),
        "amplitude_correlation": weighted_correlation(np.abs(a), np.abs(b), w),
        "weighted_phase_bias_rad": float(np.angle(np.dot(w, np.exp(1j * delta)))),
        "weighted_phase_resultant": float(abs(np.dot(w, np.exp(1j * delta)) / w.sum())),
        "weighted_median_abs_phase_difference_rad": weighted_quantile(absolute_delta, w, .50),
        "weighted_p90_abs_phase_difference_rad": weighted_quantile(absolute_delta, w, .90),
        "fitted_complex_scale": [float(alpha.real), float(alpha.imag)],
        "weighted_relative_rmse_after_complex_scale": float(np.sqrt(np.sum(w * np.abs(b - alpha * a) ** 2) / comparison_power)),
        "weighted_median_amplitude_ratio_comparison_over_reference": weighted_quantile(np.abs(b) / np.abs(a), w, .50),
        "reference_power_sum": reference_power,
        "comparison_power_sum": comparison_power,
        "weight_sum": float(w.sum()),
        "weight_effective_sample_size": float(w.sum() ** 2 / np.dot(w, w)),
    }


def periodogram_max_real(phase: np.ndarray, k: np.ndarray, weights: np.ndarray, half_width: float) -> dict:
    grid = np.linspace(-half_width, half_width, 1001)
    scores = np.array([float(np.dot(weights, np.cos(phase + k * shift))) for shift in grid])
    best = int(np.argmax(scores))
    left = float(grid[max(0, best - 1)])
    right = float(grid[min(len(grid) - 1, best + 1)])

    def objective(delta):
        return float(np.dot(weights, np.cos(phase + k * delta)))

    if left < right:
        ratio = (math.sqrt(5.0) - 1.0) / 2.0
        x1, x2 = right - ratio * (right - left), left + ratio * (right - left)
        f1, f2 = objective(x1), objective(x2)
        for _ in range(72):
            if f1 > f2:
                right, x2, f2 = x2, x1, f1
                x1 = right - ratio * (right - left)
                f1 = objective(x1)
            else:
                left, x1, f1 = x1, x2, f2
                x2 = left + ratio * (right - left)
                f2 = objective(x2)
        estimate = (left + right) / 2.0
    else:
        estimate = float(grid[best])
    boundary = abs(estimate) >= half_width * (1 - 1e-6)
    return {
        "status": "boundary_maximum" if boundary else "fit",
        "correction_pixels": float(estimate),
        "candidate_total_correction_pixels": float(NATIVE_APPLIED_PRIOR_CENTER + estimate),
        "max_real_score": objective(estimate),
        "resultant_at_fit": weighted_resultant(phase, k, weights, estimate),
        "resultant_at_zero": weighted_resultant(phase, k, weights, 0.0),
        "search_interval_pixels": [-half_width, half_width],
        "search_grid_points": int(grid.size),
    }


def huber_replay(phase: np.ndarray, k: np.ndarray, weights: np.ndarray, half_width: float) -> dict:
    def huber_cost(p, kk, w, shift, delta=0.5):
        absolute = np.abs(wrap(p + kk * shift))
        loss = np.where(absolute <= delta, 0.5 * absolute**2, delta * (absolute - 0.5 * delta))
        return float(np.dot(w, loss) / w.sum())

    def golden_minimum(fn, left, right, iterations=48):
        ratio = (math.sqrt(5.0) - 1.0) / 2.0
        x1, x2 = right - ratio * (right - left), left + ratio * (right - left)
        f1, f2 = fn(x1), fn(x2)
        for _ in range(iterations):
            if f1 < f2:
                right, x2, f2 = x2, x1, f1
                x1 = right - ratio * (right - left)
                f1 = fn(x1)
            else:
                left, x1, f1 = x1, x2, f2
                x2 = left + ratio * (right - left)
                f2 = fn(x2)
        return .5 * (left + right)

    count = phase.size
    selection = np.linspace(0, count - 1, min(count, 65536), dtype=np.int64)
    p0, k0, w0 = phase[selection], k[selection], weights[selection]
    objective = lambda shift: huber_cost(p0, k0, w0, shift)
    grid = np.linspace(-half_width, half_width, 65)
    losses = np.array([objective(float(shift)) for shift in grid])
    best = int(np.argmin(losses))
    correction = golden_minimum(objective, float(grid[max(0, best - 1)]), float(grid[min(len(grid) - 1, best + 1)]))
    for _ in range(20):
        residual = wrap(phase + k * correction)
        median = np.median(residual)
        scale = 1.4826 * np.median(np.abs(wrap(residual - median)))
        cutoff = min(.75, max(.05, 1.5 * float(scale)))
        robust = np.minimum(1.0, cutoff / np.maximum(np.abs(residual), 1e-15))
        rw = weights * robust
        information = float(np.dot(rw, k * k))
        if not math.isfinite(information) or information <= 0:
            return {"status": "ESD_SENSITIVITY", "correction_pixels": correction}
        step = -float(np.dot(rw * k, residual)) / information
        trial = float(np.clip(correction + step, -half_width, half_width))
        change = abs(trial - correction)
        correction = trial
        if change < 1e-11:
            break
    residual = wrap(phase + k * correction)
    resultant = float(abs(np.dot(weights, np.exp(1j * residual)) / weights.sum()))
    median = float(np.median(residual))
    scale = float(1.4826 * np.median(np.abs(wrap(residual - median))))
    inliers = np.abs(residual) <= min(1.5, max(.20, 3.0 * scale))
    retained = int(np.count_nonzero(inliers))
    effective = float(weights.sum() ** 2 / np.dot(weights, weights))
    status = "fit"
    reason = None
    if resultant < .5:
        status, reason = "ESD_INCOHERENT", f"Residual resultant is only {resultant:.4f}"
    elif retained < 32 or retained * 2 < count:
        status, reason = "ESD_INCOHERENT", f"Only {retained}/{count} consistent phase samples remain"
    if status == "fit":
        wi, ki, pi = weights[inliers], k[inliers], phase[inliers]
        information = float(np.dot(wi, ki * ki))
        for _ in range(4):
            ri = wrap(pi + ki * correction)
            correction -= float(np.dot(wi * ki, ri)) / information
        ri = wrap(pi + ki * correction)
        shift_errors = -ri / ki
        shift_weights = wi * ki * ki
        weight_sum = float(shift_weights.sum())
        effective = weight_sum**2 / float(np.dot(shift_weights, shift_weights))
        mean_error = float(np.dot(shift_weights, shift_errors) / weight_sum)
        scatter = math.sqrt(max(0.0, float(np.dot(shift_weights, (shift_errors - mean_error)**2) / weight_sum)))
        if effective > 1:
            scatter *= math.sqrt(effective / (effective - 1))
        standard_error = scatter / math.sqrt(effective)
        margin = half_width - abs(correction)
        if margin <= max(1e-8, 3.0 * standard_error):
            status, reason = "ESD_BOUND", "Correction or its nominal interval reaches the search bound"
        elif effective < 3 or standard_error > half_width / 4:
            status, reason = "ESD_UNCERTAIN", "Too little independent numerical information for a bounded estimate"
        residual = wrap(phase + k * correction)
        resultant = float(abs(np.dot(weights, np.exp(1j * residual)) / weights.sum()))
    return {
        "status": status,
        "rejection_reason": reason,
        "correction_pixels": float(correction),
        "candidate_total_correction_pixels": float(NATIVE_APPLIED_PRIOR_CENTER + correction),
        "resultant_at_fit": resultant,
        "resultant_at_zero": weighted_resultant(phase, k, weights, 0.0),
        "retained_samples": retained,
        "samples": int(count),
        "effective_samples_by_fixed_weights": effective,
        "robust_huber_cost_at_fit": huber_cost(phase, k, weights, correction),
        "robust_scale_rad": scale,
        "nominal_standard_error_pixels": (float(standard_error) if status != "ESD_INCOHERENT" else None),
        "search_interval_pixels": [-half_width, half_width],
    }


def snap_average(phase: np.ndarray, k: np.ndarray, weights: np.ndarray) -> dict:
    phasor = np.dot(weights, np.exp(1j * phase))
    mean_phase = float(np.angle(phasor))
    weighted_mean_k = float(np.average(k, weights=weights))
    snap_average_k_denominator = float(np.mean(weights * k))
    source_shift = -mean_phase / snap_average_k_denominator
    normalized_shift = -mean_phase / weighted_mean_k
    return {"phase_mean_rad": mean_phase, "weighted_mean_k_rad_per_pixel": weighted_mean_k,
            "SNAP_source_effective_k_denominator_rad_per_pixel": snap_average_k_denominator,
            "correction_pixels": float(source_shift),
            "fully_normalized_weighted_mean_shift_pixels_for_comparison": float(normalized_shift),
            "resultant": float(abs(phasor) / weights.sum())}


def stats_quantiles(values: np.ndarray) -> dict:
    return {"min": float(np.min(values)), "p05": float(np.quantile(values, .05)), "p50": float(np.median(values)),
            "p95": float(np.quantile(values, .95)), "max": float(np.max(values))}


def main() -> None:
    z = np.load(NPZ_PATH)
    top_rows = role_array(z, 0, "rows")
    top_cols = role_array(z, 0, "columns")
    bottom_rows = role_array(z, 1, "rows")
    bottom_cols = role_array(z, 1, "columns")
    top_secondary_rows = role_array(z, 2, "rows")
    top_secondary_cols = role_array(z, 2, "columns")
    bottom_secondary_rows = role_array(z, 3, "rows")
    bottom_secondary_cols = role_array(z, 3, "columns")
    native_top_ref = role_array(z, 0, "iq").astype(np.complex128)
    native_bottom_ref = role_array(z, 1, "iq").astype(np.complex128)
    native_top_sec = role_array(z, 2, "iq").astype(np.complex128)
    native_bottom_sec = role_array(z, 3, "iq").astype(np.complex128)

    shape = z["native_fit_mask"].shape
    top_rows_2d = top_rows.reshape(shape)
    top_cols_2d = top_cols.reshape(shape)
    bottom_rows_2d = bottom_rows.reshape(shape)
    bottom_cols_2d = bottom_cols.reshape(shape)
    native_fit = z["native_fit_mask"].astype(bool)
    native_valid = z["native_valid"].astype(bool)
    native_top_ifg = z["native_top_ifg"].astype(np.complex128)
    native_bottom_ifg = z["native_bottom_ifg"].astype(np.complex128)
    native_k_all = z["native_sensitivity"].astype(np.float64)

    columns = top_cols_2d
    block_width = BLOCK_WIDTH
    block_idx = np.minimum(N_BLOCKS - 1, np.floor(np.maximum(columns, 0) / block_width).astype(np.int16))
    roi = (columns >= ROI_X) & (columns < ROI_X + ROI_W)
    candidate_idx = np.flatnonzero(roi.reshape(-1))
    flat_rows = top_rows_2d.reshape(-1)
    flat_bottom_rows = bottom_rows_2d.reshape(-1)
    flat_columns = columns.reshape(-1)
    flat_block = block_idx.reshape(-1)

    master = load_complex("mst_08Aug2024", ">i2")
    slave = load_complex("slv1_20Aug2024", ">f4")
    top_y = top_rows - SUBSET_Y
    bottom_y = bottom_rows + BURST_ORIGIN - SUBSET_Y
    snap_top_ref, ok_m_top = bilinear(master, top_y, top_cols)
    snap_top_sec, ok_s_top = bilinear(slave, top_y, top_cols)
    snap_bottom_ref, ok_m_bottom = bilinear(master, bottom_y, bottom_cols)
    snap_bottom_sec, ok_s_bottom = bilinear(slave, bottom_y, bottom_cols)
    snap_top_ifg = snap_top_ref * np.conj(snap_top_sec)
    snap_bottom_ifg = snap_bottom_ref * np.conj(snap_bottom_sec)
    snap_dd = snap_top_ifg * np.conj(snap_bottom_ifg)
    native_dd = native_top_ifg * np.conj(native_bottom_ifg)
    native_top_raw_product = native_top_ref * np.conj(native_top_sec)
    native_bottom_raw_product = native_bottom_ref * np.conj(native_bottom_sec)
    native_top_geometric_phase_factor = np.divide(
        native_top_ifg, native_top_raw_product,
        out=np.full(native_top_ifg.shape, np.nan + 1j * np.nan, dtype=np.complex128),
        where=np.abs(native_top_raw_product) > 0,
    )
    native_bottom_geometric_phase_factor = np.divide(
        native_bottom_ifg, native_bottom_raw_product,
        out=np.full(native_bottom_ifg.shape, np.nan + 1j * np.nan, dtype=np.complex128),
        where=np.abs(native_bottom_raw_product) > 0,
    )
    snap_phase = np.angle(snap_dd)
    native_phase = np.angle(native_dd)

    coh, coh_cross, coh_mpower, coh_spower, coh_count = snap_coherence_centres(
        master, slave, top_y[candidate_idx], top_cols[candidate_idx], flat_block[candidate_idx])
    snap_iq_valid = (ok_m_top & ok_s_top & ok_m_bottom & ok_s_bottom)
    snap_iq_valid &= np.isfinite(snap_top_ifg) & np.isfinite(snap_bottom_ifg) & (np.abs(snap_dd) > 0)
    snap_coh_keep = np.zeros(columns.size, dtype=bool)
    snap_coh_keep[candidate_idx] = np.isfinite(coh) & (coh > 0.3)
    common = roi.reshape(-1) & native_fit & native_valid & snap_iq_valid & snap_coh_keep
    common &= np.isfinite(native_k_all) & (np.abs(native_k_all) > 1e-8)
    common &= np.isfinite(snap_phase) & np.isfinite(native_phase)
    common2d = common.reshape(shape)
    selected = np.flatnonzero(common)
    if selected.size < 32:
        raise RuntimeError(f"Only {selected.size} common samples; cannot fit ESD")

    coh_full = np.full(columns.size, np.nan, dtype=np.float64)
    cross_full = np.full(columns.size, np.nan + 1j * np.nan, dtype=np.complex128)
    mpower_full = np.full(columns.size, np.nan, dtype=np.float64)
    spower_full = np.full(columns.size, np.nan, dtype=np.float64)
    count_full = np.zeros(columns.size, dtype=np.int16)
    coh_full[candidate_idx], cross_full[candidate_idx], mpower_full[candidate_idx], spower_full[candidate_idx], count_full[candidate_idx] = coh, coh_cross, coh_mpower, coh_spower, coh_count
    k_snap_full, spectral_full, k_provenance = snap_k_from_metadata(columns.reshape(-1))
    k_native = native_k_all[selected]
    k_snap = k_snap_full[selected]
    # The search width is derived before looking at phase fits, with a 10% margin to the most restrictive alias bound.
    alias_limit = float(np.pi / max(float(np.max(np.abs(k_native))), float(np.max(np.abs(k_snap)))))
    fit_half_width = min(0.05, 0.90 * alias_limit)
    if fit_half_width <= 0 or fit_half_width >= alias_limit:
        raise RuntimeError("Controlled search interval is not strictly unambiguous")

    w = coh_full[selected]
    p_snap = snap_phase[selected]
    p_native = native_phase[selected]
    n_snap = native_top_ifg[selected]
    n_bottom = native_bottom_ifg[selected]
    s_top = snap_top_ifg[selected]
    s_bottom = snap_bottom_ifg[selected]

    # Verify the installed production Huber adapter on each row; the phase-only form is equivalent because estimate_esd normalizes inputs.
    sys.path.insert(0, str(NATIVE_REPO_SRC))
    from isce2_s1.esd import estimate_esd
    huber_prod = {}
    for label, phase, k in (("snap_overlap", p_snap, k_snap), ("native_overlap", p_native, k_snap),
                            ("snap_overlap_native_k", p_snap, k_native), ("native_overlap_native_k", p_native, k_native)):
        replay = huber_replay(phase, k, w, fit_half_width)
        try:
            prod = estimate_esd(np.exp(1j * phase), np.ones(phase.shape, dtype=np.complex128), k,
                                valid=np.ones(phase.shape, dtype=bool), coherence=np.sqrt(w), minimum_coherence=0.0,
                                max_abs_shift=fit_half_width, min_samples=32)
            prod_result = {"status": "fit", "correction_pixels": prod.offset_pixels,
                           "resultant": prod.resultant, "samples": prod.samples,
                           "effective_samples": prod.effective_samples}
        except Exception as exc:
            prod_result = {"status": getattr(exc, "code", type(exc).__name__), "message": str(exc)}
        huber_prod[label] = {"production_estimator": prod_result, "faithful_diagnostic_replay": replay}

    fits = {}
    for k_name, kk in (("SNAP_source_k", k_snap), ("native_finite_difference_k", k_native)):
        for row_name, phase in (("SNAP_overlap_double_difference", p_snap), ("native_overlap_double_difference", p_native)):
            key = f"{row_name}__{k_name}"
            fits[key] = {
                "periodogram_MAX_REAL": periodogram_max_real(phase, kk, w, fit_half_width),
                "native_Huber": huber_replay(phase, kk, w, fit_half_width),
                "weighted_resultant_at_zero": weighted_resultant(phase, kk, w, 0.0),
            }

    block_control = []
    for b in range(N_BLOCKS):
        local = common & (flat_block == b)
        if not np.any(local):
            continue
        ii = np.flatnonzero(local)
        ph = snap_phase[ii]
        kk = k_snap_full[ii]
        ww = coh_full[ii]
        avg = snap_average(ph, kk, ww)
        per = periodogram_max_real(ph, kk, ww, fit_half_width)
        recorded = float(SNAP_BLOCK_SHIFTS[b])
        block_control.append({
            "block_index_zero_based": b,
            "x_interval_half_open": [b * BLOCK_WIDTH, (b + 1) * BLOCK_WIDTH],
            "samples_on_fixed_common_support": int(ii.size),
            "effective_weight_sum": float(ww.sum()),
            "effective_samples": float(ww.sum()**2 / np.dot(ww, ww)),
            "SNAP_Average_recalculation_on_selected_support": avg,
            "SNAP_Periodogram_MAX_REAL_on_selected_support": per,
            "original_full_scene_SNAP_logged_block_shift_pixels": recorded,
            "ROI_average_minus_original_log_pixels": float(avg["correction_pixels"] - recorded),
            "ROI_periodogram_minus_original_log_pixels": float(per["correction_pixels"] - recorded),
        })

    dense_snap_audit = json.loads(SNAP_DENSE_AUDIT_PATH.read_text(encoding="utf-8"))

    comparisons = {
        "reference_master_complex_samples": complex_comparison(native_top_ref[selected], snap_top_ref[selected], w),
        "secondary_master_complex_samples": complex_comparison(native_bottom_ref[selected], snap_bottom_ref[selected], w),
        "top_secondary_complex_samples": complex_comparison(native_top_sec[selected], snap_top_sec[selected], w),
        "bottom_secondary_complex_samples": complex_comparison(native_bottom_sec[selected], snap_bottom_sec[selected], w),
        "top_interferogram_cross_products": complex_comparison(n_snap, s_top, w),
        "bottom_interferogram_cross_products": complex_comparison(n_bottom, s_bottom, w),
        "double_difference_complex_samples": complex_comparison(native_dd[selected], snap_dd[selected], w),
    }
    native_flattening_check = {
        "source_formula": "coregistration.refine_esd forms both native IFGs with interferogram(..., flatten_phase=m.flatten_phase); phase.interferogram multiplies by exp(-1j*flatten_phase)",
        "top_vs_bottom_inferred_geometric_phase_factor": complex_comparison(
            native_top_geometric_phase_factor[selected], native_bottom_geometric_phase_factor[selected], w
        ),
        "interpretation": "The shared unit-magnitude geometric phase factor explains the native-vs-unflattened-SNAP IFG phase difference and cancels in the top/bottom double difference.",
    }

    delta_phase = wrap(p_snap - p_native)
    phase_divergence = {
        "n": int(selected.size),
        "weighted_circular_bias_snap_minus_native_rad": float(np.angle(np.dot(w, np.exp(1j * delta_phase)))),
        "weighted_resultant_of_phase_difference": float(abs(np.dot(w, np.exp(1j * delta_phase)) / w.sum())),
        "median_abs_difference_rad": float(np.median(np.abs(delta_phase))),
        "p90_abs_difference_rad": float(np.quantile(np.abs(delta_phase), .90)),
        "p99_abs_difference_rad": float(np.quantile(np.abs(delta_phase), .99)),
    }
    roi_native_fit = roi.reshape(-1) & native_fit & native_valid
    roi_idx = np.flatnonzero(roi_native_fit)
    native_roi_k = native_k_all[roi_idx]
    snap_roi_k = k_snap_full[roi_idx]
    native_eig = np.exp(1j * native_phase[roi_idx])
    native_w_existing = z["native_coherence"].astype(np.float64)[roi_idx] ** 2

    sources = [NPZ_PATH, PRE_ESD_DIM, SNAP_DIM, SNAP_GRAPH, SNAP_LOG, SNAP_OVERALL,
               SNAP_OPERATOR_JAR, SNAP_VERSION_FILE,
               NATIVE_REPO_SRC / "isce2_s1" / "coregistration.py",
               NATIVE_REPO_SRC / "isce2_s1" / "phase.py",
               NATIVE_REPO_SRC / "isce2_s1" / "esd.py"]
    band_paths = [PRE_ESD_DATA / f"{c}_{p}.img" for p in ("mst_08Aug2024", "slv1_20Aug2024") for c in ("i_IW2_VV", "q_IW2_VV")]
    source_hashes = {str(p): sha256(p) for p in sources + band_paths if p.exists() and p.is_file()}
    version = SNAP_VERSION_FILE.read_text(encoding="utf-8").strip() if SNAP_VERSION_FILE.exists() else "unknown"
    jar_hash = source_hashes.get(str(SNAP_OPERATOR_JAR))

    config = {
        "created_utc": datetime.now().astimezone().isoformat(),
        "purpose": "Estimator-only controlled positive-control diagnosis; no geometry rerun and no historical manifest edits.",
        "pair": ["S1A 2024-08-08 05:14:42", "S1A 2024-08-20 05:14:43"],
        "swath_polarization": "IW2/VV",
        "native_bursts_zero_based": [0, 1],
        "snap_split_bursts_one_based": [1, 2],
        "preregistered_roi": {"x": ROI_X, "y": ROI_Y, "width": ROI_W, "height": ROI_H, "range_half_open": [ROI_X, ROI_X + ROI_W]},
        "snap_inputs": {"pre_esd_iq_export": str(PRE_ESD_DIM), "raster_size_width_height": [WIDTH, HEIGHT],
                        "subset_origin_y": SUBSET_Y, "second_burst_stack_origin": BURST_ORIGIN,
                        "band_types": {"master": "big-endian int16 I/Q", "secondary": "big-endian float32 I/Q"},
                        "mapping": "Bilinear on SNAP's already coregistered master-grid product at exact native physical reference coordinates; top y=reference_row-1230, bottom y=bottom_reference_row+1519-1230; native secondary geometry rows are retained for audit only."},
        "selected_native_capture_support": {"source_grid_shape": list(shape), "source_points": int(np.prod(shape)),
                                            "ROI_candidate_samples": int(candidate_idx.size),
                                            "ROI_native_eligible_samples_before_SNAP_intersection": int(roi_native_fit.sum()),
                                            "common_support_samples_after_SNAP_validity_and_coherence": int(selected.size),
                                            "support_is_sparse_stratified_native_capture_not_full_dense_ROI": True},
        "block_layout": {"block_width_floor_samples": BLOCK_WIDTH, "block_count": N_BLOCKS,
                         "trailing_range_samples_unassigned": WIDTH - BLOCK_WIDTH * N_BLOCKS,
                         "sample_block_rule": "floor(range_column / 2654), capped at 9", "ROI_intersecting_blocks_zero_based": [3, 4, 5]},
        "coherence_and_weights": {"window": [5, 5], "formula": "gamma=abs(sum(M*conj(S)))/sqrt(sum(|M|^2)*sum(|S|^2)); clipped windows at SNAP blockRectangle1 overlap bounds", "weight_function": "SNAP Linear: w=gamma when gamma>0.3, else 0", "common_fit_weights": "same SNAP Linear weights for every cell; production native estimate_esd receives sqrt(w), so its internal coherence**2 equals exactly w", "native_original_failure_weights": "recorded separately as native coherence**2; not used in 2x2 matrix"},
        "phase_and_sensitivity": {"double_difference": "(M_top*conj(S_top))*conj(M_bottom*conj(S_bottom))", "phase_model": "wrap(phi + k*residual_shift_pixels)", "snap_k": k_provenance,
                                 "native_k": "saved finite-difference derivative native_sensitivity (rad per added secondary azimuth sampling row pixel), epsilon=0.002 px in originating native run", "common_search_interval": "computed once before fits as +/-min(0.05, 0.90*pi/max(abs(k_native),abs(k_snap))) on fixed common support; no phase estimates used to set it"},
        "native_geometric_phase_handling": {"definition": "native top/bottom IFGs are each direct reference*conj(secondary) products multiplied by exp(-1j*flatten_phase)",
                                              "source_hashes": {str(p): source_hashes[str(p)] for p in sources if p.exists() and p.is_file() and p.name in {"coregistration.py", "phase.py", "esd.py"}},
                                              "check": "inferred native top/bottom phase factors are compared on the common support; matched factor cancels in the double difference"},
        "prior_and_applied_shift": {"preregistered_outer_half_width_pixels": 0.1, "actual_native_failure_trace_prior_center_pixels": NATIVE_APPLIED_PRIOR_CENTER,
                                    "actual_native_failure_trace_prior_half_width_pixels": NATIVE_PRIOR_HALF_WIDTH, "prior_source": "saved amplitude-domain external estimator; not informed by ESD phase fit; authenticity declared_not_independently_attested",
                                    "actual_native_applied_shift_before_ESD_pixels": 0.0, "actual_native_rejected_residual_fit_pixels": NATIVE_REJECTED_RESIDUAL,
                                    "actual_native_total_correction_status": "not accepted or applied because ESD_INCOHERENT", "matrix_search_interval_is_diagnostic_not_a_replacement_prior": True},
        "snap_run": {"installed_version": version, "installed_operator_jar": str(SNAP_OPERATOR_JAR), "installed_operator_jar_sha256": jar_hash,
                     "operator_source_snapshot_commit": SNAP_SOURCE_COMMIT, "source_to_installed_jar_cryptographic_link": False,
                     "full_scene_settings": {"blocks": 10, "estimator": "Average", "coherence_threshold": 0.3, "weight_function": "Linear", "supplied_azimuth_shift": False}},
        "input_remap": {"required": False, "reason": "Saved SNAP pre-ESD overlap I/Q and native ESD capture are complete for estimator-only ROI analysis; no raw SAFE/orbit/DEM read or geometry reprocessing is needed.",
                         "historical_manifests_modified": False},
        "sha256_inputs": source_hashes,
    }
    config["phase_and_sensitivity"]["common_search_interval_pixels"] = [-fit_half_width, fit_half_width]

    result = {
        "config": str(CONFIG_PATH),
        "samples": str(SAMPLES_PATH),
        "roi": config["preregistered_roi"],
        "data": config["selected_native_capture_support"],
        "common_weights": weight_summary(w),
        "snap_coherence_common_support": stats_quantiles(coh_full[selected]),
        "native_k_common_support_rad_per_pixel": stats_quantiles(k_native),
        "snap_k_common_support_rad_per_pixel": stats_quantiles(k_snap),
        "native_alias_half_limit_on_common_support_pixels": alias_limit,
        "common_search_interval_pixels": [-fit_half_width, fit_half_width],
        "native_k_roi_mask_quantiles_rad_per_pixel": stats_quantiles(native_roi_k),
        "snap_k_roi_native_mask_quantiles_rad_per_pixel": stats_quantiles(snap_roi_k),
        "phase_sign": {"definition": "phi=arg((Mtop*conj(Stop))*conj(Mbottom*conj(Sbottom))); correction is added to the secondary azimuth sampling row; phase model phi+k*correction", "snap_k_signed_median": float(np.median(k_snap)), "native_k_signed_median": float(np.median(k_native))},
        "fits_2x2_with_snap_reference_k_then_native_k": fits,
        "production_huber_adapter_cross_checks": huber_prod,
        "complex_input_comparisons_first_divergence": comparisons,
        "native_geometric_phase_cancellation_check": native_flattening_check,
        "double_difference_phase_divergence": phase_divergence,
        "SNAP_roi_block_control": block_control,
        "SNAP_dense_full_scene_average_audit": dense_snap_audit,
        "original_snap_all_10_block_shifts_pixels": SNAP_BLOCK_SHIFTS.tolist(),
        "original_snap_arithmetic_mean_block_shift_pixels_not_weighted": float(SNAP_BLOCK_SHIFTS.mean()),
        "original_snap_overall_applied_correction_pixels": SNAP_OVERALL_CORRECTION,
        "source_implied_weighted_mean_block_offset_pixels": -SNAP_OVERALL_CORRECTION,
        "original_native_failure_trace": {"eligible_samples": 17596, "effective_samples_by_native_coherence_squared": 13418.832982350106,
                                           "prior_center_pixels": NATIVE_APPLIED_PRIOR_CENTER, "prior_half_width_pixels": NATIVE_PRIOR_HALF_WIDTH,
                                           "residual_fit_candidate_pixels": NATIVE_REJECTED_RESIDUAL, "resultant": 0.11053793174444959,
                                           "status": "ESD_INCOHERENT"},
        "interpretation": {"positive_snap_control_reproduction": "not reproduced from saved dense pre-ESD I/Q using the pinned source Average formula; see all ten block residuals. The sparse preregistered ROI is an estimator-only support check, not a reproduction of the full-scene logs.",
                           "first_localized_divergence": "master I/Q agrees to numerical precision; first cross-processor difference is in top/bottom secondary I/Q. The native-vs-unflattened-SNAP IFG phase difference is explained by the shared geometric flatten phase, which cancels in the double difference. The saved evidence does not distinguish the cause of secondary I/Q differences.",
                           "scientific_acceptance": False},
        "provenance_limit": "Installed SNAP 13.0.0 operator JAR hash is recorded; the pinned source snapshot is not cryptographically proven to be the JAR's build source.",
    }

    roi_mask_flat = roi.reshape(-1)
    output_arrays = {
        "flat_index": np.flatnonzero(roi_mask_flat),
        "top_reference_row": top_rows_2d.reshape(-1)[roi_mask_flat],
        "bottom_reference_row": bottom_rows_2d.reshape(-1)[roi_mask_flat],
        "range_column": columns.reshape(-1)[roi_mask_flat],
        "top_secondary_geometry_row": top_secondary_rows[roi_mask_flat],
        "top_secondary_geometry_column": top_secondary_cols[roi_mask_flat],
        "bottom_secondary_geometry_row": bottom_secondary_rows[roi_mask_flat],
        "bottom_secondary_geometry_column": bottom_secondary_cols[roi_mask_flat],
        "block_index_zero_based": flat_block[roi_mask_flat],
        "native_valid_mask": native_valid[roi_mask_flat],
        "native_fit_mask": native_fit[roi_mask_flat],
        "snap_iq_valid_mask": snap_iq_valid[roi_mask_flat],
        "snap_coherence_threshold_mask": snap_coh_keep[roi_mask_flat],
        "common_support_mask": common[roi_mask_flat],
        "snap_coherence_5x5": coh_full[roi_mask_flat],
        "snap_coherence_cross_sum_5x5": cross_full[roi_mask_flat],
        "snap_master_power_sum_5x5": mpower_full[roi_mask_flat],
        "snap_secondary_power_sum_5x5": spower_full[roi_mask_flat],
        "snap_coherence_window_count": count_full[roi_mask_flat],
        "effective_weights": np.where(common[roi_mask_flat], coh_full[roi_mask_flat], 0.0),
        "native_sensitivity_rad_per_pixel": native_k_all[roi_mask_flat],
        "snap_sensitivity_rad_per_pixel": k_snap_full[roi_mask_flat],
        "snap_spectral_separation_hz": spectral_full[roi_mask_flat],
        "snap_top_master_iq": snap_top_ref[roi_mask_flat],
        "snap_bottom_master_iq": snap_bottom_ref[roi_mask_flat],
        "snap_top_secondary_iq": snap_top_sec[roi_mask_flat],
        "snap_bottom_secondary_iq": snap_bottom_sec[roi_mask_flat],
        "native_top_master_iq": native_top_ref[roi_mask_flat],
        "native_bottom_master_iq": native_bottom_ref[roi_mask_flat],
        "native_top_secondary_iq": native_top_sec[roi_mask_flat],
        "native_bottom_secondary_iq": native_bottom_sec[roi_mask_flat],
        "snap_top_ifg_cross_product": snap_top_ifg[roi_mask_flat],
        "snap_bottom_ifg_cross_product": snap_bottom_ifg[roi_mask_flat],
        "snap_double_difference": snap_dd[roi_mask_flat],
        "native_top_ifg_cross_product": native_top_ifg[roi_mask_flat],
        "native_bottom_ifg_cross_product": native_bottom_ifg[roi_mask_flat],
        "native_top_geometric_phase_factor": native_top_geometric_phase_factor[roi_mask_flat],
        "native_bottom_geometric_phase_factor": native_bottom_geometric_phase_factor[roi_mask_flat],
        "native_double_difference": native_dd[roi_mask_flat],
    }

    CONFIG_PATH.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
    np.savez_compressed(SAMPLES_PATH, **output_arrays)
    RESULT_PATH.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "# P0820 positive-control ESD 2×2 — 2026-12-11",
        "",
        "## Scope and inputs",
        "",
        f"- Pair: S1A 2024-08-08 → 2024-08-20, IW2/VV; native bursts 0/1, SNAP split bursts 1/2.",
        f"- Locked ROI: x={ROI_X}, y={ROI_Y}, width={ROI_W}, height={ROI_H}; this uses the saved sparse native capture, not a dense reprocessing of the full ROI.",
        f"- Existing SNAP pre-ESD I/Q and native ESD captures were available. No SAFE/orbit/DEM remap, geometry rerun, or historical manifest edit was made.",
        f"- ROI candidates: {candidate_idx.size:,}; native eligible before SNAP intersection: {int(roi_native_fit.sum()):,}; common support after validity and SNAP coherence: {selected.size:,}.",
        "- SNAP coherence: clipped 5×5 sums on the first-burst overlap rectangle; Linear weight is γ for γ>0.3, else 0. Every fit receives the same effective weights. Native production Huber is passed sqrt(weight), so its internal γ² weights equal those same weights.",
        "",
        "## SNAP run and sign conventions",
        "",
        f"- Installed SNAP {version}; ESD operator JAR SHA-256 `{jar_hash}`. Pinned operator source snapshot: `{SNAP_SOURCE_COMMIT}`. The source-to-JAR cryptographic link is not available.",
        "- SNAP logged block shifts (all 10 preserved, px): " + ", ".join(f"{x:+.6f}" for x in SNAP_BLOCK_SHIFTS) + ".",
        f"- SNAP logged overall applied correction: {SNAP_OVERALL_CORRECTION:+.9f} px. The operator defines this as the negative weighted mean block offset, so implied weighted mean offset is {-SNAP_OVERALL_CORRECTION:+.9f} px; arithmetic mean of the ten logs is {SNAP_BLOCK_SHIFTS.mean():+.9f} px and is not that weighted mean.",
        f"- Native failed run: applied prior center {NATIVE_APPLIED_PRIOR_CENTER:+.6f} px; residual candidate {NATIVE_REJECTED_RESIDUAL:+.9f} px; it was rejected at resultant 0.11054, so no residual or total correction was accepted/applied. Its actual bound was ±{NATIVE_PRIOR_HALF_WIDTH:.3f} px, while preregistration listed outer bound ±0.1 px.",
        f"- This matrix uses phase model `wrap(phi + k*residual_shift)` with a common no-alias interval ±{fit_half_width:.6f} px derived from the common-support k values before fitting. This is a diagnostic search interval, not a changed prior.",
        "",
        "## SNAP positive-control check on the fixed support",
        "",
        "The frozen ROI intersects source blocks 3, 4, and part of 5. The following recalculates the pinned SNAP Average formula on the same sparse common-support samples; it is not expected to equal a full-scene block log:",
        "",
        "| Block | N | ROI SNAP Average (px) | Logged full-scene shift (px) | Difference (px) | ROI Periodogram (px) |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for b in block_control:
        avg = b["SNAP_Average_recalculation_on_selected_support"]["correction_pixels"]
        per = b["SNAP_Periodogram_MAX_REAL_on_selected_support"]["correction_pixels"]
        lines.append(f"| {b['block_index_zero_based']} | {b['samples_on_fixed_common_support']} | {avg:+.6f} | {b['original_full_scene_SNAP_logged_block_shift_pixels']:+.6f} | {b['ROI_average_minus_original_log_pixels']:+.6f} | {per:+.6f} |")
    dense_physical = dense_snap_audit["overlap_sets"][1]
    lines += [
        "", "## Dense SNAP log reproduction audit", "",
        "The source formula divides the weighted Doppler sum by the pixel count N, not by Σw; the phase angle is unaffected by its common N divisor. Both physically adjacent sample-pair candidates from the burst timing were calculated; rows 1343/1 are shown below. The other candidate (1342/0) is retained in JSON. Neither changes the conclusion.",
        "", "| Block | Faithful SNAP Average (px) | Original SNAP log (px) | Difference (px) | Mean Linear weight | Phase resultant |", "|---:|---:|---:|---:|---:|---:|"
    ]
    for b in dense_physical["blocks"]:
        lines.append(f"| {b['block_zero_based']} | {b['faithful_snap_average_shift_pixels']:+.6f} | {b['original_snap_logged_shift_pixels']:+.6f} | {b['faithful_minus_logged_pixels']:+.6f} | {b['mean_linear_weight_over_all_pixels']:.3f} | {b['weighted_phase_resultant']:.3f} |")
    lines += [
        "",
        f"Dense reproduction RMSE for row pair 1343/1: {dense_physical['rmse_faithful_snap_average_vs_original_log_pixels']:.6f} px. The source-faithful reconstruction therefore does not reproduce the original SNAP block log from these saved pre-ESD I/Q arrays; the logged shifts are not treated as a verified positive control on this ROI.",
        "The earlier preregistration's `0.95412` is not reproduced as an ESD block phase resultant or traceable to the preserved ten-block log; it remains an unmatched historical metric. The dense source-faithful phase resultants in the ten blocks are only 0.0627–0.1489.",
        "",
        "## Controlled 2×2 and sensitivity replacement",
        "",
        "| Input double difference | Sensitivity | Periodogram MAX_REAL | Native Huber |",
        "|---|---|---:|---:|"
    ]
    display_map = [
        ("SNAP overlap DD", "SNAP source k", "SNAP_overlap_double_difference__SNAP_source_k"),
        ("Native overlap DD", "SNAP source k", "native_overlap_double_difference__SNAP_source_k"),
        ("SNAP overlap DD", "native FD k", "SNAP_overlap_double_difference__native_finite_difference_k"),
        ("Native overlap DD", "native FD k", "native_overlap_double_difference__native_finite_difference_k"),
    ]
    for row, kname, key in display_map:
        f = fits[key]
        p = f["periodogram_MAX_REAL"]
        h = f["native_Huber"]
        ps = f"{p['correction_pixels']:+.6f} / R={p['resultant_at_fit']:.4f} ({p['status']})"
        hs = f"{h['correction_pixels']:+.6f} / R={h['resultant_at_fit']:.4f} ({h['status']})"
        lines.append(f"| {row} | {kname} | {ps} | {hs} |")
    lines += [
        "",
        f"Native k common-support quantiles: {stats_quantiles(k_native)} rad/px.",
        f"SNAP source k common-support quantiles: {stats_quantiles(k_snap)} rad/px.",
        f"Weighted resultant comparison uses {selected.size:,} identical samples and Σw={w.sum():.3f}; N_eff=(Σw)²/Σw²={w.sum()**2/np.dot(w,w):.1f}.",
        "",
        "## First input divergence",
        "",
        "All listed complex comparisons use the same fixed common-support weights; phase quantiles are weighted inverse-CDF quantiles.",
        "",
        "| Stage | Weighted complex correlation | Phase bias (rad) | Phase-difference R | Weighted median |Δφ| (rad) | Weighted p90 |Δφ| (rad) | Median amplitude ratio | Power ratio |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    comparison_order = [
        ("reference_master_complex_samples", "Top reference I/Q"),
        ("secondary_master_complex_samples", "Bottom reference I/Q"),
        ("top_secondary_complex_samples", "Top secondary I/Q"),
        ("bottom_secondary_complex_samples", "Bottom secondary I/Q"),
        ("top_interferogram_cross_products", "Top IFG cross-product"),
        ("bottom_interferogram_cross_products", "Bottom IFG cross-product"),
        ("double_difference_complex_samples", "Double difference"),
    ]
    for stage, label in comparison_order:
        m = comparisons[stage]
        power_ratio = m["comparison_power_sum"] / m["reference_power_sum"]
        lines.append(
            f"| {label} | {m['complex_correlation']:.4f} | {m['weighted_phase_bias_rad']:+.4f} | "
            f"{m['weighted_phase_resultant']:.4f} | {m['weighted_median_abs_phase_difference_rad']:.4f} | "
            f"{m['weighted_p90_abs_phase_difference_rad']:.4f} | "
            f"{m['weighted_median_amplitude_ratio_comparison_over_reference']:.4f} | {power_ratio:.4f} |"
        )
    top_sec = comparisons["top_secondary_complex_samples"]
    top_ifg = comparisons["top_interferogram_cross_products"]
    flatten = native_flattening_check["top_vs_bottom_inferred_geometric_phase_factor"]
    lines += [
        "",
        f"The master samples agree to numerical precision; the first cross-processor difference appears in secondary I/Q (top median |Δφ| {top_sec['weighted_median_abs_phase_difference_rad']:.4f} rad, amplitude ratio {top_sec['weighted_median_amplitude_ratio_comparison_over_reference']:.4f}). The large native-vs-SNAP IFG cross-product phase difference is explained by native geometric flattening: coregistration.py applies the same `flatten_phase` to top and bottom IFGs, and their inferred phase factors match with resultant {flatten['weighted_phase_resultant']:.12f}, median |Δφ| {flatten['weighted_median_abs_phase_difference_rad']:.2e} rad, p90 {flatten['weighted_p90_abs_phase_difference_rad']:.2e} rad. The shared term cancels in DD. The underlying cause of the secondary-I/Q difference is not isolated.",
        f"SNAP-minus-native double-difference phase: weighted bias {phase_divergence['weighted_circular_bias_snap_minus_native_rad']:+.6f} rad, circular-difference resultant {phase_divergence['weighted_resultant_of_phase_difference']:.4f}, median |Δφ| {phase_divergence['median_abs_difference_rad']:.4f} rad, p90 {phase_divergence['p90_abs_difference_rad']:.4f} rad.",
        "",
        "## Limits and acceptance",
        "",
        "- Original full-scene SNAP settings were 10 blocks, Average, coherence threshold 0.3, Linear weights, no supplied azimuth shift. Block 10 and the +0.146916 px outlier remain in the stored original set; the preregistered ROI simply covers blocks 3–5.",
        "- The dense SNAP source-formula audit tested the timing-adjacent row pairs (1342/0 and 1343/1); it did not match the ten logged shifts. A one-line start change did not resolve the discrepancy. No January row-count difference was converted to an azimuth-pixel correction.",
        "- Native finite-difference k was saved from the original estimator-only trace; no sensitivity field was recomputed from geometry here.",
        "- This diagnostic support is sparse (the captured 4×16 grid intersected with the ROI), not a dense ROI validation or broad acceptance result.",
        "- `scientific_acceptance` remains false.",
        "",
        "## Artifacts",
        "",
        f"- Config and input hashes: `{CONFIG_PATH}`",
        f"- Small replay sample arrays/masks/weights: `{SAMPLES_PATH}`",
        f"- Machine-readable results: `{RESULT_PATH}`",
    ]
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"config": str(CONFIG_PATH), "samples": str(SAMPLES_PATH), "results": str(RESULT_PATH), "report": str(REPORT_PATH),
                      "common_samples": int(selected.size), "search_half_width": fit_half_width,
                      "fits": fits, "snap_roi_blocks": block_control, "snap_dense_audit_rmse": dense_physical["rmse_faithful_snap_average_vs_original_log_pixels"],
                      "phase_divergence": phase_divergence}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

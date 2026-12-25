"""Bounded real-data ESD overlap export for the SWEPOS Jan-2024 pair.

This diagnostic deliberately duplicates the public sampling sequence in
coregistration.refine_esd so that the intermediate samples survive failures.
It never applies a candidate shift to a product and labels all bypass-fit
values as diagnostic only.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import time

import numpy as np


REPO = Path(r"E:\project_insar\workspace\insar_monitor_codex_handoff\insar-monitor-p04")
DATA = Path(r"E:\project_insar\SWEPOS_2024_10epochs_20261208")
PAIR = DATA / "B2S" / "swepos-short-baseline-20240105-20240117-20261210"
REFERENCE = DATA / "B2S" / "epoch-0000" / (
    "S1A_IW_SLC__1SSV_20240105T051445_20240105T051448_051967_064784_21F3.SAFE"
)
SECONDARY = PAIR / "secondary-attempt-02" / "STWK-SECONDARY-ATTEMPT-02.SAFE"
REF_ORBIT = DATA / "auxiliary" / "POEORB" / (
    "S1A_OPER_AUX_POEORB_OPOD_20240125T070901_V20240104T225942_20240106T005942.EOF"
)
SEC_ORBIT = DATA / "auxiliary" / "POEORB" / (
    "S1A_OPER_AUX_POEORB_OPOD_20240206T070749_V20240116T225942_20240118T005942.EOF"
)
DEM = DATA / "auxiliary" / "DEM" / (
    "SWEPOS_AOI_COP-DEM_GLO90_EGM2008_to_WGS84_ellipsoidal_expanded_N63.npz"
)


def write_json(path: Path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def stats(values, mask):
    a = np.asarray(values, dtype=np.float64)
    good = np.asarray(mask, dtype=bool) & np.isfinite(a)
    if not np.any(good):
        return {"count": 0}
    q = np.quantile(a[good], [0.01, 0.05, 0.5, 0.95, 0.99])
    aa = np.abs(a[good])
    aq = np.quantile(aa, [0.5, 0.95, 0.99])
    return {
        "count": int(good.sum()),
        "signed_min": float(a[good].min()),
        "signed_p01": float(q[0]),
        "signed_p05": float(q[1]),
        "signed_median": float(q[2]),
        "signed_p95": float(q[3]),
        "signed_p99": float(q[4]),
        "signed_max": float(a[good].max()),
        "abs_min": float(aa.min()),
        "abs_p50": float(aq[0]),
        "abs_p95": float(aq[1]),
        "abs_p99": float(aq[2]),
        "abs_max": float(aa.max()),
        "positive_fraction": float(np.mean(a[good] > 0)),
    }


def doppler_row_phase_slope(burst, rows, columns, speed):
    """Approximate d(SLC phase)/d(positive source-row pixel) from TOPS metadata."""
    ranges = burst.starting_range + np.asarray(columns, dtype=float) * burst.range_pixel_spacing
    fm = burst.fm_rate(ranges)
    dc = burst.doppler(ranges)
    fm0 = float(burst.fm_rate(burst.starting_range))
    dc0 = float(burst.doppler(burst.starting_range))
    ks = 2.0 * speed * burst.steering_rate / burst.wavelength
    kt = ks / (1.0 - ks / fm)
    dt = burst.azimuth_interval
    eta = (np.asarray(rows, dtype=float) - burst.lines // 2) * dt
    eta_ref = dc0 / fm0 - dc / fm
    carrier_derivative = 2.0 * np.pi * kt * (eta - eta_ref) * dt
    # Positive source-row sampling convention: Doppler phase advance plus the
    # derivative of the explicitly restored TOPS carrier.
    return 2.0 * np.pi * dc * dt + carrier_derivative


def diagnostic_candidate(top, bottom, sensitivity, valid, coherence, minimum_coherence, bound):
    """Run the estimator's pre-rejection fit as an explicitly unsafe diagnostic."""
    from isce2_s1.esd import _eligible_samples, _golden_minimum, _huber_cost, _wrap

    top, bottom, k, mask, weights, _ = _eligible_samples(
        top, bottom, sensitivity, valid, coherence, minimum_coherence
    )
    count = int(mask.sum())
    if count < 3:
        return {"available": False, "reason": "fewer than three eligible samples"}
    ta, ba = np.abs(top[mask]), np.abs(bottom[mask])
    phase = np.angle((top[mask] / ta) * np.conj(bottom[mask] / ba))
    k = k[mask].astype(float, copy=False)
    w = weights[mask].astype(float, copy=False)
    selection = np.linspace(0, count - 1, min(count, 65536), dtype=np.int64)
    p0, k0, w0 = phase[selection], k[selection], w[selection]
    objective = lambda shift: _huber_cost(p0, k0, w0, shift)
    grid = np.linspace(-bound, bound, 65)
    loss = np.asarray([objective(s) for s in grid])
    best = int(np.argmin(loss))
    left = grid[max(0, best - 1)]
    right = grid[min(len(grid) - 1, best + 1)]
    correction = _golden_minimum(objective, float(left), float(right))
    for _ in range(20):
        residual = _wrap(phase + k * correction)
        median = np.median(residual)
        scale = 1.4826 * np.median(np.abs(_wrap(residual - median)))
        cutoff = min(0.75, max(0.05, 1.5 * float(scale)))
        robust = np.minimum(1.0, cutoff / np.maximum(np.abs(residual), 1.0e-15))
        rw = w * robust
        information = float(np.dot(rw, k * k))
        if not math.isfinite(information) or information <= 0:
            return {"available": False, "reason": "no finite shift information"}
        step = -float(np.dot(rw * k, residual)) / information
        trial = float(np.clip(correction + step, -bound, bound))
        change = abs(trial - correction)
        correction = trial
        if change < 1.0e-11:
            break
    residual = _wrap(phase + k * correction)
    resultant = float(abs(np.dot(w, np.exp(1j * residual)) / w.sum()))
    median = float(np.median(residual))
    scale = float(1.4826 * np.median(np.abs(_wrap(residual - median))))
    inliers = np.abs(residual) <= min(1.5, max(0.20, 3.0 * scale))
    return {
        "available": True,
        "candidate_shift_pixels_diagnostic_only": float(correction),
        "candidate_objective": float(objective(correction)),
        "resultant_before_admission": resultant,
        "residual_scale_rad": scale,
        "inlier_count": int(inliers.sum()),
        "eligible_count": count,
        "distance_to_prior_boundary_pixels": float(bound - abs(correction)),
        "at_or_near_boundary": bool(bound - abs(correction) <= max(1e-8, 0.02 * bound)),
        "diagnostic_grid": [
            {"shift_pixels": float(s), "weighted_huber_cost": float(v)}
            for s, v in zip(grid, loss)
        ],
        "residual_phase_rad": residual,
        "inlier_mask": inliers,
    }


def load_context():
    sys.path.insert(0, str(REPO / "src"))
    from isce2_s1.geometry import RegularDEM
    from isce2_s1.pipeline import PairConfig, prepare_swath
    from isce2_s1.coregistration import match_bursts

    config = PairConfig(
        swath="IW2", polarization="VV", coregistration="geometry", backend="native",
        half_width=4, resampling_kernel="lanczos", terrain_visibility=False,
        memory_limit_mb=256,
    )
    reference = prepare_swath(REFERENCE, REF_ORBIT, config)
    secondary = prepare_swath(SECONDARY, SEC_ORBIT, config)
    dem = RegularDEM.load(DEM)
    matches = match_bursts(reference, secondary, dem)
    return reference, secondary, dem, matches


def sample_overlap(reference, secondary, dem, matches, range_step, azimuth_step,
                   epsilons, window_sizes, max_samples, export_raw=False):
    from isce2_s1.coregistration import map_to_secondary, sample_burst
    from isce2_s1.filtering import coherence
    from isce2_s1.phase import interferogram

    sampling = dict(half_width=4, backend="native", resampling_kernel="lanczos",
                    memory_limit_mb=256, max_source_pixels=256 * 1024**2 // 64)
    chunks = {w: {eps: [] for eps in epsilons} for w in window_sizes}
    raw = []
    total = 0
    for (rtop, stop), (rbot, sbot) in zip(matches, matches[1:]):
        start_time = max(rtop.sensing_start, rbot.sensing_start)
        end_time = min(rtop.sensing_stop, rbot.sensing_stop)
        if end_time <= start_time:
            continue
        first = max(0, int(np.ceil((start_time - rtop.sensing_start) / rtop.azimuth_interval)))
        last = min(rtop.lines, int(np.floor((end_time - rtop.sensing_start) / rtop.azimuth_interval)) + 1)
        columns = np.arange(5, rtop.samples - 5, range_step, dtype=float)
        all_rows = np.arange(first, last, azimuth_step, dtype=float)
        _, velocity = secondary.orbit.interpolate(stop.sensing_mid)
        speed = float(np.linalg.norm(velocity))
        for offset in range(0, len(all_rows), 16):
            yy, xx = np.meshgrid(all_rows[offset:offset + 16], columns, indexing="ij")
            if not yy.size:
                continue
            if total + yy.size > max_samples:
                raise RuntimeError(f"ESD_RESOURCE_LIMIT: overlap samples exceed {max_samples}")
            m = map_to_secondary(reference, secondary, rtop, stop, dem, yy, xx)
            rb_rows = (m.reference_times - rbot.sensing_start) / rbot.azimuth_interval
            rb_cols = (m.reference_ranges - rbot.starting_range) / rbot.range_pixel_spacing
            sb_rows = (m.secondary_times - sbot.sensing_start) / sbot.azimuth_interval
            sb_cols = (m.secondary_ranges - sbot.starting_range) / sbot.range_pixel_spacing
            top_ref, a = sample_burst(reference, rtop, yy, xx, **sampling)
            bot_ref, b = sample_burst(reference, rbot, rb_rows, rb_cols, **sampling)
            top_sec, c = sample_burst(secondary, stop, m.secondary_rows, m.secondary_columns, **sampling)
            bot_sec, d = sample_burst(secondary, sbot, sb_rows, sb_cols, **sampling)
            base = m.valid & a & b & c & d
            top_ifg, _ = interferogram(top_ref, top_sec, valid=base, flatten_phase=m.flatten_phase)
            bot_ifg, _ = interferogram(bot_ref, bot_sec, valid=base, flatten_phase=m.flatten_phase)
            coherence_by_window = {}
            for width in window_sizes:
                ct, ctgood = coherence(top_ref, top_sec, valid=base, window=(width, width),
                    min_samples=3, flatten_phase=m.flatten_phase)
                cb, cbgood = coherence(bot_ref, bot_sec, valid=base, window=(width, width),
                    min_samples=3, flatten_phase=m.flatten_phase)
                coherence_by_window[width] = (ct, cb, ctgood, cbgood)
            sensitivity_by_epsilon = {}
            for eps in epsilons:
                double = []
                step_valid = base.copy()
                for delta in (-eps, eps):
                    st, ok1 = sample_burst(secondary, stop, m.secondary_rows + delta,
                        m.secondary_columns, **sampling)
                    sb, ok2 = sample_burst(secondary, sbot, sb_rows + delta, sb_cols, **sampling)
                    step_valid &= ok1 & ok2
                    double.append((top_ref * np.conj(st)) * np.conj(bot_ref * np.conj(sb)))
                k = np.angle(double[1] * np.conj(double[0])) / (2.0 * eps)
                sensitivity_by_epsilon[eps] = (k, step_valid & np.isfinite(k))
            k_base = sensitivity_by_epsilon[0.002][0] if 0.002 in sensitivity_by_epsilon else next(iter(sensitivity_by_epsilon.values()))[0]
            analytic = doppler_row_phase_slope(sbot, sb_rows, sb_cols, speed) - doppler_row_phase_slope(
                stop, m.secondary_rows, m.secondary_columns, speed
            )
            total += yy.size
            for width, (ct, cb, ctgood, cbgood) in coherence_by_window.items():
                for eps, (k, step_good) in sensitivity_by_epsilon.items():
                    chunks[width][eps].append({
                        "top_ifg": top_ifg.ravel(), "bottom_ifg": bot_ifg.ravel(),
                        "sensitivity": k.ravel(), "valid": (step_good & ctgood & cbgood).ravel(),
                        "coherence": np.minimum(ct, cb).ravel(),
                        "top_coherence": ct.ravel(), "bottom_coherence": cb.ravel(),
                    })
            if export_raw:
                ct, cb, ctgood, cbgood = coherence_by_window[3]
                k, step_good = sensitivity_by_epsilon[0.002]
                raw.append({
                    "row_index": yy.astype(np.int32).ravel(),
                    "column_index": xx.astype(np.int32).ravel(),
                    "reference_bottom_rows": rb_rows.astype(np.float32).ravel(),
                    "reference_bottom_columns": rb_cols.astype(np.float32).ravel(),
                    "secondary_top_rows": m.secondary_rows.astype(np.float32).ravel(),
                    "secondary_top_columns": m.secondary_columns.astype(np.float32).ravel(),
                    "secondary_bottom_rows": sb_rows.astype(np.float32).ravel(),
                    "secondary_bottom_columns": sb_cols.astype(np.float32).ravel(),
                    "top_ref": top_ref.ravel(), "bottom_ref": bot_ref.ravel(),
                    "top_sec": top_sec.ravel(), "bottom_sec": bot_sec.ravel(),
                    "top_ref_amplitude": np.abs(top_ref).astype(np.float32).ravel(),
                    "bottom_ref_amplitude": np.abs(bot_ref).astype(np.float32).ravel(),
                    "top_sec_amplitude": np.abs(top_sec).astype(np.float32).ravel(),
                    "bottom_sec_amplitude": np.abs(bot_sec).astype(np.float32).ravel(),
                    "top_ifg": top_ifg.ravel(), "bottom_ifg": bot_ifg.ravel(),
                    "top_coherence": ct.astype(np.float32).ravel(),
                    "bottom_coherence": cb.astype(np.float32).ravel(),
                    "double_difference_phase": np.angle(top_ifg * np.conj(bot_ifg)).astype(np.float32).ravel(),
                    "sensitivity_rad_per_pixel": k.astype(np.float32).ravel(),
                    "doppler_sensitivity_rad_per_pixel": analytic.astype(np.float32).ravel(),
                    "geometry_valid": m.valid.ravel(),
                    "top_ref_sample_valid": a.ravel(), "bottom_ref_sample_valid": b.ravel(),
                    "top_sec_sample_valid": c.ravel(), "bottom_sec_sample_valid": d.ravel(),
                    "base_support_valid": base.ravel(),
                    "top_coherence_valid": ctgood.ravel(), "bottom_coherence_valid": cbgood.ravel(),
                    "finite_difference_sample_valid": step_good.ravel(),
                })
    return chunks, raw, total


def merge_chunks(chunks):
    keys = chunks[0].keys()
    return {key: np.concatenate([chunk[key] for chunk in chunks]) for key in keys}


def evaluate(top, bottom, sensitivity, valid, coherence_values, minimum_coherence,
             bound, include_curve=False):
    from isce2_s1.errors import ProcessingError
    from isce2_s1.esd import estimate_esd, esd_preflight, _eligible_samples

    preflight = esd_preflight(top, bottom, sensitivity, valid=valid,
        coherence=coherence_values, minimum_coherence=minimum_coherence,
        max_abs_shift=bound, min_samples=32)
    _, _, k, eligible, _, _ = _eligible_samples(top, bottom, sensitivity, valid,
        coherence_values, minimum_coherence)
    result = {
        "minimum_coherence": minimum_coherence,
        "prior": {"center_pixels": 0.0, "half_width_pixels": bound,
                  "source": "NONE; diagnostic bound only, no acquisition-bound evidence"},
        "preflight": preflight,
        "signed_sensitivity_rad_per_pixel": stats(k, eligible),
    }
    try:
        estimate = estimate_esd(top, bottom, sensitivity, valid=valid, coherence=coherence_values,
            minimum_coherence=minimum_coherence, max_abs_shift=bound, min_samples=32)
        result["estimator"] = {"status": "ACCEPTED_NUMERICALLY", **asdict(estimate)}
    except ProcessingError as exc:
        result["estimator"] = {"status": "REJECTED", "stage": "estimate_esd",
                               "code": exc.code, "message": str(exc)}
    candidate = diagnostic_candidate(top, bottom, sensitivity, valid, coherence_values,
                                     minimum_coherence, bound)
    if candidate.get("available"):
        residual = candidate.pop("residual_phase_rad")
        inliers = candidate.pop("inlier_mask")
        result["candidate_diagnostic_only"] = candidate
        if include_curve:
            result["candidate_residual_phase_rad"] = residual.astype(np.float32)
            result["candidate_inlier_mask"] = inliers
    else:
        result["candidate_diagnostic_only"] = candidate
    return result


def run(output: Path):
    sys.path.insert(0, str(REPO / "src"))
    from isce2_s1 import __version__
    from isce2_s1._native import backend_info
    from isce2_s1.esd import esd_preflight

    start = time.monotonic()
    reference, secondary, dem, matches = load_context()
    output.mkdir(parents=True, exist_ok=True)
    default_eps = [0.001, 0.002, 0.004]
    windows = [3, 5, 7]
    default_chunks, raw_chunks, sampled = sample_overlap(
        reference, secondary, dem, matches, 16, 4, default_eps, windows, 200_000, export_raw=True
    )
    arrays_by_window = {w: {eps: merge_chunks(default_chunks[w][eps]) for eps in default_eps}
                        for w in windows}
    base = arrays_by_window[3][0.002]
    sample_arrays = {key: np.concatenate([part[key] for part in raw_chunks]) for key in raw_chunks[0]}
    eligibility = (base["valid"] & np.isfinite(base["top_ifg"]) & np.isfinite(base["bottom_ifg"])
                   & (np.abs(base["top_ifg"]) > 0) & (np.abs(base["bottom_ifg"]) > 0)
                   & np.isfinite(base["coherence"]) & (base["coherence"] >= 0.3))
    absolute = np.abs(base["sensitivity"])
    extreme = np.argsort(np.where(eligibility, absolute, -1))[-32:][::-1]
    extreme_rows = []
    for idx in extreme:
        if not eligibility[idx]:
            continue
        extreme_rows.append({
            "sample_index": int(idx), "row": int(sample_arrays["row_index"][idx]),
            "column": int(sample_arrays["column_index"][idx]),
            "signed_sensitivity_rad_per_pixel": float(base["sensitivity"][idx]),
            "top_coherence": float(base["top_coherence"][idx]),
            "bottom_coherence": float(base["bottom_coherence"][idx]),
            "top_ref_amplitude": float(sample_arrays["top_ref_amplitude"][idx]),
            "bottom_ref_amplitude": float(sample_arrays["bottom_ref_amplitude"][idx]),
            "top_sec_amplitude": float(sample_arrays["top_sec_amplitude"][idx]),
            "bottom_sec_amplitude": float(sample_arrays["bottom_sec_amplitude"][idx]),
        })
    results = []
    fit_arrays = {}
    for window in windows:
        for eps in default_eps:
            data = arrays_by_window[window][eps]
            for minimum_coherence in (0.3, 0.4):
                for bound in (0.1, 0.02):
                    row = {
                        "sampling": {"range_step_full_resolution_pixels": 16,
                                     "azimuth_step_full_resolution_pixels": 4},
                        "coherence_window_on_sample_grid": [window, window],
                        "coherence_window_center_span_full_resolution_pixels": [
                            (window - 1) * 4, (window - 1) * 16
                        ],
                        "finite_difference_step_pixels": eps,
                        **evaluate(data["top_ifg"], data["bottom_ifg"], data["sensitivity"],
                                   data["valid"], data["coherence"], minimum_coherence, bound,
                                   include_curve=(window == 3 and eps == 0.002 and minimum_coherence in (0.3, 0.4))),
                    }
                    if "candidate_residual_phase_rad" in row:
                        fit_arrays[f"residual_w{window}_eps{eps}_coh{minimum_coherence}_bound{bound}"] = row.pop("candidate_residual_phase_rad")
                        fit_arrays[f"inliers_w{window}_eps{eps}_coh{minimum_coherence}_bound{bound}"] = row.pop("candidate_inlier_mask")
                    results.append(row)
    step_compare = []
    analytic = sample_arrays["doppler_sensitivity_rad_per_pixel"].astype(float)
    for eps in default_eps:
        data = arrays_by_window[3][eps]
        mask = data["valid"] & np.isfinite(data["coherence"]) & (data["coherence"] >= 0.3)
        observed = data["sensitivity"]
        common = mask & np.isfinite(analytic)
        difference = observed[common] - analytic[common]
        step_compare.append({
            "step_pixels": eps,
            "support_samples": int(common.sum()),
            "sensitivity_rad_per_pixel": stats(observed, common),
            "doppler_model_rad_per_pixel": stats(analytic, common),
            "median_signed_difference_rad_per_pixel": float(np.median(difference)) if difference.size else None,
            "p95_abs_difference_rad_per_pixel": float(np.quantile(np.abs(difference), 0.95)) if difference.size else None,
            "pearson_correlation": float(np.corrcoef(observed[common], analytic[common])[0, 1]) if common.sum() > 2 else None,
        })
    stride_results = []
    for range_step, azimuth_step in ((8, 2), (32, 8)):
        stride_chunks, _, count = sample_overlap(reference, secondary, dem, matches,
            range_step, azimuth_step, [0.002], [3], 2_000_000, export_raw=False)
        d = merge_chunks(stride_chunks[3][0.002])
        for min_coh in (0.3, 0.4):
            for bound in (0.1, 0.02):
                stride_results.append({
                    "sampling": {"range_step_full_resolution_pixels": range_step,
                                 "azimuth_step_full_resolution_pixels": azimuth_step,
                                 "sampled_count": count},
                    "coherence_window_on_sample_grid": [3, 3],
                    "coherence_window_center_span_full_resolution_pixels": [2 * azimuth_step, 2 * range_step],
                    **evaluate(d["top_ifg"], d["bottom_ifg"], d["sensitivity"], d["valid"],
                               d["coherence"], min_coh, bound),
                })
    finite = np.isfinite(sample_arrays["doppler_sensitivity_rad_per_pixel"])
    summary = {
        "schema_version": "swepos-esd-overlap-diagnostic/1",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "pair": "2024-01-05 -> 2024-01-17",
        "provenance": {
            "repository": str(REPO), "commit": subprocess.check_output(
                ["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip(),
            "engine_version": __version__, "native_backend": backend_info(),
            "reference_safe": str(REFERENCE), "secondary_safe": str(SECONDARY),
            "reference_orbit": str(REF_ORBIT), "secondary_orbit": str(SEC_ORBIT),
            "ellipsoidal_dem": str(DEM),
            "reference_acquisition": reference.acquisition_id,
            "secondary_acquisition": secondary.acquisition_id,
            "matched_bursts": [{"reference_index": a.index, "secondary_index": b.index,
                                "overlap_seconds": max(0.0, min(a.sensing_stop, b.sensing_stop)
                                    - max(a.sensing_start, b.sensing_start))}
                               for a, b in matches],
            "prior_status": "NONE; zero-centred bounds below are diagnostic only",
            "production_sampling": {"range_step": 16, "azimuth_step": 4,
                                    "finite_difference_step_pixels": 0.002,
                                    "coherence_window": [3, 3], "coherence_min_samples": 3,
                                    "coherence_weights": "min(top,bottom) squared in estimator"},
        },
        "diagnostic_limits": {
            "max_samples_by_run": 200000,
            "main_sample_count": sampled,
            "main_sample_record": "all sparse overlap samples, including rejected samples",
            "candidate_values": "diagnostic only; never applied",
            "sensitivity_sample_valid_count": int(finite.sum()),
            "eligible_default_coh03": int(eligibility.sum()),
            "signed_sensitivity_rad_per_pixel": stats(sample_arrays["sensitivity_rad_per_pixel"], eligibility),
            "doppler_sensitivity_rad_per_pixel": stats(sample_arrays["doppler_sensitivity_rad_per_pixel"], eligibility & finite),
            "doppler_model_comparison": step_compare,
            "extreme_abs_sensitivity_samples": extreme_rows,
        },
        "window_step_sweep": results,
        "sparse_sampling_sweep": stride_results,
        "elapsed_seconds": time.monotonic() - start,
        "scientific_acceptance": False,
    }
    sample_arrays.update(fit_arrays)
    np.savez_compressed(output / "esd_overlap_samples.npz", **sample_arrays)
    write_json(output / "esd_overlap_diagnostic.json", summary)
    print(json.dumps({
        "samples": sampled, "eligible_default_coh03": int(eligibility.sum()),
        "output": str(output), "elapsed_seconds": summary["elapsed_seconds"],
        "default_preflight": next(r["preflight"] for r in results
            if r.get("coherence_window_on_sample_grid") == [3, 3]
            and r.get("finite_difference_step_pixels") == 0.002
            and r.get("minimum_coherence") == 0.3 and r.get("prior", {}).get("half_width_pixels") == 0.1),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=REPO / "reports" / "swepos-native-diagnostics-20261210")
    args = parser.parse_args()
    run(args.output_dir)

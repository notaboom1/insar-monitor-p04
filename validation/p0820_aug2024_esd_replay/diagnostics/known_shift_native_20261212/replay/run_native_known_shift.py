from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def finite_difference_sensitivity(dd_minus, dd_plus, half_step: float):
    """Central phase derivative without complex64 product underflow.

    Promote before multiplying: a representable low-amplitude complex64 DD
    may have an unrepresentable or subnormal squared magnitude. The caller
    keeps the original support and eligibility masks.
    """
    minus = np.asarray(dd_minus, dtype=np.complex128)
    plus = np.asarray(dd_plus, dtype=np.complex128)
    return np.angle(plus * np.conj(minus)) / (2.0 * half_step)


def analytic_carrier_phase(burst, speed: float, rows, columns):
    """Independent closed-form signal model; intentionally not engine carrier_phase."""
    rows, columns = np.broadcast_arrays(np.asarray(rows, float), np.asarray(columns, float))
    ranges = burst.starting_range + columns * burst.range_pixel_spacing
    fm = burst.fm_rate(ranges)
    dc = burst.doppler(ranges)
    fm0 = float(burst.fm_rate(burst.starting_range))
    dc0 = float(burst.doppler(burst.starting_range))
    steering_term = 2.0 * speed * burst.steering_rate / burst.wavelength
    effective_rate = steering_term / (1.0 - steering_term / fm)
    eta = (rows - burst.lines // 2) * burst.azimuth_interval
    eta_reference = dc0 / fm0 - dc / fm
    return np.pi * effective_rate * (eta - eta_reference) ** 2


def analytic_carrier_derivative(burst, speed: float, rows, columns):
    rows, columns = np.broadcast_arrays(np.asarray(rows, float), np.asarray(columns, float))
    ranges = burst.starting_range + columns * burst.range_pixel_spacing
    fm = burst.fm_rate(ranges)
    dc = burst.doppler(ranges)
    fm0 = float(burst.fm_rate(burst.starting_range))
    dc0 = float(burst.doppler(burst.starting_range))
    steering_term = 2.0 * speed * burst.steering_rate / burst.wavelength
    effective_rate = steering_term / (1.0 - steering_term / fm)
    eta = (rows - burst.lines // 2) * burst.azimuth_interval
    eta_reference = dc0 / fm0 - dc / fm
    # derivative with respect to the zero-based azimuth row coordinate
    return (2.0 * np.pi * effective_rate * (eta - eta_reference)
            * burst.azimuth_interval)


def make_burst(Burst, RangePolynomial, index: int, fm_rate: float):
    lines, samples = 256, 80
    return Burst(
        index=index,
        measurement=Path(f"synthetic-known-shift-burst-{index}.tiff"),
        line_offset=0,
        lines=lines,
        samples=samples,
        sensing_start=0.0,
        azimuth_interval=0.0020555563,
        starting_range=850000.0,
        range_pixel_spacing=2.3,
        wavelength=0.05546576,
        steering_rate=0.017,
        fm_rate=RangePolynomial(0.0, (fm_rate,)),
        doppler=RangePolynomial(0.0, (0.0,)),
        first_valid=np.zeros(lines, dtype=np.int64),
        last_valid=np.full(lines, samples - 1, dtype=np.int64),
    )


def make_source(burst, speed: float):
    rows, columns = np.mgrid[:burst.lines, :burst.samples]
    # A deterministic positive range-only scene keeps its phase derivative
    # independent of the expected coordinate shift. No engine sampler is used
    # to create the source or the truth.
    amplitude = 1.0 + 0.15 * np.cos(2.0 * np.pi * columns / 17.0)
    amplitude = np.where((columns >= 44) & (columns <= 50), 1.0e-5, amplitude)
    amplitude = np.where((columns >= 54) & (columns <= 58), 0.0, amplitude)
    source = amplitude * np.exp(1j * analytic_carrier_phase(burst, speed, rows, columns))
    return np.asarray(source, dtype=np.complex64)


def load_repo_modules(repo: Path):
    source_root = str((repo / 'src').resolve())
    while source_root in sys.path:
        sys.path.remove(source_root)
    sys.path.insert(0, source_root)
    source_root_path = Path(source_root)
    names = (
        "isce2_s1.coregistration",
        "isce2_s1.geometry",
        "isce2_s1.esd",
        "isce2_s1.phase",
        "isce2_s1.filtering",
        "isce2_s1._native",
    )
    modules = {name: importlib.import_module(name) for name in names}
    for name, module in modules.items():
        module_path = Path(module.__file__).resolve()
        if source_root_path not in module_path.parents:
            raise RuntimeError(f"{name} loaded outside checkout source: {module_path}")
    return modules


def jsonable(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, Path):
        return str(value)
    raise TypeError(type(value).__name__)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--preregistration", type=Path,
                        default=Path(__file__).with_name("known_shift_preregistration.json"))
    args = parser.parse_args()
    repo, out_dir = args.repo.resolve(), args.output_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    prereg_path = args.preregistration.resolve()
    prereg_bytes = prereg_path.read_bytes()
    prereg = json.loads(prereg_bytes)
    expected_offsets = [float(value) for value in prereg["injected_secondary_sampling_offsets_px"]]
    eps = float(prereg["finite_difference"]["eps_px"])
    half_eps = float(prereg["finite_difference"]["half_eps_px"])
    prior = float(prereg["production_esd_gates"]["maximum_shift_prior_half_width_px"])
    if expected_offsets != [0.0, -0.002, 0.002, -0.005, 0.005, -0.01, 0.01]:
        raise RuntimeError("The saved preregistered shift set changed")
    if not math.isclose(eps, 0.002) or not math.isclose(half_eps, 0.001) or not math.isclose(prior, 0.012):
        raise RuntimeError("The saved preregistered FD/prior changed")

    git_status_before = subprocess.check_output(
        ["git", "status", "--short"], cwd=repo, text=True).splitlines()

    modules = load_repo_modules(repo)
    from isce2_s1.models import Burst, RangePolynomial
    from isce2_s1.phase import interferogram, resample_tops
    from isce2_s1.filtering import coherence
    from isce2_s1.esd import estimate_esd, esd_preflight
    from isce2_s1._native import backend_info

    backend = backend_info()
    if not backend["available"] or backend["backend"] != "native":
        raise RuntimeError(f"Native backend is required, got {backend}")

    speed = float(prereg["resampler"]["speed_m_s"])
    top = make_burst(Burst, RangePolynomial, 0,
                     float(prereg["resampler"]["fm_rate_top_hz_s"]))
    bottom = make_burst(Burst, RangePolynomial, 1,
                        float(prereg["resampler"]["fm_rate_bottom_hz_s"]))
    top_source, bottom_source = make_source(top, speed), make_source(bottom, speed)
    top_rows = np.arange(*prereg["resampler"]["top_output_rows"], dtype=float)[:, None]
    bottom_rows = np.arange(*prereg["resampler"]["bottom_output_rows"], dtype=float)[:, None]
    columns = np.arange(*prereg["resampler"]["output_columns"], dtype=float)[None, :]
    top_rows, top_columns = np.broadcast_arrays(top_rows, columns)
    bottom_rows, bottom_columns = np.broadcast_arrays(bottom_rows, columns)
    if top_rows.shape != bottom_rows.shape:
        raise RuntimeError("Preregistered top/bottom overlap grids differ")

    sampling_options = dict(half_width=4, backend="native", resampling_kernel="lanczos")
    top_reference, top_reference_valid = resample_tops(
        top_source, top, speed, top_rows, top_columns, **sampling_options)
    bottom_reference, bottom_reference_valid = resample_tops(
        bottom_source, bottom, speed, bottom_rows, bottom_columns, **sampling_options)

    def measure(offset: float):
        top_secondary, top_secondary_valid = resample_tops(
            top_source, top, speed, top_rows + offset, top_columns, **sampling_options)
        bottom_secondary, bottom_secondary_valid = resample_tops(
            bottom_source, bottom, speed, bottom_rows + offset, bottom_columns, **sampling_options)
        top_input_valid = top_reference_valid & top_secondary_valid
        bottom_input_valid = bottom_reference_valid & bottom_secondary_valid
        top_ifg, top_ifg_valid = interferogram(
            top_reference, top_secondary, valid=top_input_valid)
        bottom_ifg, bottom_ifg_valid = interferogram(
            bottom_reference, bottom_secondary, valid=bottom_input_valid)
        top_coherence, top_coherence_valid = coherence(
            top_reference, top_secondary, valid=top_input_valid,
            window=(3, 3), min_samples=3)
        bottom_coherence, bottom_coherence_valid = coherence(
            bottom_reference, bottom_secondary, valid=bottom_input_valid,
            window=(3, 3), min_samples=3)
        base_valid = (top_ifg_valid & bottom_ifg_valid &
                      top_coherence_valid & bottom_coherence_valid)
        weights_coherence = np.minimum(top_coherence, bottom_coherence)
        weights_coherence = np.where(base_valid, weights_coherence, np.nan)
        dd = top_ifg * np.conj(bottom_ifg)
        dd[~base_valid] = 0.0 + 0.0j
        return {
            "top_reference": top_reference,
            "bottom_reference": bottom_reference,
            "top_secondary": top_secondary,
            "bottom_secondary": bottom_secondary,
            "top_reference_valid": top_reference_valid,
            "bottom_reference_valid": bottom_reference_valid,
            "top_secondary_valid": top_secondary_valid,
            "bottom_secondary_valid": bottom_secondary_valid,
            "top_ifg": top_ifg,
            "bottom_ifg": bottom_ifg,
            "top_ifg_valid": top_ifg_valid,
            "bottom_ifg_valid": bottom_ifg_valid,
            "top_coherence": top_coherence,
            "bottom_coherence": bottom_coherence,
            "top_coherence_valid": top_coherence_valid,
            "bottom_coherence_valid": bottom_coherence_valid,
            "coherence": weights_coherence,
            "valid": base_valid,
            "dd": dd,
        }

    analytic_k = (
        analytic_carrier_derivative(bottom, speed, bottom_rows, bottom_columns)
        - analytic_carrier_derivative(top, speed, top_rows, top_columns)
    )

    saved = {
        "source_top_iq": top_source,
        "source_bottom_iq": bottom_source,
        "top_rows": top_rows,
        "bottom_rows": bottom_rows,
        "columns": top_columns,
        "analytic_sensitivity_rad_per_px": analytic_k,
    }
    records = []
    perturbations = (-eps, -half_eps, half_eps, eps)
    for index, injected in enumerate(expected_offsets):
        base = measure(injected)
        perturb_measures = [measure(injected + perturbation)
                            for perturbation in perturbations]
        common_support = base["valid"].copy()
        for item in perturb_measures:
            common_support &= item["valid"]
        minus_eps = perturb_measures[0]["dd"]
        minus_half = perturb_measures[1]["dd"]
        plus_half = perturb_measures[2]["dd"]
        plus_eps = perturb_measures[3]["dd"]
        dd_stack = np.stack([minus_eps, minus_half, plus_half, plus_eps])
        support_stack = np.stack([item["valid"] for item in perturb_measures])
        k_eps = finite_difference_sensitivity(minus_eps, plus_eps, eps)
        k_half = finite_difference_sensitivity(minus_half, plus_half, half_eps)
        k_eps[~common_support] = np.nan
        k_half[~common_support] = np.nan

        preflight = esd_preflight(
            base["top_ifg"], base["bottom_ifg"], k_eps,
            valid=common_support, coherence=base["coherence"],
            minimum_coherence=0.3, max_abs_shift=prior, min_samples=32)
        estimate = estimate_esd(
            base["top_ifg"], base["bottom_ifg"], k_eps,
            valid=common_support, coherence=base["coherence"],
            minimum_coherence=0.3, max_abs_shift=prior, min_samples=32)
        total_offset = float(injected + estimate.offset_pixels)

        # Apply the estimate only through the actual native TOPS resampler,
        # then measure any residual with a fresh FD sensitivity at that point.
        corrected = measure(total_offset)
        corrected_perturbs = [measure(total_offset + perturbation)
                              for perturbation in perturbations]
        residual_support = corrected["valid"].copy()
        for item in corrected_perturbs:
            residual_support &= item["valid"]
        residual_k = finite_difference_sensitivity(
            corrected_perturbs[0]["dd"], corrected_perturbs[3]["dd"], eps)
        residual_k[~residual_support] = np.nan
        residual_preflight = esd_preflight(
            corrected["top_ifg"], corrected["bottom_ifg"], residual_k,
            valid=residual_support, coherence=corrected["coherence"],
            minimum_coherence=0.3, max_abs_shift=prior, min_samples=32)
        residual = estimate_esd(
            corrected["top_ifg"], corrected["bottom_ifg"], residual_k,
            valid=residual_support, coherence=corrected["coherence"],
            minimum_coherence=0.3, max_abs_shift=prior, min_samples=32)

        fit_eligible = (common_support & np.isfinite(base["coherence"]) &
                        (base["coherence"] >= 0.3) & (base["coherence"] > 0) &
                        (np.abs(base["top_ifg"]) > 0) &
                        (np.abs(base["bottom_ifg"]) > 0) & np.isfinite(k_eps) &
                        (np.abs(k_eps) > 1e-8))
        fd_eps_values = k_eps[fit_eligible]
        fd_half_values = k_half[fit_eligible]
        analytic_values = analytic_k[fit_eligible]
        k_eps_median = float(np.median(fd_eps_values))
        k_half_median = float(np.median(fd_half_values))
        k_analytic_median = float(np.median(analytic_values))
        fd_convergence = float(np.max(np.abs(fd_eps_values - fd_half_values)))
        analytic_error = float(np.max(np.abs(fd_eps_values - analytic_values)))
        coherence_valid = (base["valid"] & np.isfinite(base["coherence"]) &
                           (base["coherence"] >= 0.3) & (base["coherence"] > 0))
        corrected_coherence_valid = (
            corrected["valid"] & np.isfinite(corrected["coherence"]) &
            (corrected["coherence"] >= 0.3) & (corrected["coherence"] > 0))
        correction_error = abs(float(estimate.offset_pixels) + float(injected))
        residual_magnitude = abs(float(residual.offset_pixels))
        ambiguity_pass = bool(prior < float(estimate.ambiguity_limit_pixels))
        production_gate_pass = bool(
            estimate.samples >= 32 and estimate.resultant >= 0.5 and ambiguity_pass)
        error_pass = correction_error <= 0.001
        residual_pass = residual_magnitude <= 0.001 and abs(total_offset) <= 0.001
        sign_pass = (injected == 0.0 or estimate.offset_pixels * injected < 0.0)
        convergence_pass = fd_convergence <= 0.02
        analytic_pass = analytic_error <= 0.02
        passed = bool(production_gate_pass and error_pass and residual_pass and
                      sign_pass and convergence_pass and analytic_pass)

        saved[f"case_{index}_base_dd"] = base["dd"]
        saved[f"case_{index}_base_valid"] = base["valid"]
        saved[f"case_{index}_base_coherence"] = base["coherence"]
        saved[f"case_{index}_base_raw_weights"] = np.where(
            np.isfinite(base["coherence"]), base["coherence"] ** 2, 0.0)
        saved[f"case_{index}_fd_dd"] = dd_stack
        saved[f"case_{index}_fd_support"] = support_stack
        saved[f"case_{index}_fd_common_support"] = common_support
        saved[f"case_{index}_fd_eps_k"] = k_eps
        saved[f"case_{index}_fd_half_eps_k"] = k_half
        saved[f"case_{index}_corrected_dd"] = corrected["dd"]
        saved[f"case_{index}_corrected_valid"] = corrected["valid"]
        saved[f"case_{index}_corrected_fd_dd"] = np.stack(
            [item["dd"] for item in corrected_perturbs])
        saved[f"case_{index}_corrected_fd_support"] = np.stack(
            [item["valid"] for item in corrected_perturbs])

        record = {
            "injected_secondary_sampling_offset_px": float(injected),
            "expected_total_correction_px": float(-injected),
            "obtained_total_correction_px": float(estimate.offset_pixels),
            "total_correction_error_px": correction_error,
            "shift_after_applying_estimate_px": total_offset,
            "residual_measurement_correction_px": float(residual.offset_pixels),
            "residual_measurement_error_px": residual_magnitude,
            "initial": {
                "samples": int(estimate.samples),
                "valid_common_support": int(np.count_nonzero(common_support)),
                "zero_iq_or_ifg_exclusions": int(np.count_nonzero(common_support) -
                    np.count_nonzero((np.abs(base["top_ifg"]) > 0) &
                                     (np.abs(base["bottom_ifg"]) > 0) & common_support)),
                "coherence_eligible": int(np.count_nonzero(coherence_valid)),
                "resultant": float(estimate.resultant),
                "ambiguity_limit_px": float(estimate.ambiguity_limit_pixels),
                "prior_half_width_px": prior,
                "std_px": float(estimate.std_pixels),
                "standard_error_px": float(estimate.standard_error_pixels),
                "preflight": preflight,
                "analytic_sensitivity_median_rad_per_px": k_analytic_median,
                "fd_eps_sensitivity_median_rad_per_px": k_eps_median,
                "fd_half_eps_sensitivity_median_rad_per_px": k_half_median,
                "fd_eps_vs_half_eps_max_error_rad_per_px": fd_convergence,
                "fd_vs_analytic_max_error_rad_per_px": analytic_error,
                "near_zero_column_eligible_count": int(np.count_nonzero(
                    fit_eligible[:, 36:43])),
                "exact_zero_column_eligible_count": int(np.count_nonzero(
                    fit_eligible[:, 46:51])),
                "production_gates_pass": production_gate_pass,
                "ambiguity_pass": ambiguity_pass,
            },
            "corrected": {
                "samples": int(residual.samples),
                "valid_common_support": int(np.count_nonzero(residual_support)),
                "coherence_eligible": int(np.count_nonzero(corrected_coherence_valid)),
                "resultant": float(residual.resultant),
                "ambiguity_limit_px": float(residual.ambiguity_limit_pixels),
                "preflight": residual_preflight,
            },
            "checks": {
                "sign_pass": sign_pass,
                "correction_error_le_0_001_px": error_pass,
                "production_samples_resultant_ambiguity_pass": production_gate_pass,
                "residual_le_0_001_px_after_native_resampling": residual_pass,
                "fd_eps_convergence_pass": convergence_pass,
                "analytic_sensitivity_pass": analytic_pass,
                "overall_pass": passed,
            },
        }
        records.append(record)

    npz_path = out_dir / "known_shift_native_resampling_arrays.npz"
    np.savez_compressed(npz_path, **saved)
    modules_record = {}
    for name, module in modules.items():
        path = Path(module.__file__).resolve()
        modules_record[name] = {"path": str(path), "sha256": sha256(path)}
    native_path = Path(modules["isce2_s1._native"].__file__).resolve().parent / "lib" / "isce2_s1_native.dll"
    if not native_path.is_file():
        raise RuntimeError(f"Native DLL missing at expected path {native_path}")
    native_record = {"info": backend, "path": str(native_path), "sha256": sha256(native_path)}
    git_head = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    git_status_after = subprocess.check_output(
        ["git", "status", "--short"], cwd=repo, text=True).splitlines()
    tracked_diff = subprocess.check_output(
        ["git", "diff", "--binary"], cwd=repo)
    python_info = {
        "version": sys.version,
        "executable": sys.executable,
        "numpy": np.__version__,
        "pythonpath": os.environ.get("PYTHONPATH"),
    }
    provenance = {
        "checkout": {"path": str(repo), "head": git_head,
                     "status_before_known_shift_run": git_status_before,
                     "status_after_known_shift_run": git_status_after,
                     "tracked_diff_sha256": hashlib.sha256(tracked_diff).hexdigest()},
        "loaded_modules": modules_record,
        "native_library": native_record,
        "runtime": python_info,
    }
    summary = {
        "schema": "p0820-native-known-shift-results/1",
        "preregistration": {"path": str(prereg_path),
                             "sha256": hashlib.sha256(prereg_bytes).hexdigest(),
                             "values": prereg},
        "provenance": provenance,
        "truth": "Injected coordinate offset is fixed before execution; independent analytic SLC generator uses the closed-form TOPS carrier and deterministic range-only reflectivity.",
        "pipeline": "complex analytic source -> actual native resample_tops -> overlap ref*conj(sec) IFGs -> DD -> central FD k at eps and eps/2 -> production estimate_esd/esd_preflight -> add correction to coordinate and re-run native resample_tops -> residual ESD measurement",
        "npz": {"path": str(npz_path), "sha256": sha256(npz_path),
                "size_bytes": npz_path.stat().st_size,
                "keys": sorted(saved.keys())},
        "cases": records,
        "overall_pass": all(case["checks"]["overall_pass"] for case in records),
        "scientific_acceptance": False,
        "limitations": [
            "Synthetic algorithmic control only; not independent real-scene geometry or coregistration validation.",
            "The reference and secondary use the same analytic acquisition with a controlled mapping-coordinate perturbation.",
            "The native resampler and production ESD estimator are exercised; no production source code was changed by this control.",
        ],
    }
    result_path = out_dir / "known_shift_native_resampling_results.json"
    result_path.write_text(json.dumps(summary, indent=2, default=jsonable) + "\n", encoding="utf-8")
    print(json.dumps({
        "results": str(result_path),
        "npz": str(npz_path),
        "overall_pass": summary["overall_pass"],
        "cases": [{
            "offset": c["injected_secondary_sampling_offset_px"],
            "correction": c["obtained_total_correction_px"],
            "error": c["total_correction_error_px"],
            "R": c["initial"]["resultant"],
            "samples": c["initial"]["samples"],
            "ambiguity": c["initial"]["ambiguity_limit_px"],
            "residual": c["residual_measurement_correction_px"],
            "pass": c["checks"]["overall_pass"],
        } for c in records],
    }, indent=2))
    if not summary["overall_pass"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

"""Deterministic analytic fixtures, explicitly labelled as synthetic data."""
from __future__ import annotations

from dataclasses import replace
import numpy as np

from psinsar.model import Stack, wrap_phase, topo_sensitivity, CANONICAL_PHASE


def make_stack(*, side=14, epochs=42, seed=19):
    if side < 4 or epochs < 16:
        raise ValueError("Synthetic demonstration requires side>=4 and epochs>=16")
    rng = np.random.default_rng(seed)
    xx, yy = np.meshgrid(np.arange(side), np.arange(side))
    xy = np.column_stack([xx.ravel(), yy.ravel()]).astype(float) * 30
    n = len(xy)
    dates = np.datetime64("2023-01-01") + np.arange(epochs) * np.timedelta64(12, "D")
    master = epochs // 3
    years = (dates - dates[master]).astype(float) / 365.25
    wavelength = .05546576
    baseline = rng.normal(0, 90, epochs)
    baseline -= baseline[master]
    g = np.broadcast_to(topo_sensitivity(baseline, 825000., np.deg2rad(38), wavelength), (n, epochs))
    velocity = -5 - .035 * xy[:, 0] + .009 * xy[:, 1]
    annual = (1.2 + xy[:, 0] / 300)[:, None] * (np.sin(2*np.pi*years)[None, :])
    displacement = velocity[:, None] * years + annual
    height = rng.normal(0, 4, n)
    phase_true = displacement * (4 * np.pi) / (wavelength * 1000) + g * height[:, None]
    noise = rng.normal(0, .014, (n, epochs))
    noise[:, master] = 0
    phase = wrap_phase(phase_true + noise)
    amplitude = 100 * np.exp(rng.normal(0, .08, (n, epochs)))
    bad = np.zeros(n, dtype=bool)
    bad_indices = rng.choice(n, size=max(2, n // 12), replace=False)
    bad[bad_indices] = True
    phase[bad] = rng.uniform(-np.pi, np.pi, (int(bad.sum()), epochs))
    # A subset of unstable phases still passes amplitude preselection.
    amplitude[bad_indices[::2]] = 100 * np.exp(rng.normal(0, .7, (len(bad_indices[::2]), epochs)))
    phase[:, master] = 0
    lonlat = np.column_stack([28.0 + xy[:, 0] / 76000, 48.0 + xy[:, 1] / 111195])
    stack = Stack(phase_rad=phase, amplitude=amplitude, xy_m=xy, dates=dates,
        topo_phase_per_m=g, wavelength_m=wavelength, reference_epoch=master,
        phase_convention=CANONICAL_PHASE, lonlat_deg=lonlat, point_ids=np.arange(n) + 1000,
        metadata={"data_kind": "synthetic", "generator": "psinsar.synthetic/1", "seed": seed,
                  "coordinate_crs": "synthetic local metric frame", "phase_sign_verified": True})
    truth = {"displacement_mm": displacement, "velocity_mm_year": velocity,
             "dem_error_m": height, "good_points": ~bad, "point_ids": stack.point_ids}
    return stack, truth


def demo_config():
    from psinsar.pipeline import PipelineConfig
    return replace(PipelineConfig(), estimation=replace(PipelineConfig().estimation, annual_motion=True))


def assess_truth(result, truth):
    """Compare after applying exactly the result's spatial and temporal datum."""
    lookup = {int(pid): index for index, pid in enumerate(truth["point_ids"])}
    original = np.array([lookup[int(pid)] for pid in result.point_ids])
    reference = np.array([lookup[int(pid)] for pid in result.arrays["reference_point_ids"]])
    good = truth["good_points"][original] & truth["good_points"][reference] & result.arrays["fit_ok"]
    if not np.any(good):
        return {"status": "FAILED", "reason": "no usable selected points with known stable phase"}
    vtrue = truth["velocity_mm_year"][original] - truth["velocity_mm_year"][reference]
    dtrue = truth["displacement_mm"][original] - truth["displacement_mm"][reference]
    htrue = truth["dem_error_m"][original] - truth["dem_error_m"][reference]
    vdiff = result.velocity_mm_year[good] - vtrue[good]
    ddiff = result.displacement_mm[good] - dtrue[good]
    hdiff = result.arrays["dem_error_m"][good] - htrue[good]
    metrics = {"validation_kind": "synthetic_known_truth", "selected": len(original),
               "selected_good": int(good.sum()), "selected_unstable": int(np.sum(~truth["good_points"][original])),
               "velocity_rmse_mm_year": float(np.sqrt(np.mean(vdiff ** 2))),
               "velocity_abs_error_p95_mm_year": float(np.quantile(np.abs(vdiff), .95)),
               "timeseries_rmse_mm": float(np.sqrt(np.nanmean(ddiff ** 2))),
               "height_rmse_m": float(np.sqrt(np.mean(hdiff ** 2)))}
    metrics["status"] = "PASSED_SYNTHETIC_ONLY" if (
        metrics["velocity_rmse_mm_year"] < .35 and metrics["timeseries_rmse_mm"] < .4
        and metrics["height_rmse_m"] < .5 and metrics["selected_unstable"] == 0) else "FAILED"
    return metrics

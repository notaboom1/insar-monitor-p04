"""Conservative internal reference screening, not proof of absolute ground stability.

Unvalidated policy defaults are examples to calibrate against an external benchmark.
Common motion shared by every candidate is mathematically unobservable here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import ArrayLike
from scipy.spatial import cKDTree


def capped_weights(weights: ArrayLike, max_share: float = 0.2) -> np.ndarray:
    w = np.asarray(weights, dtype=float)
    if w.ndim != 1 or not len(w) or not np.isfinite(w).all() or np.any(w < 0) or not w.sum() > 0:
        raise ValueError("Weights must be finite, non-negative and non-empty with positive sum")
    if not 0 < max_share <= 1 or np.count_nonzero(w)*max_share < 1-1e-12:
        raise ValueError("Too few positive weights for the requested cap")
    w = w / w.sum()
    result = np.zeros_like(w)
    remaining = w > 0
    budget = 1.0
    while remaining.any():
        indices = np.flatnonzero(remaining)
        proposal = budget*w[indices]/w[indices].sum()
        too_large = proposal > max_share + 1e-14
        if not too_large.any():
            result[indices] = proposal
            break
        fixed = indices[too_large]
        result[fixed] = max_share
        remaining[fixed] = False
        budget -= len(fixed)*max_share
    return result/result.sum()


def weighted_median(values: ArrayLike, weights: ArrayLike) -> float:
    values, weights = np.asarray(values, float), np.asarray(weights, float)
    if values.ndim != 1 or values.shape != weights.shape or not len(values):
        raise ValueError("Expected equally-sized non-empty vectors")
    if not np.isfinite(values).all() or not np.isfinite(weights).all() or np.any(weights < 0) or weights.sum() <= 0:
        raise ValueError("Invalid median inputs")
    keep = weights > 0
    values, weights = values[keep], weights[keep]
    order = np.argsort(values, kind="stable")
    values, weights = values[order], weights[order]/weights.sum()
    cumulative = np.cumsum(weights)
    index = min(int(np.searchsorted(cumulative, .5)), len(values)-1)
    if np.isclose(cumulative[index], .5, rtol=0, atol=1e-14) and index+1 < len(values):
        return float((values[index]+values[index+1])/2)
    return float(values[index])


def reference_series(displacement_m: ArrayLike, weights: ArrayLike, *,
                     min_points: int = 10, max_share: float = .2) -> dict[str, Any]:
    d = np.asarray(displacement_m, float)
    w = np.asarray(weights, float)
    if d.ndim != 2 or w.shape != (d.shape[0],) or min_points < 2:
        raise ValueError("Expected displacement[point,epoch], weights[point], min_points>=2")
    if np.isinf(d).any() or not np.isfinite(w).all() or np.any(w < 0):
        raise ValueError("Use NaN only for missing observations; invalid weights/infinities")
    values, scatter, counts = [], [], []
    for t in range(d.shape[1]):
        keep = np.isfinite(d[:, t]) & (w > 0)
        counts.append(int(keep.sum()))
        if keep.sum() < min_points or keep.sum()*max_share < 1-1e-12:
            values.append(None); scatter.append(None)
            continue
        capped = capped_weights(w[keep], max_share)
        r = weighted_median(d[keep, t], capped)
        values.append(r)
        # This is a within-network scatter diagnostic, NOT standard error of R(t).
        scatter.append(1.4826*weighted_median(np.abs(d[keep, t]-r), capped))
    return {"reference_m": values, "within_network_mad_m": scatter, "valid_point_count": counts,
            "estimator": "capped_weighted_median", "datum_status": "INTERNAL_CONSENSUS_ONLY",
            "warning": "Shared motion/atmospheric error is not detectable from this reference network alone."}


@dataclass(frozen=True)
class ReferencePolicy:
    min_points: int = 10
    max_points: int = 50
    min_epochs: int = 12
    min_coherence: float = .7
    max_amplitude_dispersion: float = .4
    radius_m: float = 500.0
    max_relative_velocity_m_per_year: float = .002
    max_relative_mad_m: float = .003
    max_relative_jump_m: float = .01
    max_share: float = .2
    score_weights: dict[str, float] = field(default_factory=lambda: {
        "coherence": .25, "amplitude": .15, "residual": .25, "differential_velocity": .2, "spatial_support": .15,
    })

    def validate(self) -> None:
        if not 2 <= self.min_points <= self.max_points <= 200:
            raise ValueError("Invalid point-count policy")
        if self.min_epochs < 6 or not (0 <= self.min_coherence <= 1) or self.max_amplitude_dispersion <= 0:
            raise ValueError("Invalid screening policy")
        thresholds = [self.radius_m, self.max_relative_velocity_m_per_year, self.max_relative_mad_m, self.max_relative_jump_m]
        if not np.isfinite(thresholds).all() or min(thresholds) <= 0:
            raise ValueError("Thresholds must be finite and positive")
        expected = {"coherence", "amplitude", "residual", "differential_velocity", "spatial_support"}
        if set(self.score_weights) != expected or not np.isfinite(list(self.score_weights.values())).all():
            raise ValueError("Invalid score weights")
        if min(self.score_weights.values()) < 0 or sum(self.score_weights.values()) <= 0:
            raise ValueError("Score weights must be non-negative with a positive sum")
        if not 0 < self.max_share <= .49 or self.min_points*self.max_share < 1:
            raise ValueError("Weight cap must be feasible and prevent a single point from controlling median")


def _relative_metrics(d: np.ndarray, t: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Metrics use differences to a per-epoch common mode, hence are gauge invariant."""
    z = d - np.median(d, axis=0, keepdims=True)
    x = t-t.mean()
    velocity = z @ x / np.dot(x, x)
    residual = z - z.mean(axis=1, keepdims=True) - velocity[:, None]*x
    mad = 1.4826*np.median(np.abs(residual-np.median(residual, axis=1, keepdims=True)), axis=1)
    jump = np.max(np.abs(np.diff(residual, axis=1)), axis=1)
    return velocity, mad, jump


def select_reference_network(displacement_m: ArrayLike, time_years: ArrayLike, xy_m: ArrayLike,
                             coherence: ArrayLike, amplitude_dispersion: ArrayLike, *,
                             eligible_mask: ArrayLike | None = None,
                             policy: ReferencePolicy | None = None) -> dict[str, Any]:
    """Screen compact candidate areas using a temporal hold-out.

    M0 deliberately requires full temporal coverage of selected points to avoid an
    epoch-changing reference membership. Missing observations are not interpolated.
    eligible_mask should exclude deformation/layover/water/invalid land-cover areas.
    No absolute velocity-near-zero term and no claim of absolute stability is used.
    """
    policy = policy or ReferencePolicy()
    policy.validate()
    d, t, xy, coh, da = map(lambda v: np.asarray(v, float),
                          [displacement_m, time_years, xy_m, coherence, amplitude_dispersion])
    if d.ndim != 2:
        raise ValueError("displacement must be a point x epoch matrix")
    n, epochs = d.shape
    if t.shape != (epochs,) or xy.shape != (n, 2) or coh.shape != (n,) or da.shape != (n,):
        raise ValueError("Array dimensions do not agree")
    if epochs < policy.min_epochs or not np.isfinite(t).all() or np.any(np.diff(t) <= 0):
        raise ValueError("Insufficient epochs or non-increasing time coordinates")
    if np.isinf(d).any() or not np.isfinite(xy).all():
        raise ValueError("Invalid displacement/coordinates")
    eligible = np.ones(n, bool) if eligible_mask is None else np.asarray(eligible_mask, bool).copy()
    if eligible.shape != (n,):
        raise ValueError("eligible_mask shape mismatch")
    eligible &= (np.isfinite(d).all(axis=1) & np.isfinite(coh) & np.isfinite(da)
                 & (coh >= policy.min_coherence) & (coh <= 1)
                 & (da >= 0) & (da <= policy.max_amplitude_dispersion))
    indices = np.flatnonzero(eligible)
    if len(indices) < policy.min_points:
        return {"status": "REFERENCE_UNRESOLVED", "reason": "Insufficient eligible full-coverage candidates"}
    tree = cKDTree(xy[indices])
    split = min(epochs-3, max(3, int(epochs*.7)))
    candidates = []
    seen_sets: set[tuple[int, ...]] = set()
    for centre in range(len(indices)):
        local = tree.query_ball_point(xy[indices[centre]], policy.radius_m)
        if len(local) < policy.min_points:
            continue
        ids = indices[np.asarray(local, int)]
        # Cap work and weights by highest-coherence candidates. Spatial diversity is a later validation gate.
        ids = ids[np.lexsort((ids, -coh[ids]))[:policy.max_points]]
        ids = np.sort(ids)
        key = tuple(int(x) for x in ids)
        if key in seen_sets:
            continue
        seen_sets.add(key)
        train_v, train_mad, train_jump = _relative_metrics(d[ids, :split], t[:split])
        accepted = ((np.abs(train_v) <= policy.max_relative_velocity_m_per_year)
                    & (train_mad <= policy.max_relative_mad_m) & (train_jump <= policy.max_relative_jump_m))
        ids = ids[accepted]
        if len(ids) < policy.min_points:
            continue
        # Do not tune the chosen membership on hold-out epochs: reject whole region if it fails.
        v, mad, jump = _relative_metrics(d[ids, split:], t[split:])
        if (np.max(np.abs(v)) > policy.max_relative_velocity_m_per_year
                or np.max(mad) > policy.max_relative_mad_m or np.max(jump) > policy.max_relative_jump_m):
            continue
        all_v, all_mad, all_jump = _relative_metrics(d[ids], t)
        if (np.max(np.abs(all_v)) > policy.max_relative_velocity_m_per_year
                or np.max(all_mad) > policy.max_relative_mad_m
                or np.max(all_jump) > policy.max_relative_jump_m):
            continue
        metrics = {
            "coherence": float(np.median(coh[ids])),
            "amplitude": float(np.clip(1-np.median(da[ids])/policy.max_amplitude_dispersion, 0, 1)),
            "residual": float(np.clip(1-np.median(all_mad)/policy.max_relative_mad_m, 0, 1)),
            "differential_velocity": float(np.clip(1-np.median(np.abs(all_v))/policy.max_relative_velocity_m_per_year, 0, 1)),
            "spatial_support": min(1.0, len(ids)/policy.max_points),
        }
        score = 100*sum(policy.score_weights[k]*metrics[k] for k in metrics)/sum(policy.score_weights.values())
        candidates.append({"point_indices": ids.tolist(), "internal_score": score, "metrics": metrics,
                           "max_relative_velocity_m_per_year": float(np.max(np.abs(all_v))),
                           "max_relative_jump_m": float(np.max(all_jump))})
    if not candidates:
        return {"status": "REFERENCE_UNRESOLVED", "reason": "No candidate region passed internal train/hold-out checks"}
    candidates.sort(key=lambda c: (-c["internal_score"], c["point_indices"]))
    best = candidates[0]
    ids = best["point_indices"]
    aggregate = reference_series(d[ids], coh[ids]**2, min_points=policy.min_points, max_share=policy.max_share)
    return {"status": "INTERNAL_REFERENCE_PROPOSED", **best, **aggregate,
            "alternatives": candidates[1:6], "holdout_epoch_start": split,
            "score_is_probability": False, "external_stability_verified": False,
            "warnings": ["A mutually coherent region may be moving as a whole.",
                         "M0 does not estimate atmosphere/reference covariance or verify physical benchmark stability.",
                         "Dense points may share one physical reflector; effective sample size is not point count."]}

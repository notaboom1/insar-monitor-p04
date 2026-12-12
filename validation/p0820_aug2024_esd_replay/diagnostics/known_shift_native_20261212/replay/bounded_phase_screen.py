"""Bounded zero-residual phase alignment for external candidate screening.

This helper does not implement SNAP Average and does not change production ESD.
The score is Re(sum(w*exp(i*(phase+k*s))))/sum(w). Its magnitude alone
cannot identify a shift when k is constant: a common rotation preserves it.
No candidate from this helper is a scientific validation by itself.
"""
from __future__ import annotations

import math
import numpy as np


def _rejected(code, reason, **details):
    return {"status": "rejected", "error_code": code, "reason": reason, **details}


def fit_bounded_phase_offset(phase, weights, sensitivity, half_width, *,
                             minimum_samples=1000, minimum_resultant=0.5,
                             boundary_margin_px=1e-8):
    """Find a bounded MAX_REAL candidate and reject missing/ambiguous support.

    Inputs are the externally selected phase, weight and sensitivity vectors.
    Zero weights have no influence; positive-weight values must be finite.
    The result is a numerical candidate, with masks and model provenance still
    requiring separate validation. The fixed boundary margin is numerical,
    not a calibrated confidence interval.
    """
    try:
        p = np.asarray(phase, dtype=np.float64)
        w = np.asarray(weights, dtype=np.float64)
        k = np.asarray(sensitivity, dtype=np.float64)
        h = float(half_width)
        gate = float(minimum_resultant)
        margin = float(boundary_margin_px)
    except (TypeError, ValueError, OverflowError) as exc:
        return _rejected("SCREEN_INPUT", str(exc))
    if p.ndim != 1 or w.shape != p.shape or k.shape != p.shape:
        return _rejected("SCREEN_INPUT", "phase, weights and sensitivity must be same-shaped vectors")
    if not math.isfinite(h) or h <= 0 or not math.isfinite(gate) or not 0 <= gate <= 1:
        return _rejected("SCREEN_INPUT", "Invalid half-width or resultant gate")
    if not math.isfinite(margin) or not 0 <= margin < h:
        return _rejected("SCREEN_INPUT", "Invalid numerical boundary margin")
    if (isinstance(minimum_samples, bool) or not isinstance(minimum_samples, (int, np.integer))
            or minimum_samples < 1):
        return _rejected("SCREEN_INPUT", "minimum_samples must be a positive integer")
    if np.any(~np.isfinite(w)) or np.any(w < 0):
        return _rejected("SCREEN_INPUT", "Weights must be finite and nonnegative")
    active = w > 0
    if not np.any(active):
        return _rejected("SCREEN_NO_SUPPORT", "No positive-weight samples", samples=0)
    if np.any(~np.isfinite(p[active])) or np.any(~np.isfinite(k[active])):
        return _rejected("SCREEN_INPUT", "Positive-weight phases and sensitivities must be finite")
    if np.any(np.abs(k[active]) <= 1e-8):
        return _rejected("SCREEN_SENSITIVITY", "Uninformative active sensitivity")
    p, w, k = p[active], w[active], k[active]
    if p.size < minimum_samples:
        return _rejected("SCREEN_SAMPLES", "Too few selected samples", samples=int(p.size))
    limit = math.pi / float(np.max(np.abs(k)))
    ambiguity_pass = h < limit * (1.0 - 1e-12)
    # Scale weights before sums to avoid overflow without changing the score.
    w = w / float(np.max(w))
    total = float(w.sum())
    if not math.isfinite(total) or total <= 0:
        return _rejected("SCREEN_NO_SUPPORT", "No finite total weight")

    def score(shift):
        return float(np.dot(w, np.cos(p + k * shift)) / total)

    grid = np.linspace(-h, h, 65)
    scores = np.array([score(float(s)) for s in grid])
    best = int(np.argmax(scores))
    left, right = float(grid[max(0, best - 1)]), float(grid[min(64, best + 1)])
    ratio = (math.sqrt(5.0) - 1.0) / 2.0
    x1, x2 = right - ratio * (right - left), left + ratio * (right - left)
    f1, f2 = score(x1), score(x2)
    for _ in range(48):
        if f1 > f2:
            right, x2, f2 = x2, x1, f1
            x1 = right - ratio * (right - left)
            f1 = score(x1)
        else:
            left, x1, f1 = x1, x2, f2
            x2 = left + ratio * (right - left)
            f2 = score(x2)
    # Include endpoints explicitly so a constrained optimum cannot hide just
    # inside the interval due to the golden-section stopping criterion.
    candidates = [-h, h, float(grid[best]), 0.5 * (left + right)]
    shift = max(candidates, key=score)
    residual = p + k * shift
    z = np.dot(w, np.exp(1j * residual)) / total
    details = {
        "correction_px": float(shift), "score_max_real": float(z.real),
        "resultant_at_correction": float(abs(z)),
        "mean_residual_phase_rad": float(np.angle(z)),
        "samples": int(p.size), "ambiguity_limit_px": limit,
        "physical_k_ambiguity_pass": ambiguity_pass,
        "numerical_candidate_only": not ambiguity_pass,
        "prior_half_width_px": h, "boundary_margin_px": h - abs(shift),
        "numerical_boundary_guard_px": margin,
        "objective": "MAX_REAL of weighted exp(i*(phase+k*correction))",
        "uncertainty_calibrated": False,
    }
    # Preserve the bounded numerical candidate for diagnosis, while keeping
    # physical-k ambiguity as a separate admission gate. A returned candidate
    # on an ambiguous model is never an accepted shift.
    if not ambiguity_pass:
        return _rejected("SCREEN_AMBIGUITY", "Prior is not unambiguous for selected k",
                         **details)
    if details["boundary_margin_px"] <= margin:
        return _rejected("SCREEN_BOUND", "Best candidate reaches the prior boundary", **details)
    if abs(z) < gate:
        return _rejected("SCREEN_INCOHERENT", "Candidate fails the fixed resultant gate", **details)
    return {"status": "accepted", **details}

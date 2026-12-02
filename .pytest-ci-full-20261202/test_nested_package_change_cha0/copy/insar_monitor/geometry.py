"""Unit-tested ENU/LOS mathematics, not a claim of processed satellite observations.

Convention: LOS displacement positive towards satellite; E east; N north; U up.
Heading is the along-track azimuth measured CLOCKWISE from geographic north.
Per-pixel ground-to-satellite unit vectors from precise geometry are preferred.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray


@dataclass(frozen=True)
class InversionResult:
    east_m: float
    up_m: float
    covariance_eu_m2: NDArray[np.float64]
    conditional_covariance_eu_m2: NDArray[np.float64]
    north_sensitivity: NDArray[np.float64]
    condition_number: float
    residuals_m: NDArray[np.float64]
    degrees_of_freedom: int
    uncertainty_scope: str


def los_unit_vector(incidence_deg: float, heading_deg: float,
                    look_side: Literal["right", "left"] = "right") -> NDArray[np.float64]:
    if not np.isfinite(incidence_deg) or not 0 < incidence_deg < 90:
        raise ValueError("Incidence angle must lie strictly between 0 and 90 degrees")
    if not np.isfinite(heading_deg) or look_side not in {"left", "right"}:
        raise ValueError("Invalid heading or look side")
    theta, heading = np.deg2rad([incidence_deg, heading_deg])
    sign = 1 if look_side == "right" else -1
    return np.array([-sign * np.sin(theta) * np.cos(heading),
                     sign * np.sin(theta) * np.sin(heading), np.cos(theta)], dtype=float)


def invert_los(los_m: ArrayLike, los_enu: ArrayLike, covariance_m2: ArrayLike, *,
               north_m: float = 0.0, north_sigma_m: float | None = None,
               max_condition: float = 100.0) -> InversionResult:
    """Solve matched observations for E and U, conditioned on an explicit N model.

    Caller must match spatial support, measurement interval, datum and units FIRST.
    covariance_m2 includes LOS noise/reference/alignment errors; no automatic error floor.
    north_sigma_m, when supplied, represents INDEPENDENT uncertainty of north_m.
    No residual-based precision is inferred from exactly two observations.
    """
    y = np.asarray(los_m, dtype=float)
    vectors = np.asarray(los_enu, dtype=float)
    cov = np.asarray(covariance_m2, dtype=float)
    if y.ndim != 1 or len(y) < 2 or vectors.shape != (len(y), 3) or cov.shape != (len(y), len(y)):
        raise ValueError("Expected y[M], LOS vectors[M,3], covariance[M,M], M>=2")
    if not all(np.isfinite(x).all() for x in (y, vectors, cov)):
        raise ValueError("All inversion inputs must be finite")
    if not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-6, rtol=0):
        raise ValueError("LOS vectors must be unit length, ground-to-satellite ENU")
    if not np.allclose(cov, cov.T, atol=1e-14, rtol=1e-10):
        raise ValueError("LOS covariance must be symmetric")
    if not np.isfinite(north_m) or (north_sigma_m is not None and (not np.isfinite(north_sigma_m) or north_sigma_m < 0)):
        raise ValueError("Invalid north component prior")
    if not np.isfinite(max_condition) or max_condition <= 1:
        raise ValueError("max_condition must exceed 1")
    try:
        chol = np.linalg.cholesky(cov)
    except np.linalg.LinAlgError as exc:
        raise ValueError("LOS covariance must be positive definite") from exc
    a = vectors[:, [0, 2]]
    n = vectors[:, 1]
    whitened = np.linalg.solve(chol, a)
    yw = np.linalg.solve(chol, y - n*north_m)
    u, singular, vt = np.linalg.svd(whitened, full_matrices=False)
    if singular[-1] <= np.finfo(float).eps * max(whitened.shape) * singular[0]:
        raise ValueError("Rank-deficient viewing geometry; E/U cannot be separated")
    condition = float(singular[0] / singular[-1])
    if condition > max_condition:
        raise ValueError(f"Ill-conditioned geometry: {condition:.2f} > {max_condition:g}")
    pinv = (vt.T / singular) @ u.T
    estimate = pinv @ yw
    conditional_covariance = (vt.T / singular**2) @ vt
    north_sensitivity = pinv @ np.linalg.solve(chol, n)
    total_covariance = conditional_covariance.copy()
    if north_sigma_m is not None:
        total_covariance += np.outer(north_sensitivity, north_sensitivity) * north_sigma_m**2
    return InversionResult(
        east_m=float(estimate[0]), up_m=float(estimate[1]), covariance_eu_m2=total_covariance,
        conditional_covariance_eu_m2=conditional_covariance, north_sensitivity=north_sensitivity,
        condition_number=condition, residuals_m=y-(a@estimate+n*north_m),
        degrees_of_freedom=len(y)-2,
        uncertainty_scope="LOS plus supplied independent north uncertainty" if north_sigma_m is not None
        else "Conditional on supplied north component; unmodelled north/systematic errors excluded",
    )


def referenced_covariance(point_cov: ArrayLike, reference_cov: ArrayLike,
                          point_reference_cross_cov: ArrayLike) -> NDArray[np.float64]:
    """Cov(d-R) = Cov(d)+Cov(R)-Cov(d,R)-Cov(R,d), across epochs."""
    p, r, cross = [np.asarray(v, dtype=float) for v in (point_cov, reference_cov, point_reference_cross_cov)]
    if p.ndim != 2 or p.shape[0] != p.shape[1] or r.shape != p.shape or cross.shape != p.shape:
        raise ValueError("Covariances must be equal-size square matrices")
    if not all(np.isfinite(v).all() for v in (p, r, cross)):
        raise ValueError("Covariances must be finite")
    joint = np.block([[p, cross], [cross.T, r]])
    if not np.allclose(joint, joint.T, atol=1e-14, rtol=1e-10) or np.linalg.eigvalsh(joint).min() < -1e-12:
        raise ValueError("Joint point/reference covariance is not positive semidefinite")
    return p + r - cross - cross.T

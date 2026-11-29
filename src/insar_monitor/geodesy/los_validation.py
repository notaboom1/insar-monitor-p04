"""Evidence-gated GNSS ENU to date-specific SAR LOS projection.

This module validates inputs for a scoped independent evaluator.  It does not
interpret SAR phase, select a reference, or issue a scientific PASS.

LOS vectors must be actual per-acquisition ground-to-satellite ENU unit
vectors, with displacement positive towards the satellite.  The full
first-order joint covariance uses this variable order:

    [ENU deltas (3*N), ARP-to-reflector tie (3), LOS vectors (3*N)]

The covariance therefore contains mixed units.  Cross-epoch and cross-source
covariances must be supplied; independence is never silently assumed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray


Disposition = Literal["READY_FOR_SCOPED_EVALUATOR", "BLOCKED", "INCONCLUSIVE"]


@dataclass(frozen=True)
class GeodeticFrame:
    horizontal_frame: str
    vertical_datum: str
    coordinate_epoch: str
    length_unit: str = "m"
    time_scale: str = "UTC"


@dataclass(frozen=True)
class SurveyedReflectorTie:
    station_id: str
    reflector_minus_arp_enu_m: tuple[float, float, float]
    covariance_enu_m2: tuple[tuple[float, float, float], ...]
    horizontal_frame: str
    vertical_datum: str
    coordinate_epoch: str
    survey_epoch_utc: str
    stable_mounting_verified: bool
    source_id: str
    length_unit: str = "m"


@dataclass(frozen=True)
class GNSSLOSScopeResult:
    disposition: Disposition
    science_readiness: Literal["NOT_VALIDATED"]
    projected_los_m: tuple[float, ...] | None
    projected_covariance_m2: tuple[tuple[float, ...], ...] | None
    blockers: tuple[str, ...]
    notes: tuple[str, ...]


def _parse_utc(value: str) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if result.tzinfo is None or result.utcoffset() != timedelta(0):
        return None
    return result


def _readonly_tuple(array: NDArray[np.float64]) -> tuple:
    return tuple(tuple(float(v) for v in row) for row in array) if array.ndim == 2 else tuple(float(v) for v in array)


def validate_gnss_enu_los_scope(
    *,
    observation_ids: list[str] | tuple[str, ...],
    acquisition_times_utc: list[str] | tuple[str, ...],
    reference_observation_id: str,
    enu_deltas_from_reference_m: ArrayLike,
    los_unit_vectors_enu: ArrayLike,
    joint_covariance: ArrayLike,
    geodetic_frame: GeodeticFrame | None,
    reflector_tie: SurveyedReflectorTie | None,
    control_ids: list[str] | tuple[str, ...],
    independent_control_ids: list[str] | tuple[str, ...],
    fitted_control_ids: list[str] | tuple[str, ...],
    epoch_matching_evidence_id: str,
    geometry_uncertainty_source_id: str,
    phase_branch_status: Literal["resolved", "ambiguous"] | None,
    phase_branch_evidence_id: str,
) -> GNSSLOSScopeResult:
    """Validate and project a bounded, referenced GNSS series into actual LOS.

    ``enu_deltas_from_reference_m`` is an ``N x 3`` series of ARP ENU changes
    relative to the declared reference acquisition.  The tie is added at each
    date before projection, then its reference-epoch projection is removed.
    The returned covariance is a first-order propagation of the full joint
    covariance, including cross-date and cross-source terms.

    Missing scientific provenance yields BLOCKED.  A resolved input set with
    an ambiguous phase branch yields INCONCLUSIVE.  A complete set is only
    READY_FOR_SCOPED_EVALUATOR; science readiness always remains NOT_VALIDATED.
    """
    ids = tuple(observation_ids)
    times = tuple(acquisition_times_utc)
    blockers: list[str] = []
    notes = ["Projection is an input to a scoped evaluator; it is not a SAR comparison or scientific result."]

    if not ids or any(not isinstance(v, str) or not v.strip() for v in ids) or len(set(ids)) != len(ids):
        blockers.append("invalid_or_duplicate_observation_ids")
    if len(times) != len(ids):
        blockers.append("acquisition_time_count_mismatch")
    parsed_times = [_parse_utc(value) for value in times]
    if len(parsed_times) == len(ids) and (any(value is None for value in parsed_times)
            or any(a >= b for a, b in zip(parsed_times, parsed_times[1:]))):
        blockers.append("acquisition_times_must_be_ordered_utc")
    if reference_observation_id not in ids:
        blockers.append("reference_observation_not_in_scope")

    if geodetic_frame is None:
        blockers.append("missing_geodetic_frame")
    elif not all((geodetic_frame.horizontal_frame.strip(), geodetic_frame.vertical_datum.strip(),
                  geodetic_frame.coordinate_epoch.strip())):
        blockers.append("incomplete_geodetic_frame")
    elif geodetic_frame.length_unit != "m" or geodetic_frame.time_scale != "UTC":
        blockers.append("unsupported_length_unit_or_time_scale")

    if not epoch_matching_evidence_id:
        blockers.append("missing_epoch_matching_evidence")
    if not geometry_uncertainty_source_id:
        blockers.append("missing_los_geometry_uncertainty_source")
    if not phase_branch_evidence_id or phase_branch_status not in {"resolved", "ambiguous"}:
        blockers.append("missing_phase_branch_disposition_evidence")

    if reflector_tie is None:
        blockers.append("missing_surveyed_arp_to_reflector_tie")
    else:
        if not reflector_tie.source_id or _parse_utc(reflector_tie.survey_epoch_utc) is None:
            blockers.append("missing_or_invalid_reflector_tie_provenance")
        if not reflector_tie.stable_mounting_verified:
            blockers.append("reflector_mounting_stability_unverified")
        if geodetic_frame is not None and (
            reflector_tie.horizontal_frame != geodetic_frame.horizontal_frame
            or reflector_tie.vertical_datum != geodetic_frame.vertical_datum
            or reflector_tie.coordinate_epoch != geodetic_frame.coordinate_epoch
            or reflector_tie.length_unit != geodetic_frame.length_unit
        ):
            blockers.append("reflector_tie_frame_mismatch")

    controls = set(control_ids)
    independent = set(independent_control_ids)
    fitted = set(fitted_control_ids)
    if not controls:
        blockers.append("missing_control_observations")
    if not independent or not independent.issubset(controls):
        blockers.append("missing_or_unregistered_independent_controls")
    if not fitted or not fitted.issubset(controls):
        blockers.append("missing_or_unregistered_fitted_controls")
    if independent & fitted:
        blockers.append("independent_controls_overlap_fitted_controls")
    if reflector_tie is not None and reflector_tie.station_id not in controls:
        blockers.append("reflector_tie_station_not_in_control_inventory")

    enu = np.asarray(enu_deltas_from_reference_m, dtype=float)
    los = np.asarray(los_unit_vectors_enu, dtype=float)
    n = len(ids)
    if enu.shape != (n, 3) or los.shape != (n, 3):
        raise ValueError("ENU deltas and date-specific LOS vectors must both have shape (N, 3)")
    if not np.isfinite(enu).all() or not np.isfinite(los).all():
        raise ValueError("ENU deltas and LOS vectors must be finite")
    if not np.allclose(np.linalg.norm(los, axis=1), 1.0, atol=1e-6, rtol=0):
        raise ValueError("Each actual date-specific LOS vector must be a unit ENU vector")

    cov = np.asarray(joint_covariance, dtype=float)
    expected = 6 * n + 3
    if cov.shape != (expected, expected) or not np.isfinite(cov).all():
        raise ValueError(f"Joint covariance must be finite with shape ({expected}, {expected})")
    if not np.allclose(cov, cov.T, atol=1e-14, rtol=1e-10):
        raise ValueError("Joint covariance must be symmetric")
    if np.linalg.eigvalsh(cov).min() < -1e-10:
        raise ValueError("Joint covariance must be positive semidefinite")

    if reflector_tie is not None:
        tie_vector = np.asarray(reflector_tie.reflector_minus_arp_enu_m, dtype=float)
        tie_cov = np.asarray(reflector_tie.covariance_enu_m2, dtype=float)
        if tie_vector.shape != (3,) or tie_cov.shape != (3, 3) or not np.isfinite(tie_vector).all() or not np.isfinite(tie_cov).all():
            raise ValueError("Reflector tie must contain a finite ENU vector and 3x3 covariance")
        if not np.allclose(tie_cov, tie_cov.T, atol=1e-14, rtol=1e-10) or np.linalg.eigvalsh(tie_cov).min() < -1e-12:
            raise ValueError("Reflector tie covariance must be positive semidefinite")
        tie_start = 3 * n
        if not np.allclose(cov[tie_start:tie_start+3, tie_start:tie_start+3], tie_cov, atol=1e-12, rtol=1e-8):
            raise ValueError("Tie covariance must match the tie block in the joint covariance")
    else:
        tie_vector = np.zeros(3)

    if reference_observation_id in ids:
        reference_index = ids.index(reference_observation_id)
        ref_block = slice(3 * reference_index, 3 * reference_index + 3)
        if not np.allclose(enu[reference_index], 0.0, atol=1e-12, rtol=0):
            raise ValueError("ENU delta at the declared reference epoch must be zero")
        if not np.allclose(cov[ref_block, :], 0.0, atol=1e-12, rtol=0):
            raise ValueError("Reference-epoch ENU delta must have zero covariance in the differenced series")

    if blockers:
        return GNSSLOSScopeResult("BLOCKED", "NOT_VALIDATED", None, None, tuple(sorted(set(blockers))), tuple(notes))

    reference_index = ids.index(reference_observation_id)
    ref_los = los[reference_index]
    tie_start = 3 * n
    los_start = tie_start + 3
    jacobian = np.zeros((n, expected), dtype=float)
    for i in range(n):
        if i == reference_index:
            continue
        jacobian[i, 3*i:3*i+3] = los[i]
        jacobian[i, tie_start:tie_start+3] = los[i] - ref_los
        jacobian[i, los_start+3*i:los_start+3*i+3] = enu[i] + tie_vector
        jacobian[i, los_start+3*reference_index:los_start+3*reference_index+3] -= tie_vector

    projected = np.einsum("ij,ij->i", los, enu + tie_vector) - float(ref_los @ tie_vector)
    projected_cov = jacobian @ cov @ jacobian.T
    projected_cov = (projected_cov + projected_cov.T) / 2.0
    if np.linalg.eigvalsh(projected_cov).min() < -1e-10:
        raise ValueError("Propagated LOS covariance is not positive semidefinite")

    if phase_branch_status == "ambiguous":
        disposition: Disposition = "INCONCLUSIVE"
        notes.append("Ambiguous phase branch prevents a scoped validation decision; no residual-based branch correction is applied.")
    else:
        disposition = "READY_FOR_SCOPED_EVALUATOR"
        notes.append("All required provenance gates are present; independent scoped evaluation is still required.")
    return GNSSLOSScopeResult(disposition, "NOT_VALIDATED", _readonly_tuple(projected),
                              _readonly_tuple(projected_cov), (), tuple(notes))

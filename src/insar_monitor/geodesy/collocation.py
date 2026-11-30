"""Explicit ASC/DESC support and time contracts around the existing LOS solver.

No nearest-point/date pairing, temporal fitting, raw-SAR processing, or physical
validation is performed. Model-evaluated inputs retain their model provenance.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
from typing import Any, Sequence

import numpy as np

from ..geometry import invert_los
from ._validation import (GeodeticContractError, canonical_hash, covariance_matrix,
                          finite_array, nonempty_text, readonly, utc_datetime)

IMPLEMENTED = True  # Bounded matched-observation core, not the full temporal harmonizer.
TODO_ID = "P2.2"
MAX_LOS_OBSERVATIONS = 32
MAX_SAMPLE_TIMES = 4096


@dataclass(frozen=True)
class LOSObservation:
    observation_id: str
    source_id: str
    orbit: str
    value: float
    vector_enu: tuple[float, float, float]
    vector_convention: str
    los_sign: str
    frame_id: str
    coordinate_epoch_utc: str
    reference_id: str
    support_id: str
    units: str
    sample_times: tuple[str, ...]
    temporal_model_id: str
    interval: tuple[str, str] | None = None
    epoch: str | None = None
    reference_epoch: str | None = None
    time_mode: str = "EXACT_EPOCHS"
    model_evidence_id: str | None = None


@dataclass(frozen=True)
class CommonSupport:
    common_support_id: str
    member_support_ids: tuple[str, ...]
    mode: str  # SAME_PHYSICAL_TARGET or KINEMATIC_MODEL.
    association_evidence_id: str
    uncertainty_description: str
    covariance_components: tuple[str, ...]
    kinematic_model_id: str | None = None


@dataclass(frozen=True)
class NorthModel:
    mean: float
    sigma: float
    units: str
    model_id: str
    independent_of_los: bool
    los_cross_covariance: tuple[float, ...]
    independence_evidence_id: str


@dataclass(frozen=True)
class TemporalCoveragePolicy:
    """Caller-declared coverage limits, not built-in scientific thresholds."""
    min_samples: int
    min_span_fraction: float
    max_gap_seconds: float
    policy_id: str


@dataclass(frozen=True)
class CombinedLOSResult:
    east: float
    up: float
    covariance_eu: np.ndarray
    conditional_covariance_eu: np.ndarray
    north_sensitivity: np.ndarray
    residuals: np.ndarray
    condition_number: float
    degrees_of_freedom: int
    metadata_json: str
    version_id: str

    @property
    def scientific_readiness(self) -> str:
        return "NOT_VALIDATED"

    def to_dict(self) -> dict[str, Any]:
        return {**json.loads(self.metadata_json), "version_id": self.version_id,
                "east": self.east, "up": self.up,
                "covariance_eu": self.covariance_eu.tolist(),
                "conditional_covariance_eu": self.conditional_covariance_eu.tolist(),
                "north_sensitivity": self.north_sensitivity.tolist(),
                "residuals": self.residuals.tolist(), "condition_number": self.condition_number,
                "degrees_of_freedom": self.degrees_of_freedom}


def _samples(item: LOSObservation) -> tuple[Any, ...]:
    if isinstance(item.sample_times, (str, bytes)) or not 1 <= len(item.sample_times) <= MAX_SAMPLE_TIMES:
        raise GeodeticContractError("SAMPLING_DATES_REQUIRED", "actual sampling times must contain 1..4096 dates")
    dates = tuple(utc_datetime(v, "sample_times") for v in item.sample_times)
    if any(a >= b for a, b in zip(dates, dates[1:])):
        raise GeodeticContractError("SAMPLING_DATES_INVALID", "actual sampling times must increase strictly")
    return dates


def _interval(item: LOSObservation) -> tuple[Any, Any]:
    if item.interval is None or isinstance(item.interval, (str, bytes)) or len(item.interval) != 2:
        raise GeodeticContractError("COMMON_INTERVAL_REQUIRED", "supply a common start/end fitting interval")
    start, end = (utc_datetime(v, "interval") for v in item.interval)
    if start >= end:
        raise GeodeticContractError("INTERVAL_INVALID", "interval start must precede end")
    return start, end


def _coverage(item: LOSObservation, policy: TemporalCoveragePolicy) -> dict[str, Any]:
    if not isinstance(policy, TemporalCoveragePolicy):
        raise GeodeticContractError("COVERAGE_POLICY_REQUIRED", "explicit temporal coverage policy is required")
    if (isinstance(policy.min_samples, bool) or not isinstance(policy.min_samples, int)
            or not 2 <= policy.min_samples <= MAX_SAMPLE_TIMES):
        raise GeodeticContractError("COVERAGE_POLICY_INVALID", "min_samples must be an integer in 2..4096")
    values = finite_array([policy.min_span_fraction, policy.max_gap_seconds], "coverage_limits", shape=(2,))
    if not 0 < values[0] <= 1 or values[1] <= 0:
        raise GeodeticContractError("COVERAGE_POLICY_INVALID", "span fraction must be (0,1], max gap positive")
    nonempty_text(policy.policy_id, "policy_id")
    dates = _samples(item)
    start, end = _interval(item)
    if len(dates) < policy.min_samples or dates[0] < start or dates[-1] > end:
        raise GeodeticContractError("TEMPORAL_COVERAGE_INADEQUATE", "fit samples must lie in the common interval and meet sample count")
    span = (dates[-1] - dates[0]).total_seconds() / (end - start).total_seconds()
    breaks = (start,) + dates + (end,)
    gap = max((b - a).total_seconds() for a, b in zip(breaks, breaks[1:]))
    if span < policy.min_span_fraction or gap > policy.max_gap_seconds:
        raise GeodeticContractError("TEMPORAL_COVERAGE_INADEQUATE", "actual span/gaps violate the declared coverage policy")
    return {"observation_id": item.observation_id, "sample_count": len(dates),
            "actual_first": dates[0].isoformat(), "actual_last": dates[-1].isoformat(),
            "observed_span_fraction": span, "maximum_gap_seconds": gap}


def _shared(observations: Sequence[LOSObservation], support: CommonSupport,
            units: str) -> tuple[np.ndarray, np.ndarray]:
    if not 2 <= len(observations) <= MAX_LOS_OBSERVATIONS or any(not isinstance(x, LOSObservation) for x in observations):
        raise GeodeticContractError("LOS_OBSERVATIONS_INVALID", "supply 2..32 LOSObservation records")
    for item in observations:
        for key in ("observation_id", "source_id", "frame_id", "reference_id", "support_id", "temporal_model_id"):
            nonempty_text(getattr(item, key), key)
        if item.vector_convention != "GROUND_TO_SATELLITE_ENU" or item.los_sign != "TOWARD_SATELLITE_POSITIVE":
            raise GeodeticContractError("LOS_CONVENTION_MISMATCH", "explicit ground-to-satellite ENU and toward-satellite positive LOS required")
        if item.units != units:
            raise GeodeticContractError("UNIT_MISMATCH", f"all observations must use {units}")
        if item.orbit not in {"ASC", "DESC"}:
            raise GeodeticContractError("ORBIT_INVALID", "orbit must be ASC or DESC")
    if {x.orbit for x in observations} != {"ASC", "DESC"}:
        raise GeodeticContractError("DUAL_GEOMETRY_REQUIRED", "both ASC and DESC are required")
    if len({x.observation_id for x in observations}) != len(observations):
        raise GeodeticContractError("DUPLICATE_OBSERVATION_ID", "observation IDs must be unique")
    if len({(x.frame_id, utc_datetime(x.coordinate_epoch_utc, "coordinate_epoch_utc"), x.reference_id) for x in observations}) != 1:
        raise GeodeticContractError("DATUM_MISMATCH", "frame, coordinate epoch and physical reference IDs must match")
    if not isinstance(support, CommonSupport):
        raise GeodeticContractError("SUPPORT_EVIDENCE_REQUIRED", "explicit physical support association is required")
    for key in ("common_support_id", "association_evidence_id", "uncertainty_description"):
        nonempty_text(getattr(support, key), key)
    members = set(support.member_support_ids)
    if members != {x.support_id for x in observations}:
        raise GeodeticContractError("SUPPORT_MISMATCH", "association must cover exactly the observed targets")
    if support.mode == "SAME_PHYSICAL_TARGET":
        if members != {support.common_support_id}:
            raise GeodeticContractError("SUPPORT_MISMATCH", "different targets require an explicit kinematic model")
    elif support.mode == "KINEMATIC_MODEL":
        nonempty_text(support.kinematic_model_id, "kinematic_model_id")
    else:
        raise GeodeticContractError("SUPPORT_MODEL_INVALID", "nearest PS/distance alone is not physical support evidence")
    required = {"LOS", "REFERENCE_DATUM", "COMMON_SUPPORT", "TEMPORAL_MODEL"}
    if not required.issubset(set(support.covariance_components)):
        raise GeodeticContractError("COVARIANCE_SCOPE_INCOMPLETE", "total covariance must include LOS/reference/support/temporal contributions and their cross terms")
    y = finite_array([x.value for x in observations], "LOS_values", shape=(len(observations),))
    vectors = finite_array([x.vector_enu for x in observations], "LOS_vectors", shape=(len(observations), 3))
    return y, vectors


def _invert(observations: Sequence[LOSObservation], los_covariance: Any, *,
            support: CommonSupport, north: NorthModel, units: str,
            covariance_scope: str, independence_statement: str, max_condition: float,
            time_metadata: dict[str, Any], quantity: str) -> CombinedLOSResult:
    y, vectors = _shared(observations, support, units)
    cov = covariance_matrix(los_covariance, len(y), "los_covariance", positive_definite=True)
    if not isinstance(north, NorthModel):
        raise GeodeticContractError("NORTH_MODEL_REQUIRED", "explicit north mean/sigma and independence assumptions required")
    values = finite_array([north.mean, north.sigma], "north_model", shape=(2,))
    cross = finite_array(north.los_cross_covariance, "north_LOS_cross_covariance", shape=(len(y),))
    if values[1] < 0 or north.units != units:
        raise GeodeticContractError("NORTH_MODEL_INVALID", "north sigma must be nonnegative and units must match LOS")
    if north.independent_of_los is not True or np.any(cross != 0):
        raise GeodeticContractError("CORRELATED_NORTH_UNSUPPORTED", "existing solver requires explicitly independent N; nonzero cross-covariance cannot be dropped")
    nonempty_text(north.model_id, "north_model_id")
    nonempty_text(north.independence_evidence_id, "north_independence_evidence_id")
    nonempty_text(independence_statement, "independence_statement")
    nonempty_text(covariance_scope, "covariance_scope")
    if isinstance(max_condition, bool) or not math.isfinite(max_condition) or max_condition <= 1:
        raise GeodeticContractError("CONDITION_POLICY_INVALID", "max_condition must be finite and greater than one")
    try:
        result = invert_los(y, vectors, cov, north_m=float(values[0]), north_sigma_m=float(values[1]), max_condition=max_condition)
    except ValueError as exc:
        raise GeodeticContractError("LOS_INVERSION_REJECTED", str(exc)) from exc
    metadata = {"schema_version": "matched-los-v1", "quantity": quantity, "units": units,
                "frame_id": observations[0].frame_id, "reference_id": observations[0].reference_id,
                "coordinate_epoch_utc": utc_datetime(observations[0].coordinate_epoch_utc, "coordinate_epoch_utc").isoformat(),
                "support": asdict(support), "north_model": asdict(north),
                "covariance_scope": covariance_scope, "independence_statement": independence_statement,
                "time": time_metadata, "source_observations": [asdict(x) for x in observations],
                "input_covariance": cov.tolist(), "scientific_readiness": "NOT_VALIDATED",
                "physical_support_verified_here": False,
                "limitations": ["Declared associations/covariances require external acceptance.",
                                "Zero two-observation residual has zero residual degrees of freedom, not proven accuracy.",
                                "North is a supplied independent model; unknown systematic uncertainty is not estimated."]}
    body = {**metadata, "east": result.east_m, "up": result.up_m,
            "covariance_eu": result.covariance_eu_m2.tolist(),
            "conditional_covariance_eu": result.conditional_covariance_eu_m2.tolist(),
            "north_sensitivity": result.north_sensitivity.tolist(), "residuals": result.residuals_m.tolist(),
            "condition_number": result.condition_number, "degrees_of_freedom": result.degrees_of_freedom}
    return CombinedLOSResult(result.east_m, result.up_m, readonly(result.covariance_eu_m2),
                             readonly(result.conditional_covariance_eu_m2), readonly(result.north_sensitivity),
                             readonly(result.residuals_m), result.condition_number, result.degrees_of_freedom,
                             json.dumps(metadata, sort_keys=True, allow_nan=False), canonical_hash(body))


def invert_matched_velocity(observations: Sequence[LOSObservation], los_covariance: Any, *,
                            support: CommonSupport, north: NorthModel,
                            coverage_policy: TemporalCoveragePolicy, covariance_scope: str,
                            independence_statement: str, max_condition: float = 100.0) -> CombinedLOSResult:
    """Invert already-fitted LOS velocities on a common interval and trend model."""
    _shared(observations, support, "m/year")
    intervals = [_interval(x) for x in observations]
    if len(set(intervals)) != 1 or len({x.temporal_model_id for x in observations}) != 1:
        raise GeodeticContractError("TEMPORAL_MODEL_MISMATCH", "velocities require identical interval and trend model")
    for item in observations:
        nonempty_text(item.model_evidence_id, "model_evidence_id")
    coverage = [_coverage(x, coverage_policy) for x in observations]
    return _invert(observations, los_covariance, support=support, north=north, units="m/year",
                   covariance_scope=covariance_scope, independence_statement=independence_statement,
                   max_condition=max_condition, quantity="EU_VELOCITY",
                   time_metadata={"mode": "COMMON_INTERVAL_VELOCITY", "start": intervals[0][0].isoformat(),
                                  "end": intervals[0][1].isoformat(), "model_id": observations[0].temporal_model_id,
                                  "coverage_policy": asdict(coverage_policy), "coverage": coverage})


def invert_matched_displacement(observations: Sequence[LOSObservation], los_covariance: Any, *,
                                support: CommonSupport, north: NorthModel, covariance_scope: str,
                                independence_statement: str, coverage_policy: TemporalCoveragePolicy | None = None,
                                max_condition: float = 100.0) -> CombinedLOSResult:
    """Match exact endpoint displacements or explicitly pre-evaluated model values.

    No temporal model is fitted here. MODEL_EVALUATED requires existing model
    evidence and actual bracketing observations, and rejects extrapolation.
    """
    _shared(observations, support, "m")
    contexts = [(utc_datetime(x.reference_epoch, "reference_epoch"), utc_datetime(x.epoch, "epoch")) for x in observations]
    if len(set(contexts)) != 1 or contexts[0][0] >= contexts[0][1]:
        raise GeodeticContractError("EXACT_EPOCH_MISMATCH", "all observations require identical ordered reference and target epochs")
    if len({x.time_mode for x in observations}) != 1:
        raise GeodeticContractError("TIME_MODE_MISMATCH", "declare a consistent EXACT_EPOCHS or MODEL_EVALUATED product")
    mode = observations[0].time_mode
    coverage = []
    if mode == "EXACT_EPOCHS":
        for item in observations:
            times = _samples(item)
            if any(t not in times for t in contexts[0]):
                raise GeodeticContractError("UNOBSERVED_EXACT_EPOCH", "nearest acquisition is not an exact observation")
    elif mode == "MODEL_EVALUATED":
        if len({_interval(x) for x in observations}) != 1 or len({x.temporal_model_id for x in observations}) != 1:
            raise GeodeticContractError("TEMPORAL_MODEL_MISMATCH", "model evaluations require the same interval and model")
        for item in observations:
            nonempty_text(item.model_evidence_id, "model_evidence_id")
            times = _samples(item)
            if contexts[0][0] < times[0] or contexts[0][1] > times[-1]:
                raise GeodeticContractError("EXTRAPOLATION_UNSUPPORTED", "model endpoints must lie within observed temporal support")
            coverage.append(_coverage(item, coverage_policy))
    else:
        raise GeodeticContractError("TIME_MODE_INVALID", "only EXACT_EPOCHS and explicit MODEL_EVALUATED are supported")
    return _invert(observations, los_covariance, support=support, north=north, units="m",
                   covariance_scope=covariance_scope, independence_statement=independence_statement,
                   max_condition=max_condition, quantity="EU_DISPLACEMENT",
                   time_metadata={"mode": mode, "reference_epoch": contexts[0][0].isoformat(),
                                  "epoch": contexts[0][1].isoformat(), "coverage": coverage,
                                  "temporal_model_fitted_here": False})

"""Bounded versioned datum algebra, not reference selection or physical acceptance."""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Sequence

import numpy as np

from ._validation import (GeodeticContractError, canonical_hash, covariance_matrix,
                          finite_array, nonempty_text, readonly, utc_datetime)

IMPLEMENTED = True  # Explicit numerical core; native acceptance remains unverified.
TODO_ID = "P2.2"
MAX_COVARIANCE_DIM = 512


def _ids(values: Sequence[str], n: int, name: str) -> tuple[str, ...]:
    if isinstance(values, (str, bytes)) or len(values) != n:
        raise GeodeticContractError("IDENTITY_COUNT_MISMATCH", f"{name} requires {n} IDs")
    result = tuple(nonempty_text(v, name) for v in values)
    if len(set(result)) != n:
        raise GeodeticContractError("DUPLICATE_OBSERVATION_ID", f"{name} must be unique")
    return result


def _bounded(n: int) -> None:
    if not 1 <= n <= MAX_COVARIANCE_DIM:
        raise GeodeticContractError("COVARIANCE_BUDGET_EXCEEDED", "datum covariance dimension must be 1..512")


def _time_context(quantity: str, units: str, epoch: Any, interval: Any,
                  temporal_model_id: str | None) -> dict[str, Any]:
    if quantity not in {"LOS", "LOS_DISPLACEMENT", "LOS_VELOCITY"}:
        raise GeodeticContractError("QUANTITY_UNSUPPORTED", "expected LOS displacement or LOS_VELOCITY")
    if units != ("m/year" if quantity == "LOS_VELOCITY" else "m"):
        raise GeodeticContractError("UNIT_MISMATCH", "use m for displacement and m/year for velocity")
    if (epoch is None) == (interval is None):
        raise GeodeticContractError("TIME_CONTEXT_REQUIRED", "supply exactly one exact epoch or interval")
    if epoch is not None:
        if quantity == "LOS_VELOCITY":
            raise GeodeticContractError("TIME_CONTEXT_INVALID", "velocity requires a fitted interval")
        return {"kind": "EXACT_EPOCH", "epoch": utc_datetime(epoch, "epoch").isoformat()}
    if isinstance(interval, (str, bytes)) or len(interval) != 2:
        raise GeodeticContractError("TIME_CONTEXT_INVALID", "interval requires start and end")
    start, end = (utc_datetime(v, "interval") for v in interval)
    if start >= end:
        raise GeodeticContractError("TIME_CONTEXT_INVALID", "start must precede end")
    result = {"kind": "VELOCITY_INTERVAL" if quantity == "LOS_VELOCITY" else "DISPLACEMENT_INTERVAL",
              "start": start.isoformat(), "end": end.isoformat()}
    if quantity == "LOS_VELOCITY":
        result["temporal_model_id"] = nonempty_text(temporal_model_id, "temporal_model_id")
    return result


@dataclass(frozen=True)
class DatumProduct:
    """Copied read-only arrays with a content-derived identity and immutable metadata."""

    version_id: str
    values: np.ndarray
    covariance: np.ndarray
    transform: np.ndarray
    metadata_json: str

    @property
    def datum_state(self) -> str:
        return json.loads(self.metadata_json)["datum_state"]

    @property
    def scientific_readiness(self) -> str:
        return "NOT_VALIDATED"

    @property
    def physical_stability_established(self) -> bool:
        return False

    def to_dict(self) -> dict[str, Any]:
        return {**json.loads(self.metadata_json), "version_id": self.version_id,
                "values": self.values.tolist(), "covariance": self.covariance.tolist(),
                "transform": self.transform.tolist()}


def _product(values: np.ndarray, cov: np.ndarray, transform: np.ndarray,
             metadata: dict[str, Any]) -> DatumProduct:
    metadata = {"schema_version": "geodetic-datum-v1", **metadata,
                "physical_stability_established": False, "scientific_readiness": "NOT_VALIDATED"}
    body = {**metadata, "values": values.tolist(), "covariance": cov.tolist(),
            "transform": transform.tolist()}
    return DatumProduct(canonical_hash(body), readonly(values), readonly(cov), readonly(transform),
                        json.dumps(metadata, sort_keys=True, allow_nan=False))


def linear_reference(values: Any, joint_covariance: Any, transform: Any, *,
                     source_id: str, observation_ids: Sequence[str], output_ids: Sequence[str],
                     frame_id: str, coordinate_epoch_utc: Any, reference_id: str, quantity: str, units: str,
                     covariance_scope: str, reference_description: str,
                     epoch: Any = None, interval: Any = None,
                     temporal_model_id: str | None = None) -> DatumProduct:
    """Compute y=A x and Cy=A C A.T using supplied full covariance, including cross terms.

    Every row of A must sum to zero. A zero reference value is a gauge choice,
    never a measurement of physical stability. Unknown covariance is not zero.
    """
    x = finite_array(values, "values", ndim=1)
    _bounded(len(x))
    cov = covariance_matrix(joint_covariance, len(x), "joint_covariance")
    a = finite_array(transform, "transform", ndim=2)
    _bounded(a.shape[0])
    if a.shape[1] != len(x):
        raise GeodeticContractError("CONTRAST_INVALID", "transform column count must match input length")
    row_tolerance = 64 * np.finfo(float).eps * max(a.shape[1], 1) * np.max(np.abs(a), axis=1)
    if np.any(np.abs(a.sum(axis=1)) > row_tolerance):
        raise GeodeticContractError("CONTRAST_INVALID", "transform rows must have input length and sum to zero")
    metadata = {"source_id": nonempty_text(source_id, "source_id"),
                "frame_id": nonempty_text(frame_id, "frame_id"),
                "coordinate_epoch_utc": utc_datetime(coordinate_epoch_utc, "coordinate_epoch_utc").isoformat(),
                "reference_id": nonempty_text(reference_id, "reference_id"),
                "quantity": quantity, "units": units,
                "input_observation_ids": list(_ids(observation_ids, len(x), "observation_ids")),
                "output_ids": list(_ids(output_ids, len(a), "output_ids")),
                "covariance_scope": nonempty_text(covariance_scope, "covariance_scope"),
                "reference_description": nonempty_text(reference_description, "reference_description"),
                "time_context": _time_context(quantity, units, epoch, interval, temporal_model_id),
                "datum_state": "INTERNAL_CONSENSUS_ONLY", "fitted_control_ids": [],
                "lineage": [source_id, canonical_hash({"values": x.tolist(), "covariance": cov.tolist()})]}
    return _product(a @ x, a @ cov @ a.T, a, metadata)


def reference_timeseries(values_m: Any, joint_covariance_m2: Any, *, point_ids: Sequence[str],
                         epochs: Sequence[Any], reference_weights: Any, reference_epoch: Any,
                         source_id: str, frame_id: str, coordinate_epoch_utc: Any, reference_id: str,
                         covariance_scope: str) -> DatumProduct:
    """Fixed spatial+temporal contrast of complete [point,epoch] data, point-major order.

    A=(I-1w.T) kron (I-1e_ref.T). This explicit linear transformation does not
    replace robust reference selection. Missing epochs/membership changes fail.
    """
    x = finite_array(values_m, "values_m", ndim=2)
    p, t = x.shape
    _bounded(p * t)
    points = _ids(point_ids, p, "point_ids")
    if isinstance(epochs, (str, bytes)) or len(epochs) != t:
        raise GeodeticContractError("EPOCH_COUNT_MISMATCH", "one exact timestamp is required per column")
    times = tuple(utc_datetime(v, "epochs") for v in epochs)
    if len(set(times)) != t or any(a >= b for a, b in zip(times, times[1:])):
        raise GeodeticContractError("EPOCH_ORDER_INVALID", "epochs must increase strictly without duplicates")
    ref = utc_datetime(reference_epoch, "reference_epoch")
    if ref not in times:
        raise GeodeticContractError("REFERENCE_EPOCH_MISSING", "reference epoch must be observed exactly")
    w = finite_array(reference_weights, "reference_weights", ndim=1, shape=(p,))
    if np.any(w < 0) or not np.isclose(w.sum(), 1, atol=1e-12, rtol=0):
        raise GeodeticContractError("REFERENCE_WEIGHTS_INVALID", "fixed nonnegative weights must sum to one")
    cov = covariance_matrix(joint_covariance_m2, p * t, "joint_covariance_m2")
    temporal = np.eye(t)
    temporal[:, times.index(ref)] -= 1
    a = np.kron(np.eye(p) - np.outer(np.ones(p), w), temporal)
    ids = [f"{point}@{stamp.isoformat()}" for point in points for stamp in times]
    metadata = {"source_id": nonempty_text(source_id, "source_id"),
                "frame_id": nonempty_text(frame_id, "frame_id"),
                "coordinate_epoch_utc": utc_datetime(coordinate_epoch_utc, "coordinate_epoch_utc").isoformat(),
                "reference_id": nonempty_text(reference_id, "reference_id"),
                "quantity": "LOS_DISPLACEMENT", "units": "m", "input_observation_ids": ids,
                "output_ids": ids, "covariance_scope": nonempty_text(covariance_scope, "covariance_scope"),
                "reference_description": "Fixed declared spatial weights and exact temporal contrast",
                "time_context": {"kind": "OBSERVED_EPOCHS", "epochs": [v.isoformat() for v in times],
                                 "reference_epoch": ref.isoformat(), "point_ids": list(points),
                                 "array_shape": [p, t], "flatten_order": "POINT_MAJOR"},
                "datum_state": "INTERNAL_CONSENSUS_ONLY", "fitted_control_ids": [],
                "lineage": [source_id, canonical_hash({"values": x.tolist(), "covariance": cov.tolist(), "weights": w.tolist()})]}
    return _product(a @ x.reshape(-1), a @ cov @ a.T, a, metadata)


def tie_external_offset(product: DatumProduct, external_values: Any, *,
                        control_indices: Sequence[int], control_ids: Sequence[str],
                        control_roles: Sequence[str], control_source_ids: Sequence[str],
                        association_evidence_ids: Sequence[str], joint_covariance: Any,
                        external_reference_id: str, protocol_id: str, independence_statement: str,
                        control_frame_id: str, control_coordinate_epoch_utc: Any,
                        control_quantity: str, control_units: str,
                        control_time_context: dict[str, Any]) -> DatumProduct:
    """GLS additive tie using ESTIMATION controls and full [product,external] covariance.

    The caller supplies independent external observations already on the same
    support/observable. Association evidence is retained, not physically verified
    here. One offset cannot recover a time-dependent gauge of a whole time series.
    """
    if not isinstance(product, DatumProduct):
        raise GeodeticContractError("DATUM_PRODUCT_INVALID", "expected DatumProduct")
    body = product.to_dict()
    version = body.pop("version_id")
    if canonical_hash(body) != version:
        raise GeodeticContractError("DATUM_PRODUCT_CHANGED", "product does not match its version identity")
    if body["time_context"]["kind"] == "OBSERVED_EPOCHS":
        raise GeodeticContractError("TIME_DEPENDENT_GAUGE_UNRESOLVED", "one offset cannot resolve a multi-epoch common mode")
    if utc_datetime(control_coordinate_epoch_utc, "control_coordinate_epoch_utc") != utc_datetime(body["coordinate_epoch_utc"], "product coordinate_epoch_utc"):
        raise GeodeticContractError("CONTROL_CONTEXT_MISMATCH", "control coordinate epoch must match the product")
    if (control_frame_id, control_quantity, control_units, control_time_context) != (body["frame_id"], body["quantity"], body["units"], body["time_context"]):
        raise GeodeticContractError("CONTROL_CONTEXT_MISMATCH", "controls must match frame, quantity, units and exact time context")
    g = finite_array(external_values, "external_values", ndim=1)
    n, k = len(product.values), len(g)
    _bounded(n + k)
    if not k or isinstance(control_indices, (str, bytes)) or len(control_indices) != k:
        raise GeodeticContractError("CONTROL_COUNT_INVALID", "one product index is required per control")
    if any(isinstance(i, (bool, np.bool_)) or not isinstance(i, (int, np.integer)) or not 0 <= i < n for i in control_indices):
        raise GeodeticContractError("CONTROL_INDEX_INVALID", "indices must select existing product observations")
    if len(set(control_indices)) != k:
        raise GeodeticContractError("DUPLICATE_CONTROL_SUPPORT", "control indices must be unique")
    ids = _ids(control_ids, k, "control_ids")
    if set(ids) & set(body["input_observation_ids"] + body["output_ids"] + body["fitted_control_ids"]):
        raise GeodeticContractError("CONTROL_LEAKAGE", "control IDs must not reuse product/prior-fit observations")
    if len(control_roles) != k or any(role != "ESTIMATION" for role in control_roles):
        raise GeodeticContractError("CONTROL_ROLE_INVALID", "only ESTIMATION controls may determine the datum")
    if len(control_source_ids) != k or len(association_evidence_ids) != k:
        raise GeodeticContractError("CONTROL_METADATA_MISSING", "source and association evidence required per control")
    sources = [nonempty_text(s, "control_source_ids") for s in control_source_ids]
    associations = [nonempty_text(s, "association_evidence_ids") for s in association_evidence_ids]
    if any(s == body["source_id"] for s in sources):
        raise GeodeticContractError("CONTROL_SOURCE_NOT_INDEPENDENT", "external source cannot be SAR source")
    statement = nonempty_text(independence_statement, "independence_statement")
    protocol = nonempty_text(protocol_id, "protocol_id")
    joint = covariance_matrix(joint_covariance, n + k, "joint_covariance")
    covariance_scale = max(float(np.max(np.abs(joint[:n, :n]))), float(np.max(np.abs(product.covariance))))
    covariance_tolerance = 64 * np.finfo(float).eps * n * covariance_scale
    if np.max(np.abs(joint[:n, :n] - product.covariance)) > covariance_tolerance:
        raise GeodeticContractError("COVARIANCE_LINEAGE_MISMATCH", "product covariance block must retain propagated terms")
    selector = np.eye(n)[list(control_indices)]
    difference = np.concatenate([-selector, np.eye(k)], axis=1)
    residual_cov = covariance_matrix(difference @ joint @ difference.T, k, "control_residual_covariance", positive_definite=True)
    solved = np.linalg.solve(residual_cov, np.ones(k))
    weights = solved / (np.ones(k) @ solved)
    residuals = g - selector @ product.values
    offset = float(weights @ residuals)
    a = np.concatenate([np.eye(n), np.zeros((n, k))], axis=1) + np.outer(np.ones(n), weights) @ difference
    metadata = {k: v for k, v in body.items() if k not in {"values", "covariance", "transform"}}
    metadata.update(reference_id=nonempty_text(external_reference_id, "external_reference_id"),
                    datum_state="EXTERNALLY_TIED", input_observation_ids=body["output_ids"] + list(ids),
                    fitted_control_ids=body["fitted_control_ids"] + list(ids),
                    lineage=body["lineage"] + [version, protocol],
                    fit_metadata={"offset": offset, "offset_variance": float(weights @ residual_cov @ weights),
                                  "weights": weights.tolist(), "residuals_before_fit": residuals.tolist(),
                                  "residuals_after_fit": (residuals - offset).tolist(),
                                  "control_roles": list(control_roles), "control_source_ids": sources,
                                  "association_evidence_ids": associations, "control_indices": list(map(int, control_indices)),
                                  "protocol_id": protocol, "independence_statement": statement,
                                  "external_data_verified_here": False,
                                  "model": "ONE_ADDITIVE_OFFSET_FOR_DECLARED_OBSERVABLE"})
    return _product(a @ np.concatenate([product.values, g]), a @ joint @ a.T, a, metadata)

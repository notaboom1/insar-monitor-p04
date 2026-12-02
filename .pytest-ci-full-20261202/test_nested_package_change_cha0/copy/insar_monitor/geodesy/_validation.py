"""Shared strict contracts for bounded, offline geodetic calculations.

The matrix limit bounds dense covariance work; it is not a science criterion.
No missing covariance is replaced by zeros and no frame/time transformation is
inferred from labels. Public calculations copy arrays before marking them readonly.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any

import numpy as np

MAX_COVARIANCE_DIM = 512
MAX_ARRAY_ELEMENTS = MAX_COVARIANCE_DIM ** 2


class GeodeticContractError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def nonempty_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise GeodeticContractError("TEXT_REQUIRED", f"{name} must be non-empty text")
    return value


def readonly(array: Any) -> np.ndarray:
    result = np.array(array, dtype=float, copy=True)
    result.setflags(write=False)
    return result


def finite_array(value: Any, name: str, *, ndim: int | None = None,
                 shape: tuple[int | None, ...] | None = None) -> np.ndarray:
    if value is None:
        raise GeodeticContractError("ARRAY_REQUIRED", f"{name} is missing")
    # Reject booleans even when mixed with numbers, before NumPy coerces them.
    def check_booleans(item: Any) -> None:
        if isinstance(item, (bool, np.bool_)):
            raise GeodeticContractError("ARRAY_TYPE", f"{name} must not contain booleans")
        if isinstance(item, (list, tuple)):
            for child in item:
                check_booleans(child)
    check_booleans(value)
    try:
        source = np.asarray(value)
        if source.dtype.kind not in "fiu":
            raise GeodeticContractError("ARRAY_TYPE", f"{name} must contain real numbers")
        if source.size > MAX_ARRAY_ELEMENTS:
            raise GeodeticContractError("ARRAY_LIMIT", f"{name} exceeds the bounded array limit")
        result = np.array(source, dtype=float, copy=True)
    except (TypeError, ValueError) as exc:
        if isinstance(exc, GeodeticContractError):
            raise
        raise GeodeticContractError("ARRAY_TYPE", f"{name} is not a numeric rectangular array") from exc
    if ndim is not None and result.ndim != ndim:
        raise GeodeticContractError("ARRAY_SHAPE", f"{name} must have {ndim} dimensions")
    if shape is not None and (result.ndim != len(shape) or any(
            required is not None and actual != required
            for actual, required in zip(result.shape, shape))):
        raise GeodeticContractError("ARRAY_SHAPE", f"{name} must have shape {shape}")
    if not np.isfinite(result).all():
        raise GeodeticContractError("ARRAY_NONFINITE", f"{name} must be finite; unknown values are not zero")
    result.setflags(write=False)
    return result


def covariance_matrix(value: Any, n: int, name: str, *,
                      positive_definite: bool = False) -> np.ndarray:
    if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= MAX_COVARIANCE_DIM:
        raise GeodeticContractError("COVARIANCE_LIMIT", f"{name} dimension must be 1..{MAX_COVARIANCE_DIM}")
    result = finite_array(value, name, shape=(n, n))
    scale = float(np.max(np.abs(result)))
    tolerance = 64 * np.finfo(float).eps * max(n, 1) * scale
    if np.max(np.abs(result-result.T)) > tolerance:
        raise GeodeticContractError("COVARIANCE_ASYMMETRIC", f"{name} must be symmetric")
    symmetric = result*0.5 + result.T*0.5
    try:
        eigenvalues = np.linalg.eigvalsh(symmetric)
    except np.linalg.LinAlgError as exc:
        raise GeodeticContractError("COVARIANCE_NUMERICAL", f"{name} eigendecomposition failed") from exc
    if not np.isfinite(eigenvalues).all():
        raise GeodeticContractError("COVARIANCE_NUMERICAL", f"{name} eigendecomposition is nonfinite")
    if eigenvalues[0] < -tolerance:
        raise GeodeticContractError("COVARIANCE_INDEFINITE", f"{name} must be positive semidefinite")
    if positive_definite and eigenvalues[0] <= tolerance:
        raise GeodeticContractError("COVARIANCE_SINGULAR", f"{name} must be positive definite")
    return readonly(symmetric)


def utc_datetime(value: Any, name: str) -> datetime:
    if isinstance(value, str):
        if "T" not in value:
            raise GeodeticContractError("UTC_REQUIRED", f"{name} requires an explicit ISO-8601 instant")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise GeodeticContractError("UTC_REQUIRED", f"{name} is not a supported UTC instant") from exc
    elif isinstance(value, datetime):
        parsed = value
    else:
        raise GeodeticContractError("UTC_REQUIRED", f"{name} must be an explicit timezone-aware instant")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise GeodeticContractError("UTC_REQUIRED", f"{name} has no timezone")
    return parsed.astimezone(timezone.utc)


def canonical_hash(document: Any) -> str:
    try:
        encoded = json.dumps(document, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise GeodeticContractError("JSON_CONTRACT", "document is not finite canonical JSON") from exc
    return hashlib.sha256(encoded).hexdigest()

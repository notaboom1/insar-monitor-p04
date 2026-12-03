"""Explicit data contracts for an embeddable, single-reference PS processor.

The canonical convention is angle(secondary * conj(reference)), with positive
LOS displacement towards the satellite. All numerical phases are radians and
coordinates/metres. A hash-bound geometry/time contract may supply exact UTC
instants; other inputs use UTC calendar days. No vertical displacement is
inferred by this package.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from typing import Any

import numpy as np

SCHEMA_VERSION = "psinsar.stack/1"
CANONICAL_PHASE = "secondary_minus_reference"


class InputError(ValueError):
    """A stack cannot support the requested calculation."""


class ProcessingCancelled(RuntimeError):
    """A cooperative cancellation request was received."""


def wrap_phase(value):
    value = np.asarray(value)
    return np.arctan2(np.sin(value), np.cos(value))


def parse_dates(values) -> np.ndarray:
    parsed = []
    for value in values:
        if isinstance(value, bytes):
            value = value.decode("ascii")
        text = str(value)
        if len(text) == 8 and text.isdigit():
            text = datetime.strptime(text, "%Y%m%d").strftime("%Y-%m-%d")
        try:
            day = np.datetime64(text, "D")
        except (ValueError, TypeError) as exc:
            raise InputError(f"Invalid acquisition date {value!r}") from exc
        if np.isnat(day):
            raise InputError("Acquisition dates cannot contain NaT")
        year = int(day.astype("datetime64[Y]").astype(np.int64)) + 1970
        if not 1 <= year <= 9999:
            raise InputError("Acquisition dates must fit the canonical YYYY-MM-DD calendar format")
        parsed.append(day)
    return np.asarray(parsed, dtype="datetime64[D]")


def _exact_utc_instants(metadata, dates):
    contract = metadata.get("geometry_time_contract")
    if contract is None:
        return None
    if not isinstance(contract, dict) or contract.get("schema_version") != "insar-geometry-time-contract/1":
        raise InputError("geometry_time_contract is invalid")
    time_contract = contract.get("time")
    if not isinstance(time_contract, dict):
        raise InputError("geometry_time_contract has no time axis")
    expected_labels = [str(value).replace("-", "") for value in dates]
    if time_contract.get("date_labels") != expected_labels:
        raise InputError("geometry_time_contract dates disagree with the PS acquisition axis")
    basis = time_contract.get("axis_time_basis")
    instants = time_contract.get("acquisition_instants_utc")
    if basis == "UTC_DATE":
        if instants is not None:
            raise InputError("UTC_DATE contracts must not declare exact acquisition instants")
        return None
    if basis != "UTC_INSTANT" or not isinstance(instants, list) or len(instants) != len(dates):
        raise InputError("UTC_INSTANT contracts must declare one instant per acquisition")
    parsed = []
    for expected_date, value in zip(dates, instants):
        if not isinstance(value, str) or len(value) > 40:
            raise InputError("Exact acquisition instants must be bounded ISO-8601 UTC strings")
        try:
            instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if instant.tzinfo is None or instant.utcoffset() != timezone.utc.utcoffset(instant):
                raise ValueError("UTC offset required")
            instant = instant.astimezone(timezone.utc)
            canonical = instant.isoformat(timespec="microseconds").replace("+00:00", "Z")
            if canonical != value or instant.date().isoformat() != str(expected_date):
                raise ValueError("instant does not match its calendar date")
        except (ValueError, OverflowError) as exc:
            raise InputError("Exact acquisition instant is invalid or disagrees with its date axis") from exc
        parsed.append(instant)
    if any(later <= earlier for earlier, later in zip(parsed, parsed[1:])):
        raise InputError("Exact acquisition instants must be strictly increasing")
    return parsed


def topo_sensitivity(bperp_m, slant_range_m, incidence_rad, wavelength_m):
    """Convert a *signed* perpendicular baseline to phase/metre of DEM error.

    g = -4*pi*bperp/(lambda*range*sin(incidence)). The caller must establish
    the baseline orientation in its upstream processor. A scalar baseline
    length without its signed convention is insufficient. Supply g directly
    to Stack when the upstream processor already provides a derivative.
    """
    values = []
    for value, name in ((bperp_m, "bperp_m"), (slant_range_m, "slant_range_m"), (incidence_rad, "incidence_rad")):
        array = np.asarray(value)
        if array.dtype.kind not in "fiu":
            raise InputError(f"{name} must contain real numeric values")
        values.append(array.astype(np.float64, copy=False))
    baseline, distance, incidence = values
    distance, incidence = np.atleast_1d(distance), np.atleast_1d(incidence)
    if (isinstance(wavelength_m, (bool, np.bool_)) or not isinstance(wavelength_m, (int, float, np.integer, np.floating))
            or not np.isfinite(wavelength_m) or not 0 < wavelength_m < 10):
        raise InputError("wavelength_m must be a finite positive radar wavelength")
    if (baseline.ndim not in (1, 2) or not baseline.size or distance.ndim != 1 or incidence.ndim != 1
            or not distance.size or not incidence.size):
        raise InputError("Baselines must be (epochs,) or (points, epochs); range and incidence must be scalar or point vectors")
    if (not np.all(np.isfinite(baseline)) or not np.all(np.isfinite(distance))
            or not np.all(np.isfinite(incidence)) or np.any(distance <= 0)
            or np.any(incidence <= 0) or np.any(incidence >= np.pi / 2)):
        raise InputError("Invalid baseline, range, or incidence geometry")
    try:
        distance, incidence = np.broadcast_arrays(distance, incidence)
    except ValueError as exc:
        raise InputError("Range and incidence point counts do not agree") from exc
    if baseline.ndim == 2 and len(distance) not in (1, baseline.shape[0]):
        raise InputError("Geometry point count must match the baseline rows")
    scale = -4 * np.pi / (wavelength_m * distance * np.sin(incidence))
    if baseline.ndim == 1:
        return scale[:, None] * baseline[None, :]
    if baseline.ndim == 2:
        return scale[:, None] * baseline


@dataclass
class Stack:
    phase_rad: np.ndarray
    xy_m: np.ndarray
    dates: np.ndarray
    topo_phase_per_m: np.ndarray
    wavelength_m: float
    reference_epoch: int
    phase_convention: str
    amplitude: np.ndarray | None = None
    amplitude_dispersion: np.ndarray | None = None
    lonlat_deg: np.ndarray | None = None
    point_ids: np.ndarray | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.metadata, dict):
            raise InputError("metadata must be a JSON object")
        self.phase_rad = np.asarray(self.phase_rad)
        if self.phase_rad.dtype.kind not in "f":
            raise InputError("phase_rad must be a real floating-point array in radians")
        if self.phase_rad.ndim != 2:
            raise InputError("phase_rad must have shape (points, epochs)")
        n, t = self.phase_rad.shape
        if n < 3 or t < 4:
            raise InputError("At least three points and four acquisitions are required")
        self.xy_m = np.asarray(self.xy_m, dtype=np.float64)
        if self.xy_m.shape != (n, 2) or not np.all(np.isfinite(self.xy_m)):
            raise InputError("xy_m must be finite metric coordinates with shape (N, 2)")
        if len(np.unique(self.xy_m, axis=0)) != n:
            raise InputError("Duplicate xy_m positions must be resolved before processing")
        self.dates = parse_dates(self.dates)
        if self.dates.shape != (t,) or np.any(np.diff(self.dates).astype(int) <= 0):
            raise InputError("Acquisition dates must be unique, sorted, and match epochs")
        _exact_utc_instants(self.metadata, self.dates)
        if isinstance(self.reference_epoch, bool) or not isinstance(self.reference_epoch, (int, np.integer)):
            raise InputError("reference_epoch must be an integer")
        if not 0 <= self.reference_epoch < t:
            raise InputError("reference_epoch is outside the acquisition list")
        if (isinstance(self.wavelength_m, (bool, np.bool_))
                or not isinstance(self.wavelength_m, (int, float, np.integer, np.floating))
                or not np.isfinite(self.wavelength_m) or not 0 < self.wavelength_m < 10):
            raise InputError("wavelength_m must be a finite radar wavelength in metres")
        if self.phase_convention not in (CANONICAL_PHASE, "reference_minus_secondary"):
            raise InputError("Explicit phase_convention is required")
        g = np.asarray(self.topo_phase_per_m)
        if g.dtype.kind not in "fiu":
            raise InputError("topo_phase_per_m must contain real numeric derivatives")
        if g.dtype.kind != "f":
            g = g.astype(np.float64)
        if g.shape == (t,):
            g = np.broadcast_to(g, (n, t))
        elif g.shape == (1, t):
            g = np.broadcast_to(g, (n, t))
        if g.shape != (n, t):
            raise InputError("topo_phase_per_m must be (N,T), (1,T), or (T,)")
        if np.max(np.abs(g[:, self.reference_epoch])) > 1e-10:
            raise InputError("DEM phase sensitivities must be finite and zero at reference epoch")
        self.topo_phase_per_m = g
        ref = self.phase_rad[:, self.reference_epoch]
        if not np.all(np.isfinite(ref)) or np.max(np.abs(wrap_phase(ref))) > 1e-6:
            raise InputError("The reference acquisition must contain zero phase for every point")
        # Never allocate a mask/copy of the entire N x T stack: disk-backed
        # inputs must remain useful to the tiled processor at validation time.
        rows = max(1, (4 * 1024 * 1024) // max(t * 8, 1))
        for start in range(0, n, rows):
            block = self.phase_rad[start:start + rows]
            if np.any(np.isinf(block)):
                raise InputError("Use NaN for missing phase, not infinity")
            if np.any(np.abs(block) > np.pi + 1e-5):
                raise InputError("Input phases must be wrapped to [-pi, pi]")
            if not np.all(np.isfinite(g[start:start + rows])):
                raise InputError("DEM phase sensitivities must be finite and zero at reference epoch")
        if self.phase_convention == "reference_minus_secondary":
            self.phase_rad = -self.phase_rad
            self.topo_phase_per_m = -self.topo_phase_per_m
            self.metadata = {**self.metadata, "input_phase_convention": self.phase_convention}
            self.phase_convention = CANONICAL_PHASE
        if self.amplitude is not None:
            self.amplitude = np.asarray(self.amplitude)
            if self.amplitude.shape != (n, t) or self.amplitude.dtype.kind not in "fiu":
                raise InputError("amplitude must have shape (N,T) with real values")
            for start in range(0, n, rows):
                block = self.amplitude[start:start + rows]
                if np.any(np.isinf(block)) or np.any(block < 0):
                    raise InputError("Amplitude must be non-negative; missing values use NaN")
        if self.amplitude_dispersion is not None:
            self.amplitude_dispersion = np.asarray(self.amplitude_dispersion, dtype=float)
            if (self.amplitude_dispersion.shape != (n,) or np.any(self.amplitude_dispersion < 0)
                    or np.any(np.isinf(self.amplitude_dispersion))):
                raise InputError("amplitude_dispersion must be non-negative or NaN, with shape (N,)")
        if self.amplitude is None and self.amplitude_dispersion is None:
            raise InputError("Supply amplitude or an explicitly precomputed amplitude_dispersion")
        if self.lonlat_deg is not None:
            self.lonlat_deg = np.asarray(self.lonlat_deg, dtype=float)
            if self.lonlat_deg.shape != (n, 2) or not np.all(np.isfinite(self.lonlat_deg)):
                raise InputError("lonlat_deg must have shape (N,2) and finite coordinates")
            if np.any(np.abs(self.lonlat_deg[:, 0]) > 180) or np.any(np.abs(self.lonlat_deg[:, 1]) > 90):
                raise InputError("Invalid longitude or latitude in degrees")
        if self.point_ids is None:
            self.point_ids = np.arange(n, dtype=np.int64)
        self.point_ids = np.asarray(self.point_ids)
        if self.point_ids.shape != (n,) or self.point_ids.dtype.kind not in "iu" or len(np.unique(self.point_ids)) != n:
            raise InputError("point_ids must be unique integers with shape (N,)")
        if self.point_ids.dtype.kind == "u" and np.any(self.point_ids > np.iinfo(np.int64).max):
            raise InputError("point_ids must fit signed 64-bit integers without loss")
        self.point_ids = self.point_ids.astype(np.int64, copy=False)
        if not isinstance(self.metadata, dict):
            raise InputError("metadata must be a JSON object")
        try:
            json.dumps(self.metadata, allow_nan=False)
        except (ValueError, TypeError) as exc:
            raise InputError("metadata must contain only finite JSON-compatible values") from exc

    @property
    def shape(self):
        return self.phase_rad.shape

    @property
    def years(self):
        instants = _exact_utc_instants(self.metadata, self.dates)
        if instants is not None:
            reference = instants[self.reference_epoch]
            return np.asarray([(instant - reference).total_seconds() / (365.25 * 86400.0)
                               for instant in instants], dtype=np.float64)
        return (self.dates - self.dates[self.reference_epoch]).astype(float) / 365.25

    @property
    def phase_to_mm(self):
        return self.wavelength_m * 1000 / (4 * np.pi)

    def validate(self):
        """Recheck the contract after host-side edits, before starting a run.

        Array mutation during processing is unsupported; the caller owns that
        synchronization. Validation does not copy a large stack unnecessarily.
        """
        self.__post_init__()
        return self

    def subset(self, indices):
        indices = np.asarray(indices)
        if (indices.ndim != 1 or indices.dtype.kind not in "iu"
                or np.any(indices < 0) or np.any(indices >= self.shape[0])
                or len(np.unique(indices)) != len(indices)):
            raise InputError("subset indices must be unique, nonnegative integer indexes within the stack")
        return Stack(
            phase_rad=self.phase_rad[indices], xy_m=self.xy_m[indices], dates=self.dates,
            topo_phase_per_m=self.topo_phase_per_m[indices], wavelength_m=self.wavelength_m,
            reference_epoch=self.reference_epoch, phase_convention=self.phase_convention,
            amplitude=None if self.amplitude is None else self.amplitude[indices],
            amplitude_dispersion=None if self.amplitude_dispersion is None else self.amplitude_dispersion[indices],
            lonlat_deg=None if self.lonlat_deg is None else self.lonlat_deg[indices],
            point_ids=self.point_ids[indices], metadata=dict(self.metadata),
        )

    def fingerprint(self):
        digest = hashlib.sha256()
        attrs = dict(schema=SCHEMA_VERSION, wavelength_m=self.wavelength_m,
                     reference_epoch=int(self.reference_epoch), phase_convention=self.phase_convention,
                     metadata=self.metadata)
        digest.update(json.dumps(attrs, sort_keys=True, allow_nan=False).encode())
        for name in ("phase_rad", "xy_m", "dates", "topo_phase_per_m", "amplitude",
                     "amplitude_dispersion", "lonlat_deg", "point_ids"):
            array = getattr(self, name)
            digest.update(name.encode())
            if array is None:
                digest.update(b"none")
                continue
            digest.update(str(array.dtype).encode())
            digest.update(str(array.shape).encode())
            bytes_per_row = max(1, int(np.prod(array.shape[1:])) * array.dtype.itemsize)
            rows = max(1, 8 * 1024**2 // bytes_per_row)
            for start in range(0, len(array), rows):
                digest.update(np.ascontiguousarray(array[start:start + rows]).tobytes())
        return digest.hexdigest()


def stack_from_complex(ifg, *, amplitude=None, **kwargs):
    """Read already coregistered, flat-earth/topography-corrected IFGs.

    Complex zero denotes NoData, not a measured zero phase. The reference
    column must consist of 1+0j. This function performs no SAR preprocessing.
    """
    data = np.asarray(ifg)
    if data.dtype.kind != "c":
        raise InputError("Interferograms must be complex-valued")
    phase = np.angle(data)
    phase[~np.isfinite(data) | (np.abs(data) == 0)] = np.nan
    return Stack(phase_rad=phase, amplitude=amplitude, **kwargs)

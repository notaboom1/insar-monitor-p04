"""Explicit correction fields and independently implemented nuisance estimators.

All stored values are *apparent LOS displacement to subtract*, in metres,
positive toward the satellite. A correction is neither independent truth nor
scientific acceptance. Models fitted to the observations retain that dependency.

Methods: Fattahi & Amelung (2013), doi:10.1109/TGRS.2012.2227761 (DEM);
Gomba et al. (2016), doi:10.1109/TGRS.2015.2481079 (split spectrum);
Jolivet et al. (2011), doi:10.1029/2011GL048757 (weather delay);
IERS Conventions 2010, chapter 7, through the separately installed MIT pyTMD
implementation (solid Earth tides). No MintPy or PySolid source is vendored.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import tempfile
from typing import Mapping

import numpy as np

from . import native_sbas_io as _io

CORRECTION_SCHEMA = "insar-native-correction/1"
KINDS = frozenset(("troposphere", "ionosphere", "solid_earth_tide", "dem_error", "orbital_ramp", "external_los"))
UNCERTAINTIES = frozenset(("unknown", "estimated_from_observations", "independent_external_variance"))
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_C = 299_792_458.0


class CorrectionError(_io.NativeSBASIOError):
    """A correction could not satisfy its explicit physical/data contract."""


def _fail(code, message):
    raise CorrectionError(code, message)


def _numeric_contract(function):
    @wraps(function)
    def checked(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except (FloatingPointError, OverflowError, ZeroDivisionError, np.linalg.LinAlgError) as exc:
            raise CorrectionError("CORRECTION_NUMERIC_RANGE", "correction calculation exceeds stable float64 range") from exc
    return checked


def _hash(value, name):
    if not isinstance(value, str) or not _SHA.fullmatch(value):
        _fail("CORRECTION_HASH_INVALID", f"{name} must be a lowercase SHA256 digest")
    return value


def _file_hash(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _number(value, name, *, positive=False):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
        _fail("CORRECTION_NUMBER_INVALID", f"{name} must be a finite number")
    try:
        x = float(value)
    except (ValueError, TypeError, OverflowError) as exc:
        raise CorrectionError("CORRECTION_NUMBER_INVALID", f"{name} is outside float64 range") from exc
    if not math.isfinite(x) or positive and x <= 0:
        _fail("CORRECTION_NUMBER_INVALID", f"{name} must be finite" + (" and positive" if positive else ""))
    return x


def _array(value, name, ndim=None, *, finite=True):
    try:
        pending = [value] if isinstance(value,(list,tuple)) else []
        while pending:
            element = pending.pop()
            if isinstance(element,(bool,np.bool_)):
                raise ValueError("boolean numeric value")
            if isinstance(element,(list,tuple)):
                pending.extend(element)
        a = np.asarray(value)
        if a.dtype.kind not in "fiu" or ndim is not None and a.ndim != ndim:
            raise ValueError("type or dimensions")
        source = a
        with np.errstate(over="raise", invalid="raise"):
            a = np.array(source, dtype=np.float64, copy=True)
        if np.any(np.isfinite(source) & (source != 0) & (a == 0)):
            raise ValueError("float64 underflow")
        if finite and not np.isfinite(a).all():
            raise ValueError("nonfinite values")
        return a
    except (ValueError, TypeError, OverflowError, FloatingPointError) as exc:
        raise CorrectionError("CORRECTION_ARRAY_INVALID", f"{name} must be a finite real array of the required shape") from exc


def _mask(value, shape, name="valid"):
    try:
        a = np.asarray(value)
        if a.dtype.kind != "b" or a.shape != tuple(shape):
            raise ValueError("boolean array of matching shape required")
        return a.copy()
    except (ValueError, TypeError) as exc:
        raise CorrectionError("CORRECTION_MASK_INVALID", f"{name} must be an explicit boolean array of matching shape") from exc


def _observations(value, valid, ndim=None):
    a = _array(value, "observations", ndim, finite=False)
    mask = np.ones(a.shape, dtype=bool) if valid is None else _mask(valid, a.shape)
    if np.any(mask & ~np.isfinite(a)):
        _fail("CORRECTION_NONFINITE", "all unmasked observations must be finite")
    return a, mask


def _pixel(value, shape):
    return _io._uncertainty_reference(value, (1, *shape))


def correction_grid_id(target_stack_sha256, shape):
    """An exact-file/grid binding, not a georeferencing or accuracy claim."""
    _hash(target_stack_sha256, "target_stack_sha256")
    if not isinstance(shape, (tuple, list)) or len(shape) != 3 or any(type(v) is not int or v < 1 for v in shape):
        _fail("CORRECTION_SHAPE_INVALID", "target shape must be (M,H,W)")
    payload = json.dumps([target_stack_sha256, list(shape)], separators=(",", ":")).encode()
    return "exact-stack-grid:" + hashlib.sha256(payload).hexdigest()


def create_correction_stack(path, values_m, valid, *, dates, domain, pairs,
                            target_stack_sha256, kind, effect_id, source_sha256,
                            model, grid_id, uncertainty, time_basis,
                            variance_m2=None, spatial_reference_pixel=None,
                            temporal_reference_epoch=None,
                            provenance=None, max_output_bytes=1024**4):
    """Create an immutable, explicitly bound correction HDF5 file.

    ``values_m`` is (N,H,W) for ``domain='epoch'`` or (M,H,W) for
    ``domain='ifgram'``. Pairs always specify the target network. Unreferenced
    fields use spatial_reference_pixel=None; already referenced fields bind to
    exactly that pixel and are never referenced a second time.

    independent_external_variance asserts errors independent of observations
    and of every other correction applied to the product,
    independent between the stored samples and spatial pixels *before* any
    indicated referencing. Supplied variances never imply negligible model
    error. Epoch variances become full, correlated IFG covariance downstream.
    Pre-referenced variances already include their reference error; their
    zero-valued anchor must have zero variance. Cross-pixel covariance remains
    unrepresented and is explicitly reported by the reader.
    Temporally referenced epoch fields may be supplied for point correction,
    but their variances are not independent: such variance-only inputs fail.
    """
    target = _io._path(path)
    if os.path.lexists(target):
        _fail("OUTPUT_EXISTS", "correction output already exists")
    if (not isinstance(domain, str) or not isinstance(kind, str) or not isinstance(uncertainty, str)
            or domain not in ("epoch", "ifgram") or kind not in KINDS or uncertainty not in UNCERTAINTIES):
        _fail("CORRECTION_CONTRACT_INVALID", "explicit supported domain, kind and uncertainty are required")
    ds = _io._dates(dates, time_basis, _io.DEFAULT_MAX_INDEX)
    ps = _io._pairs(pairs, len(ds), _io.DEFAULT_MAX_INDEX)
    _hash(target_stack_sha256, "target_stack_sha256")
    _hash(source_sha256, "source_sha256")
    for value, label in ((effect_id, "effect_id"), (model, "model"), (grid_id, "grid_id")):
        _io._text(value, label)
    a, mask = _observations(values_m, valid, 3)
    mask = _mask(valid, a.shape)
    count = len(ds) if domain == "epoch" else len(ps)
    if a.shape[0] != count or min(a.shape[1:]) < 1:
        _fail("CORRECTION_SHAPE_INVALID", "field dimensions must match epochs/pairs and a nonempty spatial grid")
    _io.validate_shape_limits(a.shape, max_logical_bytes=max_output_bytes, bytes_per_value=17 if variance_m2 is not None else 9)
    ref = None if spatial_reference_pixel is None else _pixel(spatial_reference_pixel, a.shape[1:])
    if ref is not None and np.any(mask[:, ref[0], ref[1]] & (a[:, ref[0], ref[1]] != 0)):
        _fail("CORRECTION_REFERENCE_NONZERO", "an already referenced field must be zero at its declared anchor")
    if temporal_reference_epoch is not None:
        if domain != "epoch" or temporal_reference_epoch not in ds:
            _fail("CORRECTION_TEMPORAL_REFERENCE", "a temporal reference must name an epoch in an epoch-domain field")
        ir = ds.index(temporal_reference_epoch)
        if np.any(mask[ir] & (a[ir] != 0)):
            _fail("CORRECTION_REFERENCE_NONZERO", "a temporally referenced field must be zero at its reference epoch")
        if uncertainty == "independent_external_variance":
            _fail("CORRECTION_TEMPORAL_COVARIANCE_REQUIRED", "temporally referenced epoch errors require complete covariance, not independent variances")
    variance = None
    if uncertainty == "independent_external_variance":
        if variance_m2 is None:
            _fail("CORRECTION_VARIANCE_REQUIRED", "external uncertainty requires actual supplied variances")
        variance = _array(variance_m2, "variance_m2", 3)
        if variance.shape != a.shape or np.any(variance < 0):
            _fail("CORRECTION_VARIANCE_INVALID", "variance must match every field sample and be nonnegative")
        if ref is not None and np.any(variance[:, ref[0], ref[1]] != 0):
            _fail("CORRECTION_REFERENCE_VARIANCE", "the already referenced anchor has identically zero variance")
    elif variance_m2 is not None:
        _fail("CORRECTION_UNCERTAINTY_CONFLICT", "variance requires a declared independent external error model")
    extra, encoded = _io._metadata({} if provenance is None else provenance)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".correction-", suffix=".h5", dir=target.parent)
    os.close(fd)
    temporary = Path(temporary)
    try:
        with _io._h5py().File(temporary, "w") as out:
            out.attrs.update(SCHEMA_VERSION=CORRECTION_SCHEMA, UNIT="m", LOS_POSITIVE="toward_satellite",
                PAIR_CONVENTION="secondary-minus-first", VALUE_ROLE="contamination_to_subtract",
                DOMAIN=domain, TIME_BASIS=time_basis, TARGET_STACK_SHA256=target_stack_sha256,
                SOURCE_SHA256=source_sha256, KIND=kind, EFFECT_ID=effect_id, MODEL=model,
                GRID_ID=grid_id, UNCERTAINTY=uncertainty, PROVENANCE_JSON=encoded,
                SPATIAL_REFERENCE_APPLIED=int(ref is not None),
                TEMPORAL_REFERENCE_APPLIED=int(temporal_reference_epoch is not None))
            if ref is not None:
                out.attrs.update(REF_Y=ref[0], REF_X=ref[1])
            if temporal_reference_epoch is not None:
                out.attrs["REF_EPOCH"] = temporal_reference_epoch
            out.create_dataset("dates", data=np.asarray(ds, dtype="S40"))
            out.create_dataset("pairs", data=ps)
            out.create_dataset("correction", data=a, compression="gzip", shuffle=True)
            out.create_dataset("valid", data=mask, compression="gzip", shuffle=True)
            if variance is not None:
                out.create_dataset("variance", data=variance, compression="gzip", shuffle=True)
            out.flush()
        if temporary.stat().st_size > max_output_bytes:
            _fail("CORRECTION_OUTPUT_BYTE_LIMIT", "correction file exceeds its output budget")
        with temporary.open("r+b") as stream:
            os.fsync(stream.fileno())
        os.link(temporary, target)
    except FileExistsError as exc:
        raise CorrectionError("OUTPUT_EXISTS", "correction output was concurrently created") from exc
    finally:
        temporary.unlink(missing_ok=True)
    return target


class CorrectionReader(_io.StackReader):
    """Windowed correction reader bound to the exact target file and network."""

    def __init__(self, path, *, dates, pairs, shape, target_stack_sha256, grid_id,
                 max_input_bytes=1024**4, max_tile_bytes=128 * 1024**2,
                 max_covariance_bytes=256 * 1024**2):
        super().__init__(path, max_input_bytes=max_input_bytes, max_tile_bytes=max_tile_bytes,
                         max_covariance_bytes=max_covariance_bytes)
        self._expected_dates = tuple(dates)
        self._expected_pairs = _io._pairs(pairs, len(self._expected_dates), self.max_ifgrams)
        correction_grid_id(target_stack_sha256, shape)
        if shape[0] != len(self._expected_pairs):
            _fail("CORRECTION_SHAPE_INVALID", "target shape does not match its pair count")
        self.shape = tuple(shape)
        self.target_stack_sha256 = _hash(target_stack_sha256, "target_stack_sha256")
        self.grid_id = _io._text(grid_id, "grid_id")

    def _attr(self, name, required=False):
        if name == "PROVENANCE_JSON" and name in self._file.attrs:
            if self._file.attrs.get_id(name).shape != ():
                _fail("CORRECTION_PROVENANCE_INVALID", "provenance must be scalar JSON text")
            return _io._text(self._file.attrs[name], name, _io.MAX_METADATA_BYTES)
        return super()._attr(name, required)

    def _open_header(self):
        for key, expected in (("SCHEMA_VERSION", CORRECTION_SCHEMA), ("UNIT", "m"),
                ("LOS_POSITIVE", "toward_satellite"), ("PAIR_CONVENTION", "secondary-minus-first"),
                ("VALUE_ROLE", "contamination_to_subtract"), ("TARGET_STACK_SHA256", self.target_stack_sha256),
                ("GRID_ID", self.grid_id)):
            if self._attr(key, required=True) != expected:
                _fail("CORRECTION_BINDING_MISMATCH", f"correction {key} does not match the required target contract")
        self.domain = self._attr("DOMAIN", required=True)
        self.kind = self._attr("KIND", required=True)
        self.effect_id = self._attr("EFFECT_ID", required=True)
        self.model = self._attr("MODEL", required=True)
        self.uncertainty = self._attr("UNCERTAINTY", required=True)
        self.source_sha256 = _hash(self._attr("SOURCE_SHA256", required=True), "source_sha256")
        if self.domain not in ("epoch", "ifgram") or self.kind not in KINDS or self.uncertainty not in UNCERTAINTIES:
            _fail("CORRECTION_CONTRACT_INVALID", "unsupported correction domain, kind or uncertainty")
        self.time_basis = self._attr("TIME_BASIS", required=True)
        dates_ds = self._dataset("dates", kinds="S", dimensions=1)
        pairs_ds = self._dataset("pairs", kinds="iu", dimensions=2)
        _io.validate_header_limits(len(dates_ds), len(pairs_ds), max_header_bytes=self.max_header_bytes)
        self.dates = _io._dates(dates_ds[:].tolist(), self.time_basis, self.max_epochs)
        self.pairs = _io._pairs(pairs_ds[:], len(self.dates), self.max_ifgrams)
        if self.dates != self._expected_dates or not np.array_equal(self.pairs, self._expected_pairs):
            _fail("CORRECTION_EPOCH_MISMATCH", "correction epochs and pairs must exactly match the requested stack")
        self._values = self._dataset("correction", dimensions=3)
        self._valid = self._dataset("valid", kinds="b", dimensions=3)
        count = len(self.dates) if self.domain == "epoch" else self.shape[0]
        required_shape = (count, *self.shape[1:])
        if self._values.shape != required_shape or self._valid.shape != required_shape:
            _fail("CORRECTION_SHAPE_INVALID", "correction field/mask must match the target spatial grid and domain")
        self._variance = self._dataset("variance", required=False, dimensions=3)
        if self.uncertainty == "independent_external_variance":
            if self._variance is None or self._variance.shape != required_shape:
                _fail("CORRECTION_VARIANCE_REQUIRED", "external error model requires matching supplied variances")
        elif self._variance is not None:
            _fail("CORRECTION_UNCERTAINTY_CONFLICT", "unexpected variance for this uncertainty declaration")
        flag = self._attr("SPATIAL_REFERENCE_APPLIED", required=True)
        if type(flag) is not int or flag not in (0, 1):
            _fail("CORRECTION_REFERENCE_INVALID", "spatial referencing must be explicitly zero or one")
        self.spatial_reference_pixel = (_pixel((self._attr("REF_Y", True), self._attr("REF_X", True)), self.shape[1:])
                                        if flag else None)
        if not flag and ("REF_Y" in self._file.attrs or "REF_X" in self._file.attrs):
            _fail("CORRECTION_REFERENCE_INVALID", "raw fields cannot declare an applied spatial reference")
        temporal_flag = self._attr("TEMPORAL_REFERENCE_APPLIED", required=True)
        if type(temporal_flag) is not int or temporal_flag not in (0, 1):
            _fail("CORRECTION_TEMPORAL_REFERENCE", "temporal referencing must be explicitly zero or one")
        self.temporal_reference_epoch = self._attr("REF_EPOCH", required=True) if temporal_flag else None
        if temporal_flag and (self.domain != "epoch" or self.temporal_reference_epoch not in self.dates):
            _fail("CORRECTION_TEMPORAL_REFERENCE", "temporal reference must be a declared field epoch")
        if not temporal_flag and "REF_EPOCH" in self._file.attrs:
            _fail("CORRECTION_TEMPORAL_REFERENCE", "raw epoch fields cannot claim an applied temporal reference")
        if temporal_flag and self.uncertainty == "independent_external_variance":
            _fail("CORRECTION_TEMPORAL_COVARIANCE_REQUIRED", "temporally referenced epoch errors are correlated and require complete covariance")
        try:
            self.provenance, _ = _io._metadata(json.loads(self._attr("PROVENANCE_JSON", True)))
        except (ValueError, TypeError) as exc:
            raise CorrectionError("CORRECTION_PROVENANCE_INVALID", "provenance must be finite bounded JSON") from exc
        self.correction_id = _file_hash(self.path)
        self.metadata = dict(schema=CORRECTION_SCHEMA, domain=self.domain, kind=self.kind,
            effect_id=self.effect_id, correction_id=self.correction_id,
            uncertainty=self.uncertainty, source_sha256=self.source_sha256,
            model=self.model, target_stack_sha256=self.target_stack_sha256,
            grid_id=self.grid_id, spatial_reference_pixel=self.spatial_reference_pixel,
            temporal_reference_epoch=self.temporal_reference_epoch,
            covariance_scope="per_pixel_full_ifg; cross_pixel_reference_dependence_not_represented",
            uncertainty_assumption=("independent_of_observations_and_other_correction_fields; stored_samples_independent_before_declared_referencing"
                if self.uncertainty == "independent_external_variance" else "no_total_error_covariance_supplied"),
            provenance=self.provenance)
        self.estimated_bytes_per_pixel = count * 40 + self.shape[0] * 24
        if self._variance is not None:
            self.estimated_bytes_per_pixel += self.shape[0] ** 2 * 8

    def read_tile(self, y0, y1, reference_pixel):
        return self.read_window(y0, y1, 0, self.shape[2], reference_pixel)

    def read_window(self, y0, y1, x0, x1, reference_pixel):
        if self._file is None:
            _fail("READER_CLOSED", "correction reader must be open")
        if (any(type(x) is not int for x in (y0, y1, x0, x1))
                or not 0 <= y0 < y1 <= self.shape[1] or not 0 <= x0 < x1 <= self.shape[2]):
            _fail("CORRECTION_WINDOW_INVALID", "window bounds must be in the target grid")
        ref = _pixel(reference_pixel, self.shape[1:])
        if self.spatial_reference_pixel is not None and ref != self.spatial_reference_pixel:
            _fail("CORRECTION_REFERENCE_MISMATCH", "already referenced corrections cannot silently change reference")
        pixels = (y1 - y0) * (x1 - x0)
        if pixels * self.estimated_bytes_per_pixel > self.max_tile_bytes:
            _fail("CORRECTION_TILE_BYTE_LIMIT", "correction window exceeds its memory budget; request a smaller 2D window")
        if self._variance is not None and pixels * self.shape[0] ** 2 * 8 > self.max_covariance_bytes:
            _fail("CORRECTION_COVARIANCE_BYTE_LIMIT", "full propagated covariance exceeds its declared allocation budget")
        for dataset in (self._values, self._valid, self._variance):
            if dataset is not None and dataset.chunks is not None and math.prod(dataset.chunks) * dataset.dtype.itemsize > self.max_tile_bytes:
                _fail("CORRECTION_CHUNK_BYTE_LIMIT", "one decompressed HDF5 chunk exceeds the declared window memory budget")
        self._unchanged()
        key = np.s_[:, y0:y1, x0:x1]
        values, valid = _observations(self._values[key], self._valid[key], 3)
        if self.temporal_reference_epoch is not None:
            ir = self.dates.index(self.temporal_reference_epoch)
            if np.any(valid[ir] & (values[ir] != 0)):
                _fail("CORRECTION_REFERENCE_NONZERO", "field is nonzero at its declared temporal reference")
        anchor, anchor_valid = _observations(self._values[:, ref[0], ref[1]], self._valid[:, ref[0], ref[1]], 1)
        valid &= anchor_valid[:, None, None]
        already = self.spatial_reference_pixel is not None
        if already and np.any(anchor_valid & (anchor != 0)):
            _fail("CORRECTION_REFERENCE_NONZERO", "declared referenced field has a nonzero anchor")
        with np.errstate(over="raise", invalid="ignore"):
            try:
                contrasted = values if already else values - anchor[:, None, None]
                if self.domain == "epoch":
                    correction = contrasted[self.pairs[:, 1]] - contrasted[self.pairs[:, 0]]
                    result_valid = valid[self.pairs[:, 1]] & valid[self.pairs[:, 0]]
                else:
                    correction, result_valid = contrasted, valid
            except FloatingPointError as exc:
                raise CorrectionError("CORRECTION_NUMERIC_RANGE", "correction contrast exceeds float64 range") from exc
        if np.any(result_valid & ~np.isfinite(correction)):
            _fail("CORRECTION_NUMERIC_RANGE", "valid contrasted corrections must be finite")
        correction[~result_valid] = np.nan
        covariance = None
        if self._variance is not None:
            var = _array(self._variance[key], "correction variance", 3)
            anchor_var = _array(self._variance[:, ref[0], ref[1]], "reference variance", 1)
            if np.any(var < 0) or np.any(anchor_var < 0):
                _fail("CORRECTION_VARIANCE_INVALID", "variances must be nonnegative")
            if already and np.any(anchor_var != 0):
                _fail("CORRECTION_REFERENCE_VARIANCE", "referenced anchor variance must be zero")
            try:
                with np.errstate(over="raise", invalid="raise"):
                    contrast_var = var if already else var + anchor_var[:, None, None]
                    if y0 <= ref[0] < y1 and x0 <= ref[1] < x1:
                        contrast_var[:, ref[0] - y0, ref[1] - x0] = 0.0
                    covariance = np.zeros((y1 - y0, x1 - x0, self.shape[0], self.shape[0]), dtype=np.float64)
                    if self.domain == "epoch":
                        # Each shared epoch generates the signed off-diagonal
                        # covariance of all incident edges. No dense N x M design.
                        for epoch in range(len(self.dates)):
                            edges = np.flatnonzero(np.any(self.pairs == epoch, axis=1))
                            signs = np.where(self.pairs[edges, 1] == epoch, 1.0, -1.0)
                            for k, i in enumerate(edges):
                                for l, j in enumerate(edges):
                                    covariance[:, :, i, j] += signs[k] * signs[l] * contrast_var[epoch]
                    else:
                        ii = np.arange(self.shape[0])
                        covariance[:, :, ii, ii] = np.moveaxis(contrast_var, 0, -1)
            except FloatingPointError as exc:
                raise CorrectionError("CORRECTION_NUMERIC_RANGE", "propagated covariance exceeds float64 range") from exc
            covariance = _io._readonly(covariance)
        self._unchanged()
        return dict(correction_ifg_m=_io._readonly(correction), valid=_io._readonly(result_valid),
                    correction_id=self.correction_id, effect_id=self.effect_id, kind=self.kind,
                    uncertainty=self.uncertainty, covariance_m2=covariance,
                    covariance_scope="per_pixel_full_ifg; cross_pixel_reference_dependence_not_represented",
                    source_sha256=self.source_sha256, model=self.model,
                    reference_pixel=ref, window=(y0, y1, x0, x1))


def validate_correction_effects(corrections):
    """Reject overlapping physical model families in one requested application.

    Troposphere IDs ``troposphere-dry`` and ``troposphere-wet`` are disjoint.
    Any other troposphere ID denotes a combined/unspecified delay and overlaps
    both. Other known model families may occur once. For external_los the caller
    must supply distinct, physically disjoint effect IDs; no identity is inferred.
    """
    used_ids, families = set(), {}
    for item in corrections:
        if isinstance(item, Mapping):
            kind, effect = item.get("kind"), item.get("effect_id")
        elif isinstance(item, CorrectionReader):
            kind, effect = item.kind, item.effect_id
        else:
            _fail("CORRECTION_TILE_INVALID", "correction effects require reader metadata or a tile mapping")
        if not isinstance(kind,str) or kind not in KINDS:
            _fail("CORRECTION_CONTRACT_INVALID", "a known correction kind is required")
        effect = _io._text(effect, "effect_id")
        if effect in used_ids:
            _fail("CORRECTION_ALREADY_APPLIED", "the same declared physical effect occurs twice")
        used_ids.add(effect)
        if kind == "external_los":
            continue
        components = ({"dry"} if effect == "troposphere-dry" else {"wet"} if effect == "troposphere-wet" else {"dry","wet"}) if kind == "troposphere" else {kind}
        previous = families.setdefault(kind, set())
        if previous & components:
            _fail("CORRECTION_EFFECT_OVERLAP", "correction models overlap the same physical effect even though their IDs differ")
        previous.update(components)


def apply_corrections_tile(values_m, valid, corrections, *, applied_ids):
    """Subtract bound fields once; return (values, mask, id-to-effect ledger).

    Each independent spatial window starts with the input product's ledger, not
    the ledger returned for a different window. Persist the returned ledger in
    the product manifest. Formal uncertainty aggregation is deliberately left
    to the caller, which must account for unknown and same-data model error.
    """
    values, mask = _observations(values_m, valid, 3)
    corrections = list(corrections)
    validate_correction_effects(corrections)
    if not isinstance(applied_ids, Mapping):
        _fail("CORRECTION_LEDGER_REQUIRED", "applied_ids must explicitly map prior correction hashes to effect IDs")
    ledger = dict(applied_ids)
    for digest, effect in ledger.items():
        _hash(digest, "applied correction")
        _io._text(effect, "applied effect")
    if len(set(ledger.values())) != len(ledger):
        _fail("CORRECTION_DUPLICATE_EFFECT", "input ledger already contains duplicate effects")
    reference = window = None
    for item in corrections:
        if not isinstance(item, Mapping):
            _fail("CORRECTION_TILE_INVALID", "each correction must be a reader tile mapping")
        digest = _hash(item.get("correction_id"), "correction_id")
        effect = _io._text(item.get("effect_id"), "effect_id")
        if digest in ledger or effect in ledger.values():
            _fail("CORRECTION_ALREADY_APPLIED", "a correction or physical effect cannot be applied twice")
        if reference is not None and (reference != item.get("reference_pixel") or window != item.get("window")):
            _fail("CORRECTION_TILE_MISMATCH", "combined corrections must use the same reference and window")
        reference, window = item.get("reference_pixel"), item.get("window")
        field, selected = _observations(item.get("correction_ifg_m"), item.get("valid"), 3)
        if field.shape != values.shape:
            _fail("CORRECTION_SHAPE_INVALID", "correction tile shape must match observations")
        mask &= selected
        try:
            with np.errstate(over="raise", invalid="ignore"):
                values -= field
        except FloatingPointError as exc:
            raise CorrectionError("CORRECTION_NUMERIC_RANGE", "corrected observations exceed float64 range") from exc
        ledger[digest] = effect
    if np.any(mask & ~np.isfinite(values)):
        _fail("CORRECTION_NUMERIC_RANGE", "valid corrected observations must remain finite")
    values[~mask] = np.nan
    return _io._readonly(values), _io._readonly(mask), ledger


@dataclass(frozen=True)
class ModeledCorrection:
    values_m: np.ndarray
    valid: np.ndarray
    variance_m2: np.ndarray | None
    diagnostics: dict


@_numeric_contract
def zenith_delay_to_los(zenith_delay_m, incidence_rad, *, valid, variance_m2=None):
    """Map supplied excess one-way zenith path delay to toward-LOS contamination.

    This is the straight-ray secant mapping, not an ERA5 download or weather
    profile integration. Incidence is measured from local vertical, in radians.
    Weather/geometry interpolation and their uncertainty remain caller inputs.
    """
    z, mask = _observations(zenith_delay_m, valid)
    inc = _array(incidence_rad, "incidence_rad")
    try:
        inc = np.broadcast_to(inc, z.shape)
    except ValueError as exc:
        raise CorrectionError("CORRECTION_GEOMETRY_INVALID", "incidence must broadcast to the delay grid") from exc
    if np.any(mask & ((z < 0) | (inc < 0) | (inc >= np.pi / 2))):
        _fail("CORRECTION_GEOMETRY_INVALID", "absolute zenith delay must be nonnegative and incidence in [0, pi/2)")
    try:
        with np.errstate(over="raise", divide="raise", invalid="ignore"):
            mapped = np.array(-z / np.cos(inc))
            variance = None
            if variance_m2 is not None:
                var = _array(variance_m2, "zenith variance")
                if var.shape != z.shape or np.any(var < 0):
                    _fail("CORRECTION_VARIANCE_INVALID", "zenith variance must match the field and be nonnegative")
                variance = var / np.cos(inc) ** 2
    except FloatingPointError as exc:
        raise CorrectionError("CORRECTION_NUMERIC_RANGE", "secant mapping exceeds float64 range") from exc
    mapped[~mask] = np.nan
    if variance is not None and not np.isfinite(variance).all():
        _fail("CORRECTION_NUMERIC_RANGE", "mapped uncertainty must remain finite")
    return ModeledCorrection(_io._readonly(mapped), _io._readonly(mask),
        None if variance is None else _io._readonly(variance),
        dict(model="one_way_zenith_delay_secant_mapping", unit="m", los_positive="toward_satellite",
             geometry_uncertainty="not_propagated", weather_field_generated=False))


@_numeric_contract
def split_spectrum_ionosphere(low_phase_rad, high_phase_rad, *, low_frequency_hz,
                              high_frequency_hz, center_frequency_hz, valid,
                              phase_convention, ambiguity_status, max_amplification,
                              phase_covariance_rad2=None):
    """Separate a/frequency dispersive phase using two actual unwrapped bands.

    Fits phi(f)=a*f+b/f exactly. Subband cycles and common datum must already be
    resolved; this function does not unwrap or filter noisy split-band imagery.
    A supplied 2x2 covariance (shared or per pixel) retains cross-band correlation.
    Errors are derived from the SAR observations, not independent external noise.
    """
    lo, mask = _observations(low_phase_rad, valid)
    hi, high_mask = _observations(high_phase_rad, valid)
    if hi.shape != lo.shape:
        _fail("CORRECTION_SHAPE_INVALID", "subband phase arrays must share one grid")
    if phase_convention != "isce-reference-times-conjugate-secondary":
        _fail("CORRECTION_PHASE_CONVENTION", "explicit ISCE reference-times-conjugate-secondary phase is required")
    if ambiguity_status != "common_unwrapped_cycles_verified":
        _fail("CORRECTION_IONO_AMBIGUITY", "split-band unwrapped cycles and common datum must be resolved externally")
    fl = _number(low_frequency_hz, "low_frequency_hz", positive=True)
    fh = _number(high_frequency_hz, "high_frequency_hz", positive=True)
    f0 = _number(center_frequency_hz, "center_frequency_hz", positive=True)
    limit = _number(max_amplification, "max_amplification", positive=True)
    if not fl < f0 < fh:
        _fail("CORRECTION_FREQUENCY_INVALID", "frequencies must satisfy f_low < f_center < f_high")
    rl, rh = fl / f0, fh / f0
    den = (rh - rl) * (rh + rl)
    coefficients = np.array((rl * rh * rh / den, -rl * rh * rl / den))
    amplification = float(np.linalg.norm(coefficients))
    if not math.isfinite(amplification) or amplification > limit:
        _fail("CORRECTION_IONO_ILL_CONDITIONED", "split-spectrum noise amplification exceeds the declared limit")
    factor = -_C / (4 * np.pi * f0)
    try:
        with np.errstate(over="raise", invalid="ignore"):
            values = np.array(factor * (coefficients[0] * lo + coefficients[1] * hi))
            variance = None
            if phase_covariance_rad2 is not None:
                c = _array(phase_covariance_rad2, "subband covariance")
                if c.shape not in ((2, 2), (*lo.shape, 2, 2)):
                    _fail("CORRECTION_COVARIANCE_INVALID", "subband covariance must be 2x2 or one matrix per sample")
                scale = np.max(np.abs(c), axis=(-2, -1), keepdims=True)
                norm = c / np.where(scale > 0, scale, 1)
                if np.any(np.abs(norm - np.swapaxes(norm, -1, -2)) > 1e-12) or np.any(np.linalg.eigvalsh(norm) < -1e-12):
                    _fail("CORRECTION_COVARIANCE_INVALID", "subband covariance must be symmetric positive semidefinite")
                variance = np.einsum("i,...ij,j->...", coefficients * factor, c, coefficients * factor)
                variance = np.broadcast_to(variance, lo.shape).copy()
                variance = np.maximum(variance, 0)
    except (FloatingPointError, np.linalg.LinAlgError) as exc:
        raise CorrectionError("CORRECTION_NUMERIC_RANGE", "split-spectrum calculation exceeds stable float64 range") from exc
    if np.any(mask & ~np.isfinite(values)):
        _fail("CORRECTION_NUMERIC_RANGE", "valid ionosphere corrections must be finite")
    if variance is not None and not np.isfinite(variance).all():
        _fail("CORRECTION_NUMERIC_RANGE", "split-band uncertainty exceeds float64 range")
    values[~mask] = np.nan
    return ModeledCorrection(_io._readonly(values), _io._readonly(mask),
        None if variance is None else _io._readonly(variance),
        dict(model="two_frequency_dispersive_phase", uncertainty="estimated_from_observations",
             phase_coefficients=coefficients.tolist(), noise_amplification=amplification,
             phase_to_toward_los_m_per_rad=factor, ambiguity_status=ambiguity_status))


def _linear_fit(y, design, covariance, max_condition):
    """Scaled SVD GLS, returning the estimator as well as conditional covariance."""
    limit = _number(max_condition, "max_condition", positive=True)
    if limit <= 1:
        _fail("CORRECTION_CONDITION_INVALID", "max_condition must exceed one")
    n, k = design.shape
    if not k or n < k:
        _fail("CORRECTION_FIT_UNDERDETERMINED", "there are fewer observations than model coefficients")
    if n * k * 8 * 8 > 256 * 1024**2:
        _fail("CORRECTION_FIT_BYTE_LIMIT", "bounded correction fit exceeds its dense covariance/operator budget")
    c = None
    if covariance is not None:
        try:
            raw_shape = np.shape(covariance)
        except (ValueError, TypeError) as exc:
            raise CorrectionError("CORRECTION_COVARIANCE_INVALID", "observation covariance must be a rectangular array") from exc
        if raw_shape == (n, n) and (n * n * 12 + n * k * 8) * 8 > 256 * 1024**2:
            _fail("CORRECTION_FIT_BYTE_LIMIT", "dense covariance validation and GLS factors exceed the aggregate working-memory budget")
        source = _array(covariance, "observation covariance")
        if source.shape == (n,):
            if np.any(source <= 0):
                _fail("CORRECTION_COVARIANCE_INVALID", "provided observation variances must be positive")
            c = source
            lower = np.sqrt(source)
            white = design / lower[:, None]
            wy = y / lower
        else:
            c = _io._covariance(source, n)
            scale = float(np.max(np.diag(c)))
            lower = np.linalg.cholesky(c / scale) * math.sqrt(scale)
            white = np.linalg.solve(lower, design)
            wy = np.linalg.solve(lower, y)
    else:
        white, wy = design, y
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            scales = np.linalg.norm(white, axis=0)
            if np.any(~np.isfinite(scales)) or np.any(scales == 0):
                _fail("CORRECTION_FIT_RANK_DEFICIENT", "a model column has no information")
            normalized = white / scales
            u, s, vt = np.linalg.svd(normalized, full_matrices=False)
            tol = max(normalized.shape) * np.finfo(float).eps * s[0]
            rank = int(np.count_nonzero(s > tol))
            condition = float(s[0] / s[-1]) if rank == k else math.inf
            if rank != k:
                _fail("CORRECTION_FIT_RANK_DEFICIENT", "correction and deformation model cannot be separated")
            if condition > limit:
                _fail("CORRECTION_FIT_ILL_CONDITIONED", "model condition exceeds the caller's declared limit")
            inverse = (vt.T / s) @ u.T / scales[:, None]
            coefficients = inverse @ wy
            operator = inverse if c is None else (inverse / lower if c.ndim == 1 else np.linalg.solve(lower.T, inverse.T).T)
            parameter_covariance = None if c is None else ((operator * c) @ operator.T if c.ndim == 1 else operator @ c @ operator.T)
            residual = y - design @ coefficients
            rms = float(np.linalg.norm(residual) / math.sqrt(n))
            if not np.isfinite(coefficients).all() or not np.isfinite(operator).all() or not math.isfinite(rms):
                _fail("CORRECTION_NUMERIC_RANGE", "fit exceeds stable floating-point range")
            if parameter_covariance is not None and not np.isfinite(parameter_covariance).all():
                _fail("CORRECTION_NUMERIC_RANGE", "parameter covariance exceeds float64 range")
    except (FloatingPointError, np.linalg.LinAlgError) as exc:
        raise CorrectionError("CORRECTION_NUMERIC_RANGE", "correction model cannot be solved stably") from exc
    return coefficients, operator, parameter_covariance, c, dict(rank=rank, dof=n-k, condition=condition, residual_rms_m=rms)


@dataclass(frozen=True)
class FittedCorrection:
    correction_m: np.ndarray
    corrected_m: np.ndarray
    valid: np.ndarray
    coefficients: np.ndarray
    parameter_covariance: np.ndarray | None
    corrected_covariance_m2: np.ndarray | None
    diagnostics: dict


@_numeric_contract
def estimate_dem_error_ifgrams(observations_m, pairs, perpendicular_baseline_m,
                               slant_range_m, incidence_rad, deformation_design,
                               *, baseline_convention, valid=None, covariance_m2=None,
                               max_condition=1e8):
    """Jointly estimate DEM height error and declared epoch deformation basis.

    Baselines and deformation_design are per epoch; the exact forward pair
    differences form the model. The supplied baseline convention explicitly
    asserts g=B_perp/(range*sin(incidence)) in toward-LOS metres per height metre.
    A time-correlated baseline that cannot be separated from the chosen
    deformation basis fails. Only the DEM term is removed.

    Known observation covariance is propagated through (I-g*L_dem) C (I-g*L_dem)^T,
    including the dependence between estimated correction and observations.
    This is conditional on the declared geometry and deformation model.
    This corrected covariance is positive semidefinite and usually singular.
    It cannot be supplied to a positive-definite-only inversion by dropping its
    off-diagonal entries or adding numerical noise. The correction stack marks
    this model as estimated_from_observations and withholds formal total error.
    """
    if baseline_convention != "g_equals_positive_bperp_over_range_sin_incidence":
        _fail("CORRECTION_BASELINE_CONVENTION", "explicit toward-LOS perpendicular-baseline sign is required")
    y, mask = _observations(observations_m, valid, 1)
    baseline = _array(perpendicular_baseline_m, "perpendicular baseline", 1)
    ps = _io._pairs(pairs, len(baseline), _io.DEFAULT_MAX_INDEX)
    if len(ps) != len(y):
        _fail("CORRECTION_SHAPE_INVALID", "observation and pair counts differ")
    r = _number(slant_range_m, "slant_range_m", positive=True)
    theta = _number(incidence_rad, "incidence_rad", positive=True)
    if theta >= np.pi / 2:
        _fail("CORRECTION_GEOMETRY_INVALID", "DEM incidence must be between zero and pi/2 radians")
    deform = _array(deformation_design, "epoch deformation design", 2)
    if deform.shape[0] != len(baseline) or deform.shape[1] < 1:
        _fail("CORRECTION_SHAPE_INVALID", "an explicit epoch deformation basis is required")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            g_epoch = baseline / r / math.sin(theta)
            g = g_epoch[ps[:, 1]] - g_epoch[ps[:, 0]]
            time_design = deform[ps[:, 1]] - deform[ps[:, 0]]
            design = np.column_stack((g, time_design))
    except FloatingPointError as exc:
        raise CorrectionError("CORRECTION_NUMERIC_RANGE", "DEM geometry exceeds float64 range") from exc
    if not np.isfinite(design).all():
        _fail("CORRECTION_NUMERIC_RANGE", "DEM design must be finite")
    selected_cov = None
    if covariance_m2 is not None:
        # Preflight *before* array conversion or Cholesky. C, its validation
        # copies, factors, estimator, residual transform and output coexist.
        if len(y) ** 2 * 8 * 16 > 256 * 1024**2:
            _fail("CORRECTION_FIT_BYTE_LIMIT", "DEM fit and output covariance exceed the aggregate working-memory budget")
        c = _array(covariance_m2, "full observation covariance")
        if c.shape == (len(y),):
            if np.any(c <= 0):
                _fail("CORRECTION_COVARIANCE_INVALID", "all supplied variances must be positive")
            selected_cov = c[mask]
        else:
            c = _io._covariance(c, len(y))
            selected_cov = c[np.ix_(mask, mask)]
    coeff, operator, pcov, c, diagnostics = _linear_fit(y[mask], design[mask], selected_cov, max_condition)
    with np.errstate(over="raise", invalid="raise"):
        correction = g * coeff[0]
        corrected = y - correction
        ccov = None
        if c is not None:
            transform = np.eye(mask.sum()) - np.outer(g[mask], operator[0])
            used_cov = (transform * c) @ transform.T if c.ndim == 1 else transform @ c @ transform.T
            ccov = np.full((len(y), len(y)), np.nan)
            ccov[np.ix_(mask, mask)] = used_cov
    corrected[~mask] = np.nan
    if (not np.isfinite(correction).all() or np.any(mask & ~np.isfinite(corrected))
            or ccov is not None and not np.isfinite(ccov[np.ix_(mask,mask)]).all()):
        _fail("CORRECTION_NUMERIC_RANGE", "DEM correction or covariance exceeds float64 range")
    diagnostics.update(model="joint_baseline_and_declared_deformation", dem_error_m=float(coeff[0]),
        uncertainty="estimated_from_observations", covariance_scope="conditional_on_fixed_geometry_and_declared_deformation_model",
        reference_height_error_constraint="zero_by_model_datum_not_observed_truth",
        baseline_correlated_deformation_can_bias_estimate=True, scientific_validation=False)
    return FittedCorrection(_io._readonly(correction), _io._readonly(corrected), _io._readonly(mask),
        _io._readonly(coeff), None if pcov is None else _io._readonly(pcov),
        None if ccov is None else _io._readonly(ccov), diagnostics)


@_numeric_contract
def estimate_orbital_ramp(displacement_m, x_m, y_m, *, stable_mask,
                          stable_mask_source_sha256, reference_pixel, order=1,
                          valid=None, control_covariance_m2=None, max_condition=1e8):
    """Fit a plane/quadratic on a predeclared stable mask, preserving the anchor.

    Coordinates are explicit physical metre coordinates on the same grid.
    A low residual does not establish that a mask is stable or that a ramp is
    orbital. Long wavelength deformation on that mask can be removed too.
    Returned parameter covariance uses actual supplied control covariance;
    covariance of corrected pixels is not manufactured from it.
    """
    _hash(stable_mask_source_sha256, "stable_mask_source_sha256")
    if type(order) is not int or order not in (1, 2):
        _fail("CORRECTION_RAMP_ORDER", "ramp order must be one or two")
    z, mask = _observations(displacement_m, valid, 2)
    x, y = _array(x_m, "x_m", 2), _array(y_m, "y_m", 2)
    if x.shape != z.shape or y.shape != z.shape:
        _fail("CORRECTION_SHAPE_INVALID", "ramp coordinates must match the image grid")
    controls = _mask(stable_mask, z.shape, "stable_mask") & mask
    ref = _pixel(reference_pixel, z.shape)
    if not mask[ref] or not controls[ref]:
        _fail("CORRECTION_RAMP_REFERENCE", "reference must be valid and included in the predeclared stable mask")
    xx, yy = x - x[ref], y - y[ref]
    sx, sy = float(np.max(np.abs(xx[controls]))), float(np.max(np.abs(yy[controls])))
    if not sx or not sy or not math.isfinite(sx) or not math.isfinite(sy):
        _fail("CORRECTION_FIT_RANK_DEFICIENT", "stable controls must span both coordinate axes")
    xx, yy = xx / sx, yy / sy
    columns = [np.ones(z.shape), xx, yy]
    if order == 2:
        columns += [xx * yy, xx * xx, yy * yy]
    design = np.stack(columns, axis=-1)
    if np.count_nonzero(controls) <= len(columns):
        _fail("CORRECTION_RAMP_CONTROLS", "stable controls must provide at least one residual degree of freedom")
    coeff, operator, pcov, c, diagnostics = _linear_fit(z[controls], design[controls], control_covariance_m2, max_condition)
    with np.errstate(over="raise", invalid="raise"):
        # The constant is intentionally cancelled to preserve the LOS datum.
        correction = (design - design[ref]) @ coeff
        corrected = z - correction
    corrected[~mask] = np.nan
    if not np.isfinite(correction).all() or np.any(mask & ~np.isfinite(corrected)):
        _fail("CORRECTION_NUMERIC_RANGE", "spatial ramp correction exceeds float64 range")
    diagnostics.update(model="stable_mask_spatial_polynomial", order=order,
        coordinate_scale_m=[sx, sy], reference_pixel=list(ref), stable_mask_source_sha256=stable_mask_source_sha256,
        control_count=int(controls.sum()), uncertainty="estimated_from_observations",
        corrected_observation_covariance="not_propagated", physical_orbit_error_identified=False,
        scientific_validation=False)
    return FittedCorrection(_io._readonly(correction), _io._readonly(corrected), _io._readonly(mask),
        _io._readonly(coeff), None if pcov is None else _io._readonly(pcov), None, diagnostics)


@_numeric_contract
def solid_earth_tide_los(utc_instants, longitude_deg, latitude_deg, height_m, los_enu,
                         *, tt_minus_ut1_seconds, ut1_minus_utc_seconds, time_source_sha256, tide_system,
                         ephemerides="supplied_ecef", sun_ecef_m=None, moon_ecef_m=None,
                         ephemeris_source_sha256=None, max_output_bytes=128 * 1024**2):
    """Predict real Sun/Moon body tides with the MIT pyTMD 3.1.0 model, offline.

    Acquisition instants, UT1-UTC, TT-UT1 and actual per-epoch Sun/Moon ECEF position
    vectors in metres are required inputs, each with immutable source digests.
    The backend's approximate-ephemeris helpers are intentionally unsupported:
    they can refresh time data online and use a separate internal time model.
    Longitude/latitude/ellipsoidal height use WGS84. ``los_enu[...,3]`` is the
    unit target-to-satellite vector in local geodetic ENU, never a radial-only
    approximation. No leap-second download, weather access or network occurs.
    Pole tides, ocean loading and atmospheric loading are separate effects.
    """
    _hash(time_source_sha256, "time_source_sha256")
    dates = _io._dates(utc_instants, "UTC_INSTANT", _io.DEFAULT_MAX_INDEX)
    if tide_system not in ("tide_free", "mean_tide") or ephemerides != "supplied_ecef":
        _fail("CORRECTION_TIDE_MODEL", "declare a permanent tide system and supply actual ECEF ephemerides; automatic ephemeris helpers are unsupported")
    _hash(ephemeris_source_sha256, "ephemeris_source_sha256")
    supplied_sun = _array(sun_ecef_m, "sun_ecef_m", 2)
    supplied_moon = _array(moon_ecef_m, "moon_ecef_m", 2)
    if (supplied_sun.shape != (len(dates), 3) or supplied_moon.shape != (len(dates), 3)
            or np.any(np.linalg.norm(supplied_sun, axis=1) == 0) or np.any(np.linalg.norm(supplied_moon, axis=1) == 0)):
        _fail("CORRECTION_TIDE_EPHEMERIDES", "supply nonzero Sun/Moon ECEF metre vectors for every epoch")
    lon, lat, height = (_array(v, name) for v, name in ((longitude_deg, "longitude_deg"), (latitude_deg, "latitude_deg"), (height_m, "height_m")))
    los = _array(los_enu, "los_enu")
    if lon.shape != lat.shape or height.shape != lon.shape or los.shape != (*lon.shape, 3):
        _fail("CORRECTION_GEOMETRY_INVALID", "coordinates, actual ellipsoidal heights and ENU LOS vectors must share a grid")
    if np.any(np.abs(lon) > 180) or np.any(np.abs(lat) > 90) or np.any(np.abs(np.linalg.norm(los, axis=-1) - 1) > 1e-10):
        _fail("CORRECTION_GEOMETRY_INVALID", "WGS84 coordinates and unit ENU LOS vectors are required")
    delta = _array(tt_minus_ut1_seconds, "tt_minus_ut1_seconds", 1)
    ut1_offset = _array(ut1_minus_utc_seconds, "ut1_minus_utc_seconds", 1)
    if delta.shape != (len(dates),) or ut1_offset.shape != (len(dates),):
        _fail("CORRECTION_TIME_INVALID", "UT1-UTC and TT-UT1 must be supplied for every acquisition instant")
    if len(dates) * lon.size * 3 * 8 * 16 > _io._positive_limit(max_output_bytes, "max_output_bytes"):
        _fail("CORRECTION_TIDE_BYTE_LIMIT", "tide calculation exceeds its memory budget; request a smaller geometry window")
    try:
        version = importlib.metadata.version("pyTMD")
        if version != "3.1.0":
            _fail("CORRECTION_TIDE_BACKEND_VERSION", "the independently checked adapter requires pyTMD 3.1.0")
        import pyTMD.predict
        import pyTMD.spatial
        import xarray as xr
    except ImportError as exc:
        raise CorrectionError("CORRECTION_TIDE_DEPENDENCY", "install the optional pyTMD==3.1.0 tide backend") from exc
    epoch = datetime(1858, 11, 17, tzinfo=timezone.utc)
    mjd = np.array([(datetime.fromisoformat(t.replace("Z", "+00:00")) - epoch).total_seconds() / 86400 for t in dates])
    mjd += ut1_offset / 86400
    # Public ECEF kernel avoids the high-level radial default and avoids the
    # timescale helper's automatic external leap-second-table refresh.
    try:
        xyz_values = pyTMD.spatial.to_cartesian(lon.ravel(), lat.ravel(), h=height.ravel(), a_axis=6378137.0, flat=1 / 298.257223563)
        xyz = xr.Dataset({axis: (("point",), value) for axis, value in zip("XYZ", xyz_values)})
        sun_values, moon_values = supplied_sun.T, supplied_moon.T
        sun = xr.Dataset({axis: (("time",), value) for axis, value in zip("XYZ", sun_values)})
        moon = xr.Dataset({axis: (("time",), value) for axis, value in zip("XYZ", moon_values)})
        tide = pyTMD.predict.solid_earth_tide(mjd - 48622.0, xyz, sun, moon,
            deltat=delta / 86400, a_axis=6378137.0, tide_system=tide_system)
        displacement = np.stack([tide[axis].transpose("time", "point").values for axis in "XYZ"], axis=-1)
        lam, phi = np.deg2rad(lon.ravel()), np.deg2rad(lat.ravel())
        east = np.stack((-np.sin(lam), np.cos(lam), np.zeros_like(lam)), axis=-1)
        north = np.stack((-np.sin(phi) * np.cos(lam), -np.sin(phi) * np.sin(lam), np.cos(phi)), axis=-1)
        up = np.stack((np.cos(phi) * np.cos(lam), np.cos(phi) * np.sin(lam), np.sin(phi)), axis=-1)
        unit = los.reshape(-1, 3)
        ecef_los = unit[:, 0, None] * east + unit[:, 1, None] * north + unit[:, 2, None] * up
        values = np.einsum("tpc,pc->tp", displacement, ecef_los).reshape((len(dates), *lon.shape))
    except (ValueError, FloatingPointError, np.linalg.LinAlgError) as exc:
        raise CorrectionError("CORRECTION_TIDE_BACKEND_FAILED", "solid Earth tide calculation failed its numerical contract") from exc
    if not np.isfinite(values).all():
        _fail("CORRECTION_TIDE_NONFINITE", "the tidal backend returned nonfinite LOS displacement")
    return ModeledCorrection(_io._readonly(values), _io._readonly(np.ones(values.shape, dtype=bool)), None,
        dict(model="IERS2010_solid_earth_body_tide", backend="pyTMD", backend_version=version,
             ephemerides=ephemerides, tide_system=tide_system, time_source_sha256=time_source_sha256,
             ephemeris_source_sha256=ephemeris_source_sha256,
             uncertainty="unknown", time_basis="UTC_INSTANT", ocean_loading_included=False,
             time_conversion="UTC_to_UT1_and_TT_minus_UT1_explicit_inputs",
             pole_tide_included=False, scientific_validation=False))

"""Bounded, read-only HDF5 inputs for the native SBAS numerical core.

The normalized format is ``insar-native-sbas/1``. The optional MintPy import
profile reads already unwrapped HDF5 observations, never raw SLC or ISCE XML.
It converts MintPy away-positive radians to toward-positive metres, without
selecting or applying a spatial/temporal reference. Missing uncertainty stays
missing. Supplied uncertainty describes *referenced* interferograms explicitly.

h5py is imported only when opening or writing a stack, so importing the normal
application does not require the optional native-sbas dependency.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
from typing import Any, Mapping, Sequence

import numpy as np

SCHEMA_VERSION = "insar-native-sbas/1"
DEFAULT_MAX_INPUT_BYTES = 1024**4
DEFAULT_MAX_OUTPUT_BYTES = 1024**4
DEFAULT_MAX_HEADER_BYTES = 64 * 1024**2
DEFAULT_MAX_TILE_BYTES = 128 * 1024**2
DEFAULT_MAX_COVARIANCE_BYTES = 256 * 1024**2
DEFAULT_MAX_INDEX = (1 << 63) - 1
DEFAULT_MAX_AXIS = DEFAULT_MAX_INDEX
MAX_METADATA_BYTES = 65_536
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z")
_RESERVED = {"SCHEMA_VERSION", "LOS_POSITIVE", "PAIR_CONVENTION", "TIME_BASIS",
             "SPATIAL_REFERENCE_APPLIED", "UNCERTAINTY_DOMAIN", "UNCERTAINTY_REF_Y",
             "UNCERTAINTY_REF_X", "UNCERTAINTY_CONTRAST", "WAVELENGTH", "UNIT", "METADATA_JSON"}


class NativeSBASIOError(ValueError):
    """Stable contract failure in the native SBAS file boundary."""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _fail(code: str, message: str) -> None:
    raise NativeSBASIOError(code, message)


def _h5py():
    try:
        import h5py
    except ImportError as exc:
        raise NativeSBASIOError("HDF5_DEPENDENCY_MISSING", "install the native-sbas extra in the processor environment") from exc
    return h5py


def _readonly(value, dtype=None):
    result = np.array(value, dtype=dtype, copy=True)
    result.setflags(write=False)
    return result


def _positive_limit(value, name):
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        _fail("RESOURCE_LIMIT_INVALID", f"{name} must be a positive integer")
    return value


def validate_header_limits(n_epochs, n_ifgrams, *, max_header_bytes=DEFAULT_MAX_HEADER_BYTES,
                           max_index=DEFAULT_MAX_INDEX):
    """Bound date/index bookkeeping by bytes and signed integer representation.

    The conservative allocation estimate includes decoded strings, Python date
    objects, pair tuples and lookup tables, not just compact HDF5 header arrays.
    No scientific epoch or interferogram count threshold is implied.
    """
    budget = _positive_limit(max_header_bytes, "max_header_bytes")
    index = min(_positive_limit(max_index, "max_index"), DEFAULT_MAX_INDEX)
    if (type(n_epochs) is not int or type(n_ifgrams) is not int
            or not 2 <= n_epochs <= index or not 1 <= n_ifgrams <= index):
        _fail("HEADER_INDEX_LIMIT", "epoch and pair counts must fit the declared integer index range")
    required = n_epochs * 256 + n_ifgrams * 512
    if required > budget:
        _fail("HEADER_BYTE_LIMIT", "date/index bookkeeping exceeds max_header_bytes")
    return required


def validate_shape_limits(shape, *, max_logical_bytes, bytes_per_value,
                          max_axis=DEFAULT_MAX_AXIS, max_index=DEFAULT_MAX_INDEX):
    """Validate a nonempty logical array without allocating or reading it."""
    budget = _positive_limit(max_logical_bytes, "max_logical_bytes")
    width = _positive_limit(bytes_per_value, "bytes_per_value")
    axis = min(_positive_limit(max_axis, "max_axis"),
               _positive_limit(max_index, "max_index"), DEFAULT_MAX_INDEX)
    if (not isinstance(shape, (tuple, list)) or not shape
            or any(type(n) is not int or not 1 <= n <= axis for n in shape)):
        _fail("DATASET_SHAPE", "array dimensions must fit the declared shape/index limits")
    required = math.prod(shape) * width
    if required > budget:
        _fail("DATASET_LIMIT", "logical dataset bytes exceed the configured byte budget")
    return required


def _path(value) -> Path:
    try:
        result = Path(value).absolute()
        if "\x00" in str(result):
            _fail("UNSAFE_PATH", "NUL is not allowed in a stack path")
        if any(p.is_symlink() for p in (result, *result.parents)):
            _fail("UNSAFE_PATH", "stack paths must not traverse symlinks")
        return result
    except (TypeError, OSError, ValueError) as exc:
        if isinstance(exc, NativeSBASIOError):
            raise
        raise NativeSBASIOError("UNSAFE_PATH", "invalid stack path") from exc


def _signature(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        _fail("INPUT_NOT_REGULAR", "stack input must be a regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _text(value, name, maximum=4096):
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeError as exc:
            raise NativeSBASIOError("METADATA_INVALID", f"{name} must be UTF-8 text") from exc
    if not isinstance(value, str) or not value or len(value) > maximum:
        _fail("METADATA_INVALID", f"{name} must be bounded nonempty text")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise NativeSBASIOError("METADATA_INVALID", f"{name} must be valid Unicode") from exc
    return value


def _metadata(document: Any) -> tuple[dict, str]:
    if not isinstance(document, Mapping):
        _fail("METADATA_INVALID", "metadata must be a JSON object")
    pending, count = [(document, 0)], 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if depth > 8 or count > 4096:
            _fail("METADATA_LIMIT", "metadata exceeds its structural limit")
        if isinstance(item, Mapping):
            if len(item) > 512 or any(not isinstance(k, str) for k in item):
                _fail("METADATA_INVALID", "metadata object keys must be bounded strings")
            pending.extend((k, depth + 1) for k in item)
            pending.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            if len(item) > 512:
                _fail("METADATA_LIMIT", "metadata list is too large")
            pending.extend((v, depth + 1) for v in item)
        elif isinstance(item, str):
            if len(item) > 4096:
                _fail("METADATA_LIMIT", "metadata string is too large")
        elif item is not None and not isinstance(item, (bool, int, float)):
            _fail("METADATA_INVALID", "metadata must contain only ordinary JSON values")
    try:
        encoded = json.dumps(dict(document), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_METADATA_BYTES:
            _fail("METADATA_LIMIT", "metadata exceeds its byte limit")
        return json.loads(encoded), encoded
    except (TypeError, ValueError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, NativeSBASIOError):
            raise
        raise NativeSBASIOError("METADATA_INVALID", "metadata is not finite canonical JSON") from exc


def _sha256_regular(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        _fail("GEOMETRY_ASSET_INVALID", "geometry lookup must be a local regular sibling asset")
    before = path.stat()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(4 * 1024 * 1024):
            digest.update(block)
    after = path.stat()
    if path.is_symlink() or (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (
            before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns):
        _fail("GEOMETRY_ASSET_CHANGED", "geometry lookup changed while verifying its hash")
    return digest.hexdigest()


def _dates(values, time_basis, maximum):
    if not isinstance(time_basis, str) or time_basis not in ("UTC_DATE", "UTC_INSTANT"):
        _fail("TIME_BASIS_INVALID", "TIME_BASIS must be UTC_DATE or UTC_INSTANT")
    if (isinstance(values, (str, bytes)) or not isinstance(values, (Sequence, np.ndarray))
            or isinstance(values, np.ndarray) and values.ndim != 1):
        _fail("DATES_INVALID", "dates must be an explicit sequence")
    if not 2 <= len(values) <= maximum:
        _fail("DATES_LIMIT", "epoch count must be within the configured limit and at least two")
    result, parsed = [], []
    for value in values:
        value = _text(value, "date", 40)
        try:
            if time_basis == "UTC_DATE":
                if not _DATE.fullmatch(value):
                    raise ValueError("calendar date required")
                instant = date.fromisoformat(value)
                normalized = instant.isoformat()
            else:
                if not _INSTANT.fullmatch(value):
                    raise ValueError("explicit UTC instant required")
                instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if instant.utcoffset() != timedelta(0):
                    raise ValueError("UTC required")
                normalized = instant.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except ValueError as exc:
            raise NativeSBASIOError("DATES_INVALID", "dates must be valid, explicit labels for TIME_BASIS") from exc
        parsed.append(instant)
        result.append(normalized)
    if any(b <= a for a, b in zip(parsed, parsed[1:])):
        _fail("DATES_INVALID", "epochs must be unique and strictly increasing")
    return tuple(result)


def _pairs(values, n, maximum):
    if isinstance(values, (list, tuple)) and any(isinstance(v, (bool, np.bool_)) for row in values if isinstance(row, (list, tuple)) for v in row):
        _fail("PAIRS_INVALID", "pair indexes must be integers, not booleans")
    try:
        result = np.asarray(values)
    except (TypeError, ValueError) as exc:
        raise NativeSBASIOError("PAIRS_INVALID", "pairs must be a rectangular integer array") from exc
    if result.dtype.kind not in "iu" or result.ndim != 2 or result.shape[1] != 2 or not 1 <= len(result) <= maximum:
        _fail("PAIRS_INVALID", "pairs must have bounded shape (M,2) and integer dtype")
    if np.any(result < 0) or np.any(result >= n) or np.any(result[:, 0] >= result[:, 1]):
        _fail("PAIRS_INVALID", "pairs must reference existing epochs in strictly forward order")
    if len({tuple(row) for row in result.tolist()}) != len(result):
        _fail("PAIRS_INVALID", "duplicate interferogram pairs are not allowed")
    return _readonly(result, np.int64)


def _wavelength(value, *, required):
    if value is None and not required:
        return None
    try:
        if isinstance(value, (bool, np.bool_)):
            raise ValueError("boolean wavelength")
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise NativeSBASIOError("WAVELENGTH_INVALID", "wavelength must be a positive finite metre value") from exc
    if not math.isfinite(result) or result <= 0:
        _fail("WAVELENGTH_INVALID", "wavelength must be a positive finite metre value")
    return result


def _covariance(value, m, max_bytes=DEFAULT_MAX_COVARIANCE_BYTES):
    if m * m * 8 * 8 > _positive_limit(max_bytes, "max_covariance_bytes"):
        _fail("COVARIANCE_BYTE_LIMIT", "dense covariance validation exceeds its memory budget")
    try:
        if isinstance(value, (list, tuple)) and any(isinstance(v, (bool, np.bool_))
                for row in value if isinstance(row, (list, tuple)) for v in row):
            raise ValueError("boolean covariance")
        source = np.asarray(value)
        if source.shape != (m, m) or source.dtype.kind not in "fiu":
            raise ValueError("covariance shape or dtype")
        with np.errstate(over="raise", invalid="raise"):
            checked = np.array(source, dtype=np.float64, copy=True)
        if not np.isfinite(checked).all():
            raise ValueError("nonfinite covariance")
        scale = float(np.max(np.abs(checked)))
        if not scale:
            raise ValueError("zero covariance")
        normalized = checked / scale
        tolerance = 64 * np.finfo(float).eps * m
        if np.max(np.abs(normalized - normalized.T)) > tolerance:
            raise ValueError("asymmetric covariance")
        symmetric = checked * 0.5 + checked.T * 0.5
        # Full SPD is required, including rows masked downstream. No noise floor
        # is added to repair a singular matrix. Scaling avoids extreme-unit overflow.
        np.linalg.cholesky(symmetric / scale)
        return _readonly(symmetric)
    except (ValueError, TypeError, np.linalg.LinAlgError, FloatingPointError, OverflowError) as exc:
        raise NativeSBASIOError("COVARIANCE_INVALID", "provided covariance must be finite, symmetric and positive definite") from exc


def _uncertainty_reference(pixel, shape):
    if (not isinstance(pixel, (tuple, list)) or len(pixel) != 2
            or any(isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, np.integer))
                   for v in pixel)
            or not 0 <= pixel[0] < shape[1] or not 0 <= pixel[1] < shape[2]):
        _fail("UNCERTAINTY_REFERENCE_INVALID", "provided uncertainty requires an explicit in-grid reference pixel (row, column)")
    return int(pixel[0]), int(pixel[1])


def _validate_variance(variance, reference_pixel, *, row_start=0, column_start=0):
    """Non-reference variances are positive; the bound self-contrast is zero by definition.

    Cube entries at that anchor are ignored by the workflow and may be zero.
    A shared vector describes non-reference pixels and remains strictly positive.
    """
    if np.any(~np.isfinite(variance)) or np.any(variance < 0):
        _fail("VARIANCE_INVALID", "provided variances must be finite and nonnegative")
    zeros = variance == 0
    if variance.ndim == 3:
        row, column = reference_pixel
        if (row_start <= row < row_start + variance.shape[1]
                and column_start <= column < column_start + variance.shape[2]):
            zeros[:, row - row_start, column - column_start] = False
    if np.any(zeros):
        _fail("VARIANCE_INVALID", "non-reference variances and shared variance vectors must be strictly positive")


class StackReader:
    """A bounded HDF5 reader. Use ``with StackReader(...) as stack``.

    Tiles are unreferenced spatial observations in metres, positive toward the
    satellite for secondary-minus-first. Returned arrays are copied/read-only.
    MintPy REF_X/Y are metadata only. An absent validMask means finite validity,
    which the workflow must combine with its explicitly selected mask policy.
    """

    def __init__(self, path, input_format="native", *, max_epochs=None,
                 max_ifgrams=None, max_axis=DEFAULT_MAX_AXIS,
                 max_input_values=None, max_tile_values=None,
                 max_input_bytes=DEFAULT_MAX_INPUT_BYTES,
                 max_header_bytes=DEFAULT_MAX_HEADER_BYTES,
                 max_tile_bytes=DEFAULT_MAX_TILE_BYTES,
                 max_covariance_bytes=DEFAULT_MAX_COVARIANCE_BYTES,
                 max_index=DEFAULT_MAX_INDEX):
        if input_format not in ("native", "mintpy"):
            _fail("INPUT_FORMAT_UNSUPPORTED", "input_format must be native or mintpy")
        self.path = _path(path)
        self.input_format = input_format
        self.max_index = min(_positive_limit(max_index, "max_index"), DEFAULT_MAX_INDEX)
        self.max_header_bytes = _positive_limit(max_header_bytes, "max_header_bytes")
        self.max_input_bytes = _positive_limit(max_input_bytes, "max_input_bytes")
        self.max_tile_bytes = _positive_limit(max_tile_bytes, "max_tile_bytes")
        self.max_covariance_bytes = _positive_limit(max_covariance_bytes, "max_covariance_bytes")
        self.max_epochs = (min(self.max_index, self.max_header_bytes // 256) if max_epochs is None
                           else _positive_limit(max_epochs, "max_epochs"))
        self.max_ifgrams = (min(self.max_index, self.max_header_bytes // 512) if max_ifgrams is None
                            else _positive_limit(max_ifgrams, "max_ifgrams"))
        self.max_axis = _positive_limit(max_axis, "max_axis")
        self.max_input_values = (None if max_input_values is None else _positive_limit(max_input_values, "max_input_values"))
        self._explicit_tile_values = max_tile_values
        self.max_tile_values = (self.max_tile_bytes // 24 if max_tile_values is None
                                else _positive_limit(max_tile_values, "max_tile_values"))
        self._file = None

    def __enter__(self):
        if self._file is not None:
            _fail("READER_ALREADY_OPEN", "reader is already open")
        self._h5 = _h5py()
        try:
            self._source_signature = _signature(self.path)
            if self._source_signature[2] > self.max_input_bytes:
                _fail("INPUT_BYTE_LIMIT", "source file exceeds max_input_bytes")
            self.logical_input_bytes = 0
            self._counted_datasets = set()
            self._file = self._h5.File(self.path, "r")
            self._open_header()
            self._unchanged()
            return self
        except Exception as exc:
            self.close()
            if isinstance(exc, NativeSBASIOError):
                raise
            if isinstance(exc, (OSError, ValueError, TypeError, KeyError, OverflowError)):
                raise NativeSBASIOError("INPUT_INVALID", "cannot read a valid SBAS HDF5 stack") from exc
            raise

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()

    def close(self):
        if self._file is not None:
            self._file.close()
            self._file = None

    def _unchanged(self):
        try:
            if self.path.is_symlink() or _signature(self.path) != self._source_signature:
                _fail("INPUT_CHANGED", "stack changed while being read")
        except OSError as exc:
            raise NativeSBASIOError("INPUT_CHANGED", "stack is no longer available at its verified path") from exc

    def _attr(self, name, required=False):
        if name not in self._file.attrs:
            if required:
                _fail("METADATA_MISSING", f"required attribute {name} is missing")
            return None
        if self._file.attrs.get_id(name).shape != ():
            _fail("METADATA_INVALID", f"attribute {name} must be scalar")
        value = self._file.attrs[name]
        if isinstance(value, np.generic):
            value = value.item()
        if isinstance(value, (str, bytes)):
            return _text(value, name, MAX_METADATA_BYTES if name in {"METADATA_JSON", "NATIVE_GEOMETRY_TIME_CONTRACT_JSON"} else 4096)
        if value is None or isinstance(value, (bool, int, float)):
            if isinstance(value, float) and not math.isfinite(value):
                _fail("METADATA_INVALID", f"attribute {name} must be finite")
            return value
        _fail("METADATA_INVALID", f"attribute {name} has an unsupported type")

    def _dataset(self, name, *, required=True, kinds="f", dimensions=None):
        link = self._file.get(name, getlink=True)
        if link is None:
            if required:
                _fail("DATASET_MISSING", f"required dataset {name} is missing")
            return None
        if not isinstance(link, self._h5.HardLink):
            _fail("UNSAFE_HDF5_LINK", f"used dataset {name} must be a local hard link")
        dataset = self._file[name]
        if not isinstance(dataset, self._h5.Dataset):
            _fail("DATASET_INVALID", f"{name} must be a dataset")
        if dataset.is_virtual or dataset.external:
            _fail("UNSAFE_HDF5_STORAGE", f"{name} cannot use virtual or external storage")
        if dataset.dtype.kind not in kinds or dataset.dtype.hasobject or dataset.dtype.fields:
            _fail("DATASET_TYPE", f"{name} has an unsupported dtype")
        if dataset.dtype.kind == "f" and dataset.dtype.itemsize not in (4, 8):
            _fail("DATASET_TYPE", f"{name} requires float32 or float64")
        if dataset.dtype.kind == "S" and dataset.dtype.itemsize > 40:
            _fail("DATASET_TYPE", f"{name} has an excessive string width")
        if dimensions is not None and dataset.ndim != dimensions:
            _fail("DATASET_SHAPE", f"{name} has the wrong number of dimensions")
        if (dataset.shape is None or any(n < 1 for n in dataset.shape)
                or self.max_input_values is not None and dataset.size > self.max_input_values):
            _fail("DATASET_LIMIT", f"{name} exceeds logical size limits or is empty")
        logical_bytes = validate_shape_limits(tuple(dataset.shape), max_logical_bytes=self.max_input_bytes,
            bytes_per_value=dataset.dtype.itemsize, max_axis=self.max_axis, max_index=self.max_index)
        if name not in self._counted_datasets:
            self.logical_input_bytes += logical_bytes
            self._counted_datasets.add(name)
        if self.logical_input_bytes > self.max_input_bytes:
            _fail("DATASET_LIMIT", "combined used dataset bytes exceed max_input_bytes")
        properties = dataset.id.get_create_plist()
        if any(properties.get_filter(i)[0] not in (1, 2, 3, 32000) for i in range(properties.get_nfilters())):
            _fail("UNSUPPORTED_HDF5_FILTER", f"{name} uses a lossy or unsupported filter")
        if dataset.chunks and math.prod(dataset.chunks) * dataset.dtype.itemsize > self.max_tile_bytes:
            _fail("HDF5_CHUNK_BYTE_LIMIT", f"{name} has a storage chunk larger than max_tile_bytes; repack it or increase the budget")
        return dataset

    def _same_shape(self, dataset, expected, name):
        if dataset is not None and dataset.shape != expected:
            _fail("DATASET_SHAPE", f"{name} must have shape {expected}")

    def _open_header(self):
        # The reader loads h5py lazily in __enter__; keep the module local to
        # this validation scope instead of making it a package import-time dependency.
        h5py = self._h5
        native = self.input_format == "native"
        self.metadata = {}
        self.covariance_m2 = None
        self.uncertainty_type = "NONE"
        self.uncertainty_reference_pixel = None
        self._variance = None
        if native:
            required = {"SCHEMA_VERSION": SCHEMA_VERSION, "LOS_POSITIVE": "toward_satellite",
                        "PAIR_CONVENTION": "secondary-minus-first"}
            for name, expected in required.items():
                if self._attr(name, True) != expected:
                    _fail("SCHEMA_UNSUPPORTED", f"{name} does not match the native v1 contract")
            applied = self._attr("SPATIAL_REFERENCE_APPLIED", True)
            if not isinstance(applied, (int, bool)) or applied != 0:
                _fail("REFERENCE_ALREADY_APPLIED", "native inputs require SPATIAL_REFERENCE_APPLIED=0")
            unit = self._attr("UNIT")
            if unit is not None and unit != "m":
                _fail("UNITS_INVALID", "native displacement is in metres")
            self.time_basis = self._attr("TIME_BASIS", True)
            ds_dates = self._dataset("dates", kinds="S", dimensions=1)
            if len(ds_dates) > self.max_epochs:
                _fail("DATES_LIMIT", "epoch count exceeds its configured limit")
            self.dates = _dates(ds_dates[:].tolist(), self.time_basis, self.max_epochs)
            ds_pairs = self._dataset("pairs", kinds="iu", dimensions=2)
            if ds_pairs.shape[1] != 2 or ds_pairs.shape[0] > self.max_ifgrams:
                _fail("PAIRS_INVALID", "pairs must have bounded shape (M,2)")
            validate_header_limits(len(self.dates), ds_pairs.shape[0],
                max_header_bytes=self.max_header_bytes, max_index=self.max_index)
            self.pairs = _pairs(ds_pairs[:], len(self.dates), self.max_ifgrams)
            self._values = self._dataset("displacement", dimensions=3)
            self._valid = self._dataset("valid", kinds="b", dimensions=3)
            self._components = self._dataset("components", required=False, kinds="iu", dimensions=3)
            keep = self._dataset("keep", required=False, kinds="b", dimensions=1)
            self.wavelength_m = _wavelength(self._attr("WAVELENGTH"), required=False)
            extra = self._attr("METADATA_JSON")
            if extra is not None:
                try:
                    def pairs(items):
                        result = {}
                        for key, value in items:
                            if key in result:
                                _fail("METADATA_INVALID", "duplicate metadata key")
                            result[key] = value
                        return result
                    self.metadata = _metadata(json.loads(extra, object_pairs_hook=pairs))[0]
                except (ValueError, RecursionError) as exc:
                    if isinstance(exc, NativeSBASIOError):
                        raise
                    raise NativeSBASIOError("METADATA_INVALID", "METADATA_JSON is invalid") from exc
            if set(self.metadata) & _RESERVED:
                _fail("METADATA_INVALID", "custom metadata must not override native contract attributes")
            self.metadata.update(required)
            self.metadata.update(TIME_BASIS=self.time_basis, SPATIAL_REFERENCE_APPLIED=0)
        else:
            if self._attr("FILE_TYPE", True) != "ifgramStack":
                _fail("SCHEMA_UNSUPPORTED", "MintPy import requires FILE_TYPE=ifgramStack")
            unit = self._attr("UNIT")
            if unit is not None and unit not in ("radian", "radians", "rad"):
                _fail("UNITS_INVALID", "MintPy unwrapPhase must be in radians")
            ds_dates = self._dataset("date", kinds="S", dimensions=2)
            if ds_dates.shape[1] != 2 or ds_dates.shape[0] > self.max_ifgrams or ds_dates.dtype.itemsize != 8:
                _fail("DATES_INVALID", "MintPy date requires bounded (M,2) YYYYMMDD strings")
            validate_header_limits(2, ds_dates.shape[0], max_header_bytes=self.max_header_bytes, max_index=self.max_index)
            mapped = []
            for row in ds_dates[:].tolist():
                pair = []
                for raw in row:
                    value = _text(raw, "MintPy date", 8)
                    try:
                        if not re.fullmatch(r"\d{8}", value):
                            raise ValueError("YYYYMMDD required")
                        pair.append(datetime.strptime(value, "%Y%m%d").date().isoformat())
                    except ValueError as exc:
                        raise NativeSBASIOError("DATES_INVALID", "invalid MintPy YYYYMMDD date") from exc
                mapped.append(pair)
            date_labels = sorted({d for pair in mapped for d in pair})
            instant_ds = self._dataset("NATIVE_ACQUISITION_INSTANTS_UTC", required=False, kinds="S", dimensions=1)
            raw_contract = self._attr("NATIVE_GEOMETRY_TIME_CONTRACT_JSON")
            geometry_time_contract = None
            if raw_contract is not None:
                try:
                    geometry_time_contract = json.loads(raw_contract)
                except (ValueError, RecursionError) as exc:
                    raise NativeSBASIOError("GEOMETRY_TIME_CONTRACT_INVALID", "geometry/time contract is invalid JSON") from exc
                if (not isinstance(geometry_time_contract, dict)
                        or geometry_time_contract.get("schema_version") != "insar-geometry-time-contract/1"):
                    _fail("GEOMETRY_TIME_CONTRACT_INVALID", "unsupported geometry/time contract")
                asset = geometry_time_contract.get("geometry_asset")
                if (not isinstance(asset, dict) or asset.get("name") != "geometryRadar.h5"
                        or not isinstance(asset.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", asset["sha256"])):
                    _fail("GEOMETRY_TIME_CONTRACT_INVALID", "geometry asset name and SHA-256 are required")
                geometry_path = self.path.parent / asset["name"]
                if _sha256_regular(geometry_path) != asset["sha256"]:
                    _fail("GEOMETRY_ASSET_HASH_MISMATCH", "geometry lookup does not match the product grid contract")
                geometry_identity = geometry_path.stat()
                geometry_identity = (geometry_identity.st_dev, geometry_identity.st_ino, geometry_identity.st_size,
                                     geometry_identity.st_mtime_ns, geometry_identity.st_ctime_ns)
                contract_time = geometry_time_contract.get("time")
                declared_dates = contract_time.get("date_labels") if isinstance(contract_time, dict) else None
                if (not isinstance(declared_dates, list)
                        or [str(value).replace("-", "") for value in declared_dates]
                        != [value.replace("-", "") for value in date_labels]):
                    _fail("GEOMETRY_TIME_CONTRACT_INVALID", "geometry/time contract date labels disagree with the input network")
                grid = geometry_time_contract.get("grid")
                fields = geometry_time_contract.get("geometry_fields")
                datasets = asset.get("datasets")
                if (not isinstance(grid, dict) or not isinstance(fields, dict)
                        or set(fields) != {"height", "latitude", "longitude", "incidenceAngle", "azimuthAngle"}
                        or not isinstance(datasets, dict) or set(datasets) != set(fields)):
                    _fail("GEOMETRY_TIME_CONTRACT_INVALID", "grid or measured geometry field inventory is incomplete")
                identity = json.dumps({"grid": grid, "geometry_sha256": asset["sha256"],
                    "dates": declared_dates, "acquisition_instants_utc": contract_time.get("acquisition_instants_utc")},
                    sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
                if (geometry_time_contract.get("grid_id") != hashlib.sha256(identity.encode("utf-8")).hexdigest()
                        or not isinstance(geometry_time_contract.get("los"), dict)
                        or geometry_time_contract["los"].get("positive") != "toward_satellite"
                        or not isinstance(geometry_time_contract.get("units"), dict)
                        or geometry_time_contract["units"].get("displacement") != "m"
                        or geometry_time_contract["units"].get("velocity") != "m/year"
                        or not isinstance(geometry_time_contract.get("phase_convention"), str)
                        or not geometry_time_contract["phase_convention"]
                        or (grid.get("kind") == "radar" and (
                            geometry_time_contract["los"].get("incidence_dataset") != "incidenceAngle"
                            or geometry_time_contract["los"].get("azimuth_dataset") != "azimuthAngle"))
                        or not isinstance(geometry_time_contract.get("mask_semantics"), dict)
                        or not isinstance(geometry_time_contract["mask_semantics"].get("component_datum"), str)
                        or not geometry_time_contract["mask_semantics"]["component_datum"]):
                    _fail("GEOMETRY_TIME_CONTRACT_INVALID", "grid identity, LOS sign, units or component datum is invalid")
                expected_units = {"height": "m", "latitude": "degree", "longitude": "degree",
                                  "incidenceAngle": "degree", "azimuthAngle": "degree"}
                try:
                    with h5py.File(geometry_path, "r") as geometry_handle:
                        product_shape = grid.get("product_shape")
                        if not isinstance(product_shape, list) or len(product_shape) != 2:
                            raise ValueError("grid dimensions")
                        for name, unit in expected_units.items():
                            field, descriptor = fields[name], datasets[name]
                            link = geometry_handle.get(name, getlink=True)
                            geometry_dataset = geometry_handle.get(name)
                            if (not isinstance(field, dict) or field.get("dataset") != name or field.get("unit") != unit
                                    or not isinstance(descriptor, dict) or descriptor.get("shape") != product_shape
                                    or descriptor.get("unit") != unit
                                    or not isinstance(link, h5py.HardLink)
                                    or not isinstance(geometry_dataset, h5py.Dataset)
                                    or geometry_dataset.is_virtual or geometry_dataset.external
                                    or geometry_dataset.shape != tuple(product_shape)
                                    or _text(geometry_dataset.attrs.get("UNIT", ""), f"{name} UNIT") != unit):
                                raise ValueError(f"geometry field {name}")
                        if grid.get("kind") == "geographic":
                            height, width = product_shape
                            west, north = float(grid["west"]), float(grid["north"])
                            x_step, y_step = float(grid["x_step"]), float(grid["y_step"])
                            if (grid.get("coordinate_reference") != "EPSG:4326"
                                    or grid.get("pixel_coordinate_convention") != "centre"
                                    or grid.get("width") != width or grid.get("height") != height
                                    or not all(math.isfinite(value) for value in (west, north, x_step, y_step))
                                    or x_step <= 0 or y_step >= 0
                                    or not -180 <= west <= west + (width - 1) * x_step <= 180
                                    or not -90 <= north + (height - 1) * y_step <= north <= 90):
                                raise ValueError("geographic grid definition")
                            for key, expected_value in (("CRS", "EPSG:4326"), ("COORDINATE_SYSTEM", "geographic")):
                                if _text(geometry_handle.attrs.get(key, ""), f"geometry {key}") != expected_value:
                                    raise ValueError(f"geographic geometry attribute {key}")
                            for key, expected_value in (("X_FIRST", west), ("Y_FIRST", north),
                                                        ("X_STEP", x_step), ("Y_STEP", y_step)):
                                observed = float(geometry_handle.attrs.get(key, math.nan))
                                if not math.isfinite(observed) or not math.isclose(observed, expected_value, rel_tol=0, abs_tol=1e-12):
                                    raise ValueError(f"geographic geometry attribute {key}")
                            latitude_dataset = geometry_handle["latitude"]
                            longitude_dataset = geometry_handle["longitude"]
                            tolerance = max(1e-10, abs(x_step) * 1e-7, abs(y_step) * 1e-7)
                            with h5py.File(self.path, "r") as stack_handle:
                                components = stack_handle.get("connectComponent")
                                if (not isinstance(components, h5py.Dataset) or components.is_virtual
                                        or components.external or components.ndim != 3
                                        or components.shape[1:] != (height, width)):
                                    raise ValueError("geographic component support")
                                columns = west + np.arange(width, dtype=np.float64) * x_step
                                for start in range(0, height, 128):
                                    stop = min(height, start + 128)
                                    rows = north + np.arange(start, stop, dtype=np.float64) * y_step
                                    expected_latitude = rows[:, None]
                                    expected_longitude = columns[None, :]
                                    actual_latitude = np.asarray(latitude_dataset[start:stop], dtype=np.float64)
                                    actual_longitude = np.asarray(longitude_dataset[start:stop], dtype=np.float64)
                                    finite_latitude, finite_longitude = np.isfinite(actual_latitude), np.isfinite(actual_longitude)
                                    if (np.any(np.isinf(actual_latitude)) or np.any(np.isinf(actual_longitude))
                                            or np.any(finite_latitude != finite_longitude)):
                                        raise ValueError("geographic lookup NoData semantics")
                                    finite = finite_latitude & finite_longitude
                                    if (np.any(finite & (np.abs(actual_latitude - expected_latitude) > tolerance))
                                            or np.any(finite & (np.abs(actual_longitude - expected_longitude) > tolerance))):
                                        raise ValueError("geographic lookup differs from the frozen pixel-centre grid")
                                    support = np.zeros((stop - start, width), dtype=bool)
                                    for pair_index in range(components.shape[0]):
                                        support |= np.asarray(components[pair_index, start:stop, :]) > 0
                                    if np.any(support & ~finite):
                                        raise ValueError("observed geographic pixels lack finite coordinate lookups")
                except (OSError, KeyError, TypeError, ValueError) as exc:
                    raise NativeSBASIOError("GEOMETRY_GRID_MISMATCH", "measured geometry datasets disagree with the frozen grid") from exc
                current_geometry = geometry_path.stat()
                if (geometry_path.is_symlink() or (current_geometry.st_dev, current_geometry.st_ino,
                        current_geometry.st_size, current_geometry.st_mtime_ns, current_geometry.st_ctime_ns)
                        != geometry_identity):
                    _fail("GEOMETRY_ASSET_CHANGED", "geometry lookup changed while opening the frozen contract")
            if instant_ds is not None:
                if geometry_time_contract is None:
                    _fail("TIME_CONTRACT_UNBOUND", "exact acquisition instants require a hash-bound geometry/time contract")
                raw_instants = _dates(instant_ds[:].tolist(), "UTC_INSTANT", self.max_epochs)
                contract_time = geometry_time_contract["time"]
                if contract_time.get("axis_time_basis") != "UTC_INSTANT":
                    _fail("TIME_CONTRACT_MISMATCH", "exact acquisition instants differ from their frozen contract")
                try:
                    contract_instants = _dates(contract_time.get("acquisition_instants_utc"),
                                               "UTC_INSTANT", self.max_epochs)
                except NativeSBASIOError as exc:
                    raise NativeSBASIOError("TIME_CONTRACT_MISMATCH",
                        "frozen acquisition instants are invalid") from exc
                if contract_instants != raw_instants:
                    _fail("TIME_CONTRACT_MISMATCH", "exact acquisition instants differ from their frozen contract")
                instant_by_date = {value[:10]: value for value in raw_instants}
                if set(instant_by_date) != set(date_labels) or len(instant_by_date) != len(raw_instants):
                    _fail("TIME_CONTRACT_MISMATCH", "exact acquisition instants do not map one-to-one to the MintPy date axis")
                self.time_basis = "UTC_INSTANT"
                self.dates = tuple(instant_by_date[value] for value in date_labels)
            else:
                if geometry_time_contract is not None:
                    contract_time = geometry_time_contract["time"]
                    if (contract_time.get("axis_time_basis") != "UTC_DATE"
                            or contract_time.get("acquisition_instants_utc") is not None):
                        _fail("TIME_CONTRACT_MISMATCH", "exact-time contract is missing its instant dataset")
                self.time_basis = "UTC_DATE"
                self.dates = _dates(date_labels, self.time_basis, self.max_epochs)
            validate_header_limits(len(self.dates), len(mapped), max_header_bytes=self.max_header_bytes, max_index=self.max_index)
            indexes = {d[:10]: i for i, d in enumerate(self.dates)}
            self.pairs = _pairs([[indexes[a], indexes[b]] for a, b in mapped], len(self.dates), self.max_ifgrams)
            self._values = self._dataset("unwrapPhase", dimensions=3)
            self._valid = self._dataset("validMask", required=False, kinds="b", dimensions=3)
            self._components = self._dataset("connectComponent", required=False, kinds="iu", dimensions=3)
            keep = self._dataset("dropIfgram", kinds="b", dimensions=1)
            self.wavelength_m = _wavelength(self._attr("WAVELENGTH", True), required=True)
            for name in ("FILE_TYPE", "UNIT", "WAVELENGTH", "LENGTH", "WIDTH", "REF_X", "REF_Y",
                         "REF_LAT", "REF_LON", "REF_DATE", "PROCESSOR", "ORBIT_DIRECTION", "PLATFORM",
                         "CENTER_LINE_UTC", "X_FIRST", "Y_FIRST", "X_STEP", "Y_STEP", "X_UNIT", "Y_UNIT", "EPSG"):
                value = self._attr(name)
                if value is not None:
                    self.metadata[name] = value
            if geometry_time_contract is not None:
                expected_shape = [self._values.shape[1], self._values.shape[2]]
                grid = geometry_time_contract.get("grid")
                if not isinstance(grid, dict) or grid.get("product_shape") != expected_shape:
                    _fail("GEOMETRY_GRID_MISMATCH", "geometry lookup grid differs from the interferogram raster")
                self.metadata["geometry_time_contract"] = geometry_time_contract

        self.shape = tuple(self._values.shape)
        m, height, width = self.shape
        if m != len(self.pairs) or height > self.max_axis or width > self.max_axis:
            _fail("DATASET_SHAPE", "observation dimensions disagree with pairs or exceed axis limits")
        self._same_shape(self._valid, self.shape, "validity")
        self._same_shape(self._components, self.shape, "components")
        self._same_shape(keep, (m,), "keep")
        self.keep = _readonly(keep[:] if keep is not None else np.ones(m, dtype=bool), bool)
        self._coherence = self._dataset("coherence", required=False, dimensions=3)
        self._same_shape(self._coherence, self.shape, "coherence")
        self.has_valid_mask = self._valid is not None
        self.has_components = self._components is not None
        self.has_coherence = self._coherence is not None
        if not native:
            for name, expected in (("LENGTH", height), ("WIDTH", width)):
                value = self.metadata.get(name)
                if value is not None and (isinstance(value, bool) or str(value) != str(expected)):
                    _fail("DATASET_SHAPE", f"MintPy {name} disagrees with the stored shape")
        else:
            self._variance = self._dataset("variance", required=False)
            covariance = self._dataset("covariance", required=False, dimensions=2)
            if self._variance is not None and covariance is not None:
                _fail("UNCERTAINTY_CONFLICT", "variance and covariance are mutually exclusive")
            if self._variance is not None or covariance is not None:
                if self._attr("UNCERTAINTY_DOMAIN", True) != "referenced_ifg":
                    _fail("UNCERTAINTY_DOMAIN_INVALID", "uncertainty must describe the spatially referenced interferograms")
                if self._attr("UNCERTAINTY_CONTRAST", True) != "target-minus-reference":
                    _fail("UNCERTAINTY_CONTRAST_INVALID", "uncertainty must describe target-minus-reference spatial contrasts")
                self.uncertainty_reference_pixel = _uncertainty_reference(
                    (self._attr("UNCERTAINTY_REF_Y", True), self._attr("UNCERTAINTY_REF_X", True)), self.shape)
                self.metadata.update(UNCERTAINTY_DOMAIN="referenced_ifg",
                    UNCERTAINTY_CONTRAST="target-minus-reference",
                    UNCERTAINTY_REF_Y=self.uncertainty_reference_pixel[0],
                    UNCERTAINTY_REF_X=self.uncertainty_reference_pixel[1])
            if self._variance is not None:
                if self._variance.shape not in ((m,), self.shape):
                    _fail("DATASET_SHAPE", "variance must have shape (M,) or (M,H,W)")
                self.uncertainty_type = "VARIANCE"
            if covariance is not None:
                self._same_shape(covariance, (m, m), "covariance")
                if m * m * 8 * 8 > self.max_covariance_bytes:
                    _fail("COVARIANCE_BYTE_LIMIT", "dense covariance validation exceeds its memory budget")
                self.covariance_m2 = _covariance(covariance[:], m, self.max_covariance_bytes)
                self.uncertainty_type = "COVARIANCE"
        self.tile_bytes_per_value = 32 + 16 * sum((self.has_components, self.has_coherence,
                                                 self._variance is not None))
        self.max_tile_values = min(self.max_tile_values, self.max_tile_bytes // self.tile_bytes_per_value)
        self.metadata = _metadata(self.metadata)[0]

    def read_tile(self, y0, y1):
        """Compatibility wrapper for a full-width row window."""
        if self._file is None:
            _fail("READER_CLOSED", "open the stack reader before requesting a tile")
        return self.read_window(y0, y1, 0, self.shape[2])

    def read_window(self, y0, y1, x0, x1):
        """Read a bounded spatial window, preserving every interferogram row."""
        if self._file is None:
            _fail("READER_CLOSED", "open the stack reader before requesting a tile")
        if (any(type(v) is not int for v in (y0, y1, x0, x1))
                or not 0 <= y0 < y1 <= self.shape[1] or not 0 <= x0 < x1 <= self.shape[2]):
            _fail("TILE_BOUNDS_INVALID", "window must lie inside the declared raster")
        if self.shape[0] * (y1 - y0) * (x1 - x0) > self.max_tile_values:
            _fail("TILE_LIMIT", "window exceeds its configured working-byte or legacy value limit")
        self._unchanged()
        try:
            values = np.asarray(self._values[:, y0:y1, x0:x1], dtype=np.float64)
            if self.input_format == "mintpy":
                scale = -self.wavelength_m / (4.0 * np.pi)
                if scale == 0:
                    _fail("NUMERIC_RANGE", "phase-to-metre scale underflows")
                with np.errstate(over="raise", invalid="raise"):
                    values = values * scale
            valid = np.isfinite(values)
            if self._valid is not None:
                valid &= self._valid[:, y0:y1, x0:x1]
            result = {"displacement_m": _readonly(values), "valid": _readonly(valid)}
            if self._components is not None:
                components = self._components[:, y0:y1, x0:x1]
                if np.any(components < 0) or np.any(components > np.iinfo(np.int64).max):
                    _fail("COMPONENTS_INVALID", "component labels must be nonnegative signed-64-bit integers")
                result["components"] = _readonly(components, np.int64)
            if self._coherence is not None:
                coherence = np.asarray(self._coherence[:, y0:y1, x0:x1], dtype=np.float64)
                if np.any(valid & (~np.isfinite(coherence) | (coherence < 0) | (coherence > 1))):
                    _fail("COHERENCE_INVALID", "coherence must be finite in [0,1] for valid observations")
                result["coherence"] = _readonly(coherence)
            if self._variance is not None:
                variance = np.asarray(self._variance[:] if self._variance.ndim == 1 else self._variance[:, y0:y1, x0:x1], dtype=np.float64)
                _validate_variance(variance, self.uncertainty_reference_pixel, row_start=y0, column_start=x0)
                result["variance_m2"] = _readonly(variance)
            self._unchanged()
            return result
        except (OSError, ValueError, FloatingPointError, OverflowError) as exc:
            if isinstance(exc, NativeSBASIOError):
                raise
            raise NativeSBASIOError("TILE_READ_FAILED", "cannot read the requested tile within its numeric contract") from exc


def _numeric_array(value, name, kinds, shape=None):
    try:
        result = np.asarray(value)
        if result.dtype.kind not in kinds:
            _fail("DATASET_TYPE", f"{name} has an unsupported dtype")
        if shape is not None and result.shape != shape:
            _fail("DATASET_SHAPE", f"{name} must have shape {shape}")
        if kinds == "b" or name == "components":
            return result
        with np.errstate(over="raise", invalid="raise", under="ignore"):
            converted = np.asarray(result, dtype=np.float64)
        if np.any(np.isfinite(result) & (result != 0) & (converted == 0)):
            _fail("NUMERIC_RANGE", f"{name} underflows float64 storage")
        return converted
    except (ValueError, TypeError, FloatingPointError, OverflowError) as exc:
        if isinstance(exc, NativeSBASIOError):
            raise
        raise NativeSBASIOError("NUMERIC_RANGE", f"{name} cannot be represented by its storage dtype") from exc


class NativeStackWriter:
    """Atomic streaming writer with exact, ordered spatial-window coverage.

    Each window contains every interferogram. windows() describes the complete
    schedule, adapted to max_tile_bytes. write_window must follow that schedule
    exactly; gaps, overlap, duplicates and caught write errors prevent publication.
    Closing an incomplete or cancelled context removes its unpublished temporary
    file. No full raster is allocated and no source is modified.
    """

    def __init__(self, path, dates, pairs, shape, *, time_basis,
                 tile_shape=(32, 128), wavelength_m=None, keep=None,
                 has_components=False, has_coherence=False,
                 variance_m2=None, covariance_m2=None, variance_per_pixel=False,
                 uncertainty_reference_pixel=None, metadata=None,
                 max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES,
                 max_header_bytes=DEFAULT_MAX_HEADER_BYTES,
                 max_tile_bytes=DEFAULT_MAX_TILE_BYTES,
                 max_covariance_bytes=DEFAULT_MAX_COVARIANCE_BYTES,
                 max_axis=DEFAULT_MAX_AXIS, max_index=DEFAULT_MAX_INDEX,
                 before_publish=None):
        self.path = _path(path)
        if os.path.lexists(self.path):
            _fail("OUTPUT_EXISTS", "native stack output already exists")
        self.max_output_bytes = _positive_limit(max_output_bytes, "max_output_bytes")
        self.max_header_bytes = _positive_limit(max_header_bytes, "max_header_bytes")
        self.max_tile_bytes = _positive_limit(max_tile_bytes, "max_tile_bytes")
        self.max_covariance_bytes = _positive_limit(max_covariance_bytes, "max_covariance_bytes")
        self.max_index = min(_positive_limit(max_index, "max_index"), DEFAULT_MAX_INDEX)
        self.max_axis = _positive_limit(max_axis, "max_axis")
        if before_publish is not None and not callable(before_publish):
            _fail("CALLBACK_INVALID", "before_publish must be callable")
        self.before_publish = before_publish
        self.dates = _dates(dates, time_basis, min(self.max_index, self.max_header_bytes // 256))
        self.pairs = _pairs(pairs, len(self.dates), min(self.max_index, self.max_header_bytes // 512))
        self.header_bytes = validate_header_limits(len(self.dates), len(self.pairs),
            max_header_bytes=self.max_header_bytes, max_index=self.max_index)
        self.shape = tuple(shape) if isinstance(shape, (tuple, list)) else ()
        validate_shape_limits(self.shape, max_logical_bytes=self.max_output_bytes,
            bytes_per_value=8, max_axis=self.max_axis, max_index=self.max_index)
        if len(self.shape) != 3 or self.shape[0] != len(self.pairs):
            _fail("DATASET_SHAPE", "shape must be (interferograms, height, width)")
        if any(type(flag) is not bool for flag in (has_components, has_coherence, variance_per_pixel)):
            _fail("DATASET_TYPE", "optional dataset declarations must be boolean")
        if (not isinstance(tile_shape, (tuple, list)) or len(tile_shape) != 2
                or any(type(v) is not int or v < 1 for v in tile_shape)):
            _fail("TILE_BOUNDS_INVALID", "tile_shape must contain two positive integers")
        self.time_basis = time_basis
        self.wavelength_m = _wavelength(wavelength_m, required=False)
        self.has_components, self.has_coherence = has_components, has_coherence
        self.variance_per_pixel = variance_per_pixel
        self.keep = (np.ones(len(self.pairs), dtype=bool) if keep is None else
                     _numeric_array(keep, "keep", "b", (len(self.pairs),)))
        if sum((variance_m2 is not None, covariance_m2 is not None, variance_per_pixel)) > 1:
            _fail("UNCERTAINTY_CONFLICT", "shared variance, covariance and pixel variance are mutually exclusive")
        self.uncertainty_reference_pixel = None
        if variance_m2 is not None or covariance_m2 is not None or variance_per_pixel:
            self.uncertainty_reference_pixel = _uncertainty_reference(uncertainty_reference_pixel, self.shape)
        elif uncertainty_reference_pixel is not None:
            _fail("UNCERTAINTY_REFERENCE_UNEXPECTED", "a covariance reference requires supplied uncertainty")
        self.variance_m2 = (None if variance_m2 is None else
                           _numeric_array(variance_m2, "variance", "fiu", (len(self.pairs),)))
        if self.variance_m2 is not None:
            _validate_variance(self.variance_m2, self.uncertainty_reference_pixel)
        self.covariance_m2 = (None if covariance_m2 is None else
                             _covariance(covariance_m2, len(self.pairs), self.max_covariance_bytes))
        self.metadata, self._metadata_json = _metadata({} if metadata is None else metadata)
        if set(self.metadata) & _RESERVED:
            _fail("METADATA_INVALID", "custom metadata must not override native contract attributes")
        self.stored_bytes_per_value = 9 + 8 * sum((has_components, has_coherence, variance_per_pixel))
        self.logical_output_bytes = (math.prod(self.shape) * self.stored_bytes_per_value
            + len(self.dates) * 40 + len(self.pairs) * 17
            + (len(self.pairs) * 8 if self.variance_m2 is not None else 0)
            + (len(self.pairs)**2 * 8 if self.covariance_m2 is not None else 0))
        if self.logical_output_bytes > self.max_output_bytes:
            _fail("DATASET_LIMIT", "combined native dataset bytes exceed max_output_bytes")
        self.tile_bytes_per_value = 32 + 16 * sum((has_components, has_coherence, variance_per_pixel))
        max_pixels = self.max_tile_bytes // (len(self.pairs) * self.tile_bytes_per_value)
        if max_pixels < 1:
            _fail("TILE_LIMIT", "all IFGs at one pixel exceed max_tile_bytes")
        columns = min(tile_shape[1], self.shape[2], max_pixels)
        rows = min(tile_shape[0], self.shape[1], max_pixels // columns)
        self.tile_shape = (rows, columns)
        self._columns = (self.shape[2] + columns - 1) // columns
        self.window_count = ((self.shape[1] + rows - 1) // rows) * self._columns
        self._written = 0
        self._file = self._temporary = None
        self._failed = False
        self._used = False

    def windows(self):
        rows, columns = self.tile_shape
        for y0 in range(0, self.shape[1], rows):
            for x0 in range(0, self.shape[2], columns):
                yield y0, min(y0 + rows, self.shape[1]), x0, min(x0 + columns, self.shape[2])

    def __enter__(self):
        if self._used:
            _fail("WRITER_ALREADY_USED", "a streaming writer cannot be reopened")
        self._used = True
        h5py = _h5py()
        try:
            if os.path.lexists(self.path):
                _fail("OUTPUT_EXISTS", "native stack output already exists")
            parent = self.path.parent
            existing = parent
            while not existing.exists():
                existing = existing.parent
            # Chunk index/metadata and compression expansion headroom.
            estimate = self.logical_output_bytes + self.window_count * self.shape[0] * 1024 + 1024**2
            if shutil.disk_usage(existing).free < estimate:
                _fail("OUTPUT_DISK_LIMIT", "insufficient disk for the conservative streaming output estimate")
            parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".native-sbas-", suffix=".h5", dir=parent)
            os.close(fd)
            self._temporary = Path(temporary)
            self._file = h5py.File(self._temporary, "w")
            stream = self._file
            stream.attrs.update(SCHEMA_VERSION=SCHEMA_VERSION, LOS_POSITIVE="toward_satellite",
                PAIR_CONVENTION="secondary-minus-first", TIME_BASIS=self.time_basis,
                SPATIAL_REFERENCE_APPLIED=0, UNIT="m", METADATA_JSON=self._metadata_json)
            if self.wavelength_m is not None:
                stream.attrs["WAVELENGTH"] = self.wavelength_m
            if self.uncertainty_reference_pixel is not None:
                stream.attrs.update(UNCERTAINTY_DOMAIN="referenced_ifg",
                    UNCERTAINTY_CONTRAST="target-minus-reference",
                    UNCERTAINTY_REF_Y=self.uncertainty_reference_pixel[0],
                    UNCERTAINTY_REF_X=self.uncertainty_reference_pixel[1])
            stream.create_dataset("dates", data=np.asarray(self.dates, dtype="S40"))
            stream.create_dataset("pairs", data=self.pairs)
            stream.create_dataset("keep", data=self.keep)
            chunks = (1, *self.tile_shape)
            datasets = {"displacement": ("f8", np.nan), "valid": ("?", False)}
            if self.has_components:
                datasets["components"] = ("i8", 0)
            if self.has_coherence:
                datasets["coherence"] = ("f8", np.nan)
            if self.variance_per_pixel:
                datasets["variance"] = ("f8", np.nan)
            for name, (dtype, fill) in datasets.items():
                stream.create_dataset(name, shape=self.shape, dtype=dtype, chunks=chunks,
                    compression="gzip", compression_opts=1, fillvalue=fill)
            if self.variance_m2 is not None:
                stream.create_dataset("variance", data=self.variance_m2)
            if self.covariance_m2 is not None:
                stream.create_dataset("covariance", data=self.covariance_m2)
            return self
        except BaseException:
            self.abort()
            raise

    def write_window(self, y0, y1, x0, x1, displacement_m, valid, *,
                     components=None, coherence=None, variance_m2=None):
        if self._file is None:
            _fail("WRITER_CLOSED", "open the writer before writing a window")
        if self._failed:
            _fail("WRITER_FAILED", "an earlier window failure prevents publication")
        try:
            row, column = divmod(self._written, self._columns)
            ey, ex = row * self.tile_shape[0], column * self.tile_shape[1]
            expected = (ey, min(ey + self.tile_shape[0], self.shape[1]),
                        ex, min(ex + self.tile_shape[1], self.shape[2]))
            if (self._written >= self.window_count or any(type(v) is not int for v in (y0, y1, x0, x1))
                    or (y0, y1, x0, x1) != expected):
                _fail("WINDOW_COVERAGE_INVALID", "write the exact next window from windows(), without gaps or overlap")
            shape = (self.shape[0], y1 - y0, x1 - x0)
            arrays = {"displacement": _numeric_array(displacement_m, "displacement", "fiu", shape),
                      "valid": _numeric_array(valid, "valid", "b", shape)}
            if np.any(arrays["valid"] & ~np.isfinite(arrays["displacement"])):
                _fail("OBSERVATION_NONFINITE", "valid displacement observations must be finite")
            for name, value, present, kinds in (
                    ("components", components, self.has_components, "iu"),
                    ("coherence", coherence, self.has_coherence, "fiu"),
                    ("variance", variance_m2, self.variance_per_pixel, "fiu")):
                if (value is not None) != present:
                    _fail("DATASET_MISSING", f"{name} window presence disagrees with the writer declaration")
                if present:
                    arrays[name] = _numeric_array(value, name, kinds, shape)
            if self.has_components and (np.any(arrays["components"] < 0)
                    or np.any(arrays["components"] > np.iinfo(np.int64).max)):
                _fail("COMPONENTS_INVALID", "components must be nonnegative signed-64-bit integers")
            if self.has_coherence:
                values = arrays["coherence"]
                if np.any(arrays["valid"] & (~np.isfinite(values) | (values < 0) | (values > 1))):
                    _fail("COHERENCE_INVALID", "coherence must be finite in [0,1] on valid observations")
            if self.variance_per_pixel:
                _validate_variance(arrays["variance"], self.uncertainty_reference_pixel,
                                   row_start=y0, column_start=x0)
            for name, values in arrays.items():
                self._file[name][:, y0:y1, x0:x1] = values
            self._written += 1
        except BaseException:
            self._failed = True
            raise

    def abort(self):
        if self._file is not None:
            self._file.close()
            self._file = None
        if self._temporary is not None:
            self._temporary.unlink(missing_ok=True)
            self._temporary = None

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is not None:
                return False
            if self._failed:
                _fail("WRITER_FAILED", "an earlier window failure prevents publication")
            if self._file is None or self._written != self.window_count:
                _fail("WINDOW_COVERAGE_INCOMPLETE", "every scheduled window must be written before publication")
            self._file.flush()
            self._file.close()
            self._file = None
            if self._temporary.stat().st_size > self.max_output_bytes:
                _fail("OUTPUT_BYTE_LIMIT", "actual HDF5 output exceeds max_output_bytes")
            with self._temporary.open("r+b") as stream:
                os.fsync(stream.fileno())
            if self.before_publish is not None:
                self.before_publish(self._temporary)
            try:
                os.link(self._temporary, self.path)
            except FileExistsError as exc:
                raise NativeSBASIOError("OUTPUT_EXISTS", "native stack output was concurrently created") from exc
        except OSError as exc:
            raise NativeSBASIOError("OUTPUT_WRITE_FAILED", "could not publish the streaming native stack") from exc
        finally:
            self.abort()
        return False


def create_native_stack(path, dates, pairs, displacement_m, valid, *, time_basis,
                        wavelength_m=None, keep=None, variance_m2=None, covariance_m2=None,
                        uncertainty_reference_pixel=None, components=None, coherence=None, metadata=None,
                        tile_shape=(32, 128), max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES,
                        max_header_bytes=DEFAULT_MAX_HEADER_BYTES, max_tile_bytes=DEFAULT_MAX_TILE_BYTES,
                        max_covariance_bytes=DEFAULT_MAX_COVARIANCE_BYTES,
                        max_axis=DEFAULT_MAX_AXIS, max_index=DEFAULT_MAX_INDEX) -> Path:
    """Write existing arrays through the streaming contract without copying a stack.

    Supplied covariance describes target-minus-reference contrasts at the bound
    uncertainty_reference_pixel, not independent raw pixels. Window validation
    preserves the same sign, units, masks and uncertainty contract as StackReader.
    """
    arrays = {}
    for name, value, kinds in (("displacement", displacement_m, "fiu"), ("valid", valid, "b"),
                              ("components", components, "iu"), ("coherence", coherence, "fiu"),
                              ("variance", variance_m2, "fiu")):
        if value is None:
            if name in ("displacement", "valid"):
                _fail("DATASET_MISSING", f"{name} is required")
            continue
        try:
            array = np.asarray(value)
        except (ValueError, TypeError) as exc:
            raise NativeSBASIOError("DATASET_TYPE", f"{name} must be a rectangular array") from exc
        if array.dtype.kind not in kinds:
            _fail("DATASET_TYPE", f"{name} has an unsupported dtype")
        arrays[name] = array
    shape = arrays["displacement"].shape
    if len(shape) != 3:
        _fail("DATASET_SHAPE", "displacement must have shape (M,H,W)")
    for name in ("valid", "components", "coherence"):
        if name in arrays and arrays[name].shape != shape:
            _fail("DATASET_SHAPE", f"{name} must match displacement shape")
    if "variance" in arrays and arrays["variance"].shape not in ((shape[0],), shape):
        _fail("DATASET_SHAPE", "variance must have shape (M,) or (M,H,W)")
    pixel_variance = "variance" in arrays and arrays["variance"].ndim == 3
    with NativeStackWriter(path, dates, pairs, shape, time_basis=time_basis, tile_shape=tile_shape,
            wavelength_m=wavelength_m, keep=keep, has_components=components is not None,
            has_coherence=coherence is not None, variance_per_pixel=pixel_variance,
            variance_m2=arrays.get("variance") if not pixel_variance else None,
            covariance_m2=covariance_m2, uncertainty_reference_pixel=uncertainty_reference_pixel,
            metadata=metadata, max_output_bytes=max_output_bytes, max_header_bytes=max_header_bytes,
            max_tile_bytes=max_tile_bytes, max_covariance_bytes=max_covariance_bytes,
            max_axis=max_axis, max_index=max_index) as writer:
        for y0, y1, x0, x1 in writer.windows():
            selection = (slice(None), slice(y0, y1), slice(x0, x1))
            writer.write_window(y0, y1, x0, x1, arrays["displacement"][selection], arrays["valid"][selection],
                components=arrays["components"][selection] if components is not None else None,
                coherence=arrays["coherence"][selection] if coherence is not None else None,
                variance_m2=arrays["variance"][selection] if pixel_variance else None)
    return writer.path

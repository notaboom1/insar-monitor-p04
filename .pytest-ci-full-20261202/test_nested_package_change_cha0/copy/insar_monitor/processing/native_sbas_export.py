"""Bounded exports of verified native SBAS products, never science acceptance.

CSV retains float64 precision and explicit pixel/epoch/status labels. The MintPy
profile exports its documented float32 datasets for data interoperability only:
https://mintpy.readthedocs.io/en/latest/api/data_structure/
Pinned MintPy b9bc62148e0f9b592bd3344f36ab524638164590, objects/stack.py
179-184 and 296-367 permits an absent bperp; timeseries2velocity.py 159-163
defines velocity UNIT=m/year. Unknown baselines, geometry and acquisition times
are deliberately absent. This module neither imports nor runs MintPy.
"""
from __future__ import annotations

from contextlib import contextmanager
import csv
from datetime import date
import hashlib
import math
import os
from pathlib import Path
import shutil
import stat
import tempfile

import numpy as np

from ..artifact_helpers import new_json
from .native_sbas_workflow import ENGINE_ID, STATUS_CODES, verify_native_sbas_output

CSV_FIELDS = ("row", "col", "epoch", "time_basis", "los_m", "los_std_m",
              "velocity_m_per_year", "velocity_std_m_per_year", "status", "scientific_readiness")
MINTPY_SOURCE_COMMIT = "b9bc62148e0f9b592bd3344f36ab524638164590"
MAX_EXPORT_BYTES = 32 * 1024**3
MAX_EXPORT_VALUES = 500_000_000
MAX_TILE_BYTES = 32 * 1024**2
TILE_ROWS = 32
TILE_COLUMNS = 256


class NativeSBASExportError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


def _fail(code, message):
    raise NativeSBASExportError(code, message)


def _path(value):
    try:
        path = Path(value).absolute()
        if "\x00" in str(path) or any(p.is_symlink() for p in (path, *path.parents)):
            _fail("EXPORT_PATH_UNSAFE", "export and source paths must not contain NUL or traverse symlinks")
        return path
    except (TypeError, ValueError, OSError) as exc:
        if isinstance(exc, NativeSBASExportError):
            raise
        raise NativeSBASExportError("EXPORT_PATH_UNSAFE", "invalid export or source path") from exc


def _stamp(path):
    value = path.stat()
    if not stat.S_ISREG(value.st_mode):
        _fail("EXPORT_INPUT_INVALID", "source receipt and product must be regular files")
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns


def _hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024**2), b""):
            digest.update(chunk)
    return digest.hexdigest()


@contextmanager
def _source(run_directory):
    root = _path(run_directory)
    receipt, product = root / "run.json", root / "native_sbas.h5"
    paths = (receipt, product)
    try:
        for path in paths:
            _path(path)
        original = tuple(_stamp(path) for path in paths)

        def unchanged():
            if any(path.is_symlink() for path in paths) or tuple(_stamp(path) for path in paths) != original:
                _fail("EXPORT_INPUT_CHANGED", "source receipt or product changed during export")

        verified = verify_native_sbas_output(root)
        report = verified["run"]
        unchanged()
        shape = report["shape"]
        dimensions = tuple(shape[key] for key in ("epochs", "height", "width"))
        if (any(type(x) is not int or x < 1 for x in dimensions) or not 2 <= dimensions[0] <= 256
                or any(x > 100_000 for x in dimensions[1:])
                or math.prod(dimensions) > MAX_EXPORT_VALUES):
            _fail("EXPORT_SIZE_LIMIT", "product dimensions exceed the bounded export profile")
        counts = report["pixel_counts"]
        if (set(counts) != set(STATUS_CODES) or any(type(x) is not int or x < 0 for x in counts.values())
                or sum(counts.values()) != dimensions[1] * dimensions[2]
                or counts["REFERENCE_ANCHOR"] != 1 or not counts["SOLVED"]):
            _fail("EXPORT_INPUT_INVALID", "pixel counts do not describe a completed native product")
        source_metadata = {"run_json_sha256": _hash(receipt), "product_sha256": report["product"]["sha256"],
                           "engine": report["engine"], "config_sha256": report["config_sha256"]}
        import h5py
        with h5py.File(product, "r") as file:
            expected = {"timeseries": dimensions, "timeseriesStd": dimensions,
                        "velocity": dimensions[1:], "velocityStd": dimensions[1:], "status": dimensions[1:]}
            for name, expected_shape in expected.items():
                link = file.get(name, getlink=True)
                if not isinstance(link, h5py.HardLink):
                    _fail("EXPORT_INPUT_INVALID", "exported datasets must be local hard links")
                ds = file[name]
                if (not isinstance(ds, h5py.Dataset) or ds.shape != expected_shape
                        or ds.is_virtual or ds.external or ds.dtype.kind not in ("iu" if name == "status" else "f")):
                    _fail("EXPORT_INPUT_INVALID", "exported datasets have incompatible shape, dtype or storage")
                properties = ds.id.get_create_plist()
                if any(properties.get_filter(i)[0] not in (1, 2, 3, 32000)
                       for i in range(properties.get_nfilters())):
                    _fail("EXPORT_INPUT_INVALID", "unsupported dataset filter")
            if (file.attrs.get("UNIT") != "m" or file.attrs.get("LOS_POSITIVE") != "toward_satellite"
                    or file.attrs.get("SCIENTIFIC_READINESS") != "NOT_VALIDATED"):
                _fail("EXPORT_INPUT_INVALID", "source units, sign or readiness contradict the export contract")
            if (report["engine"]["id"] != ENGINE_ID or file.attrs.get("ENGINE_ID") != report["engine"]["id"]
                    or file.attrs.get("ENGINE_VERSION") != report["engine"]["version"]):
                _fail("EXPORT_INPUT_INVALID", "source engine metadata disagree with the receipt")
            unchanged()
            yield root, report, file, source_metadata, unchanged
            unchanged()
    except (OSError, KeyError, TypeError) as exc:
        raise NativeSBASExportError("EXPORT_INPUT_INVALID", "cannot read the verified native source") from exc


def _target(path, root):
    target = _path(path)
    if target.resolve() == root.resolve() or root.resolve() in target.resolve().parents:
        _fail("EXPORT_INPUT_OVERLAP", "export outside the immutable source run directory")
    if os.path.lexists(target):
        _fail("EXPORT_EXISTS", "select a new export path; existing files and directories are immutable")
    return target


def _budget(target, estimate):
    if estimate > MAX_EXPORT_BYTES:
        _fail("EXPORT_SIZE_LIMIT", "estimated export exceeds the 32 GiB output bound")
    parent = target.parent
    while not parent.exists():
        parent = parent.parent
    if shutil.disk_usage(parent).free < estimate:
        _fail("EXPORT_DISK_LIMIT", "available disk is below the conservative export size estimate")


def _staging(parent, suffix):
    fd, value = tempfile.mkstemp(prefix=".native-sbas-export-", suffix=suffix, dir=parent)
    os.close(fd)
    return Path(value)


def _publish(staging, target):
    with staging.open("r+b") as stream:
        os.fsync(stream.fileno())
    try:
        os.link(staging, target)
    except FileExistsError as exc:
        raise NativeSBASExportError("EXPORT_EXISTS", "another writer created the export path") from exc


def _selected_count(report, include_reference):
    if type(include_reference) is not bool:
        _fail("EXPORT_OPTION_INVALID", "include_reference must be boolean")
    return report["pixel_counts"]["SOLVED"] + (1 if include_reference else 0)


def _tiles(file, report, include_reference, *, csv_order=False):
    n, height, width = file["timeseries"].shape
    columns = min(width, TILE_COLUMNS)
    bytes_per_row = columns * ((2 * n + 2) * 8 + 8)
    rows = min(1 if csv_order else TILE_ROWS, max(1, MAX_TILE_BYTES // bytes_per_row))
    if bytes_per_row > MAX_TILE_BYTES:
        _fail("EXPORT_TILE_LIMIT", "one export tile row exceeds its memory bound")
    for y0 in range(0, height, rows):
        for x0 in range(0, width, columns):
            ys, xs = slice(y0, min(y0 + rows, height)), slice(x0, min(x0 + columns, width))
            status = file["status"][ys, xs]
            if not np.isin(status, list(STATUS_CODES.values())).all():
                _fail("EXPORT_INPUT_INVALID", "unknown native pixel status")
            selected = status == STATUS_CODES["SOLVED"]
            if include_reference:
                selected |= status == STATUS_CODES["REFERENCE_ANCHOR"]
            values = {name: np.asarray(file[name][:, ys, xs] if name.startswith("timeseries")
                                      else file[name][ys, xs], dtype=np.float64)
                      for name in ("timeseries", "timeseriesStd", "velocity", "velocityStd")}
            if not np.isfinite(values["timeseries"][:, selected]).all():
                _fail("EXPORT_INPUT_INVALID", "selected trajectories contain undefined displacement")
            for name in ("timeseriesStd", "velocity", "velocityStd"):
                data = values[name][:, selected] if name.startswith("timeseries") else values[name][selected]
                if np.isinf(data).any() or (name.endswith("Std") and np.any(data < 0)):
                    _fail("EXPORT_INPUT_INVALID", "uncertainty must be nonnegative or explicitly undefined")
            if np.any(selected & np.isnan(values["velocity"]) & np.isfinite(values["velocityStd"])):
                _fail("EXPORT_INPUT_INVALID", "an undefined velocity cannot have defined uncertainty")
            yield ys, xs, status, selected, values


def _number(value):
    return "" if np.isnan(value) else format(float(value), ".17g")


def export_native_sbas_csv(run_directory, output_path, *, include_reference=False) -> dict:
    """Export row/column/epoch trajectories with original SI units and statuses.

    Rows are ordered by row, column, epoch. Only SOLVED pixels are included by
    default. REFERENCE_ANCHOR is an algebraic gauge, not a stability observation.
    Unknown values are blank, measured zeros are retained. No sidecar is created.
    """
    with _source(run_directory) as (root, report, file, source, unchanged):
        pixels_expected = _selected_count(report, include_reference)
        target = _target(output_path, root)
        _budget(target, 4096 + pixels_expected * len(report["dates"]) * 256)
        staging = None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            staging = _staging(target.parent, ".csv")
            count = pixels = 0
            with staging.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(CSV_FIELDS)
                for ys, xs, status, selected, values in _tiles(file, report, include_reference, csv_order=True):
                    unchanged()
                    for yy, xx in zip(*np.nonzero(selected)):
                        label = "SOLVED" if status[yy, xx] == STATUS_CODES["SOLVED"] else "REFERENCE_ANCHOR"
                        pixels += 1
                        for index, epoch in enumerate(report["dates"]):
                            writer.writerow((ys.start + int(yy), xs.start + int(xx), epoch, report["time_basis"],
                                _number(values["timeseries"][index, yy, xx]),
                                _number(values["timeseriesStd"][index, yy, xx]),
                                _number(values["velocity"][yy, xx]), _number(values["velocityStd"][yy, xx]),
                                label, "NOT_VALIDATED"))
                            count += 1
                    if stream.tell() > MAX_EXPORT_BYTES:
                        _fail("EXPORT_SIZE_LIMIT", "CSV exceeded its output byte bound")
                stream.flush()
                os.fsync(stream.fileno())
            unchanged()
            if pixels != pixels_expected:
                _fail("EXPORT_INPUT_INVALID", "selected pixel count disagrees with the verified receipt")
            result = {"schema_version": "insar-native-sbas-csv-export/1", "state": "COMPLETED",
                      "path": str(target), "sha256": _hash(staging), "bytes": staging.stat().st_size,
                      "rows": count, "pixels": pixels, "include_reference": include_reference,
                      "source": source, "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False}
            unchanged()
            _publish(staging, target)
            return result
        except OSError as exc:
            raise NativeSBASExportError("EXPORT_WRITE_FAILED", "CSV could not be published") from exc
        finally:
            if staging is not None:
                staging.unlink(missing_ok=True)


def _float32(values):
    try:
        with np.errstate(over="raise", invalid="raise", under="ignore"):
            converted = values.astype(np.float32)
        if np.any(np.isfinite(values) & (values != 0) & (converted == 0)):
            _fail("EXPORT_NUMERIC_RANGE", "a nonzero value underflows the MintPy float32 profile")
        return converted
    except FloatingPointError as exc:
        raise NativeSBASExportError("EXPORT_NUMERIC_RANGE", "values exceed the MintPy float32 profile") from exc


def export_native_sbas_mintpy(run_directory, output_directory, *, include_reference=False) -> dict:
    """Export minimal MintPy-compatible UTC_DATE files, without running MintPy.

    A new directory receives atomic timeseries.h5 and velocity.h5 files, then an
    export.json COMPLETED receipt. Without that receipt, a partial directory is
    not a complete export. Uncertainty absent in the source remains NaN. Full
    covariance and trajectory standard deviations remain in the native product.
    """
    with _source(run_directory) as (root, report, file, source, unchanged):
        pixels_expected = _selected_count(report, include_reference)
        if report["time_basis"] != "UTC_DATE":
            _fail("MINTPY_TIME_BASIS_UNSUPPORTED", "this profile accepts UTC_DATE; UTC instants must not be truncated")
        try:
            dates = [date.fromisoformat(value).isoformat().replace("-", "") for value in report["dates"]]
            if any(len(value) != 8 for value in dates):
                raise ValueError("four-digit years required")
        except (ValueError, TypeError) as exc:
            raise NativeSBASExportError("MINTPY_DATE_INVALID", "dates cannot be represented as YYYYMMDD") from exc
        target = _target(output_directory, root)
        n, height, width = file["timeseries"].shape
        chunks_estimate = (n + 2) * math.ceil(height / TILE_ROWS) * math.ceil(width / TILE_COLUMNS)
        _budget(target, (n + 2) * height * width * 4 + chunks_estimate * 1024 + 4 * 1024**2)
        temporary = []
        try:
            target.mkdir(parents=True, exist_ok=False)
            for _ in range(2):
                temporary.append(_staging(target, ".h5"))
            ts_path, velocity_path = temporary
            attrs = {"LENGTH": str(height), "WIDTH": str(width), "REF_Y": str(report["reference"]["pixel"][0]),
                     "REF_X": str(report["reference"]["pixel"][1]),
                     "REF_DATE": dates[report["reference"]["epoch_index"]],
                     "START_DATE": dates[0], "END_DATE": dates[-1], "DATA_TYPE": "float32",
                     "PROCESSOR": report["engine"]["id"], "ENGINE_ID": report["engine"]["id"],
                     "ENGINE_VERSION": report["engine"]["version"], "TIME_BASIS": "UTC_DATE",
                     "LOS_POSITIVE": "toward_satellite", "SCIENTIFIC_READINESS": "NOT_VALIDATED",
                     "SCIENTIFIC_ACCEPTANCE": "False", "SOURCE_PRODUCT_SHA256": source["product_sha256"],
                     "SOURCE_RUN_SHA256": source["run_json_sha256"], "CONFIG_SHA256": source["config_sha256"],
                     "SPATIAL_COORDINATES": "PIXEL_INDEX_ONLY", "NO_DATA_VALUE": "nan",
                     "REFERENCE_STABILITY": "NOT_ESTABLISHED", "REFERENCE_INCLUDED": str(include_reference),
                     "UNCERTAINTY_MODE": report["uncertainty"]["mode"],
                     "VELOCITY_ESTIMATOR": "GLS_ON_ORIGINAL_IFG_TIME_DIFFERENCES",
                     "MINTPY_EXECUTED": "False", "EXPORT_PROFILE": "insar-native-sbas-mintpy-export/1",
                     "FORMAT_CONTRACT_MINTPY_COMMIT": MINTPY_SOURCE_COMMIT}
            if "WAVELENGTH_M" in file.attrs:
                wavelength = float(file.attrs["WAVELENGTH_M"])
                if not math.isfinite(wavelength) or wavelength <= 0:
                    _fail("EXPORT_INPUT_INVALID", "source wavelength must remain positive and finite")
                attrs["WAVELENGTH"] = str(wavelength)
            import h5py
            pixels = 0
            with h5py.File(ts_path, "w") as ts, h5py.File(velocity_path, "w") as velocity:
                ts.attrs.update(attrs, FILE_TYPE="timeseries", UNIT="m")
                velocity.attrs.update(attrs, FILE_TYPE="velocity", UNIT="m/year", DATE12=f"{dates[0]}_{dates[-1]}")
                ts.create_dataset("date", data=np.asarray(dates, dtype="S8"))
                chunks = (min(TILE_ROWS, height), min(TILE_COLUMNS, width))
                ts.create_dataset("timeseries", shape=(n, height, width), dtype="f4", fillvalue=np.nan,
                                  chunks=(1, *chunks), compression="gzip", compression_opts=1)
                for name in ("velocity", "velocityStd"):
                    velocity.create_dataset(name, shape=(height, width), dtype="f4", fillvalue=np.nan,
                                            chunks=chunks, compression="gzip", compression_opts=1)
                for ys, xs, _, selected, values in _tiles(file, report, include_reference):
                    unchanged()
                    pixels += int(np.count_nonzero(selected))
                    values["timeseries"][:, ~selected] = np.nan
                    ts["timeseries"][:, ys, xs] = _float32(values["timeseries"])
                    for name in ("velocity", "velocityStd"):
                        values[name][~selected] = np.nan
                        velocity[name][ys, xs] = _float32(values[name])
                ts.flush()
                velocity.flush()
            unchanged()
            if pixels != pixels_expected:
                _fail("EXPORT_INPUT_INVALID", "selected pixel count disagrees with the verified receipt")
            products = {name: {"sha256": _hash(path), "bytes": path.stat().st_size}
                        for name, path in (("timeseries.h5", ts_path), ("velocity.h5", velocity_path))}
            if sum(item["bytes"] for item in products.values()) > MAX_EXPORT_BYTES:
                _fail("EXPORT_SIZE_LIMIT", "HDF5 export exceeded its output byte bound")
            result = {"schema_version": "insar-native-sbas-mintpy-export/1", "state": "COMPLETED",
                      "directory": str(target), "products": products, "pixels": pixels,
                      "include_reference": include_reference, "source": source,
                      "mintpy_contract_commit": MINTPY_SOURCE_COMMIT, "mintpy_executed": False,
                      "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
                      "limitations": ["Float32 rounding; native float64 product remains authoritative.",
                          "Only solved pixels and an optionally included algebraic reference anchor are exported.",
                          "No geometry, geocoding, perpendicular baseline or acquisition time is supplied.",
                          "Trajectory standard deviations and full covariance remain in the native product.",
                          "Velocity is our IFG-domain GLS estimate, not a MintPy time-series regression.",
                          "Compatibility is limited to the documented data layout, not every MintPy command."]}
            unchanged()
            _publish(ts_path, target / "timeseries.h5")
            _publish(velocity_path, target / "velocity.h5")
            new_json(target / "export.json", result)
            return result
        except FileExistsError as exc:
            raise NativeSBASExportError("EXPORT_EXISTS", "another writer created an export artifact") from exc
        except OSError as exc:
            raise NativeSBASExportError("EXPORT_WRITE_FAILED", "MintPy-profile export could not be published") from exc
        finally:
            for path in temporary:
                path.unlink(missing_ok=True)

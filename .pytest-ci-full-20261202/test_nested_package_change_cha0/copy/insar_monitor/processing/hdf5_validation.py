"""Bounded semantic checks for MintPy HDF5 products.

These checks validate declared products and record descriptive coherence and
temporal-closure diagnostics. They never promote scientific readiness.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

import numpy as np
from .launch_contract import canonical_sha256

_DATE = re.compile(r"^20\d{6}$")
_PRODUCTS = {
    "ifgram_stack": ("inputs/ifgramStack.h5", "ifgramStack"),
    "timeseries": ("timeseries.h5", "timeseries"),
    "velocity": ("velocity.h5", "velocity"),
    "temporal_coherence": ("temporalCoherence.h5", "temporalCoherence"),
    "mask": ("maskTempCoh.h5", "mask"),
    "geometry": ("inputs/geometryRadar.h5", "geometry"),
}
_FLOAT = "f"


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("ascii", errors="strict").strip("\x00 ")
    if isinstance(value, np.bytes_):
        return bytes(value).decode("ascii", errors="strict").strip("\x00 ")
    if isinstance(value, np.ndarray) and value.shape == ():
        return _text(value.item())
    return str(value).strip()


def _date(value: Any) -> str:
    result = _text(value).replace("-", "")
    if not _DATE.fullmatch(result):
        raise ValueError(f"invalid YYYYMMDD date value: {result!r}")
    return result


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tiles(height: int, width: int, itemsize: int, max_tile_bytes: int):
    max_items = max(1, max_tile_bytes // max(1, itemsize))
    tile_width = min(width, max_items)
    tile_height = max(1, min(height, max_items // max(1, tile_width)))
    for y0 in range(0, height, tile_height):
        y1 = min(height, y0 + tile_height)
        for x0 in range(0, width, tile_width):
            yield slice(y0, y1), slice(x0, min(width, x0 + tile_width))


def _fill_value(attrs: Mapping[str, Any]) -> float | None:
    for key in ("NO_DATA_VALUE", "NODATA_VALUE", "NODATA"):
        if key in attrs:
            try:
                value = float(_text(attrs[key]))
            except (TypeError, ValueError):
                continue
            return value
    return None


def _dataset_nodata(dataset: Any, file_attrs: Mapping[str, Any]) -> float | None:
    value = _fill_value(dataset.attrs)
    return value if value is not None else _fill_value(file_attrs)


def _valid_numeric(values: np.ndarray, nodata: float | None) -> np.ndarray:
    valid = np.isfinite(values)
    if nodata is not None and math.isfinite(nodata):
        valid &= values != nodata
    return valid


def _read_dates(dataset: Any) -> list[str]:
    if dataset.ndim == 1:
        values = dataset[()]
        result = []
        for item in values:
            text = _text(item)
            if "_" in text:
                left, right = text.split("_", 1)
                result.append(f"{_date(left)}_{_date(right)}")
            else:
                result.append(_date(item))
        return result
    if dataset.ndim == 2 and dataset.shape[1] == 2:
        return [f"{_date(row[0])}_{_date(row[1])}" for row in dataset[()]]
    raise ValueError("date dataset must be a 1-D date list or an m by 2 pair list")


def _expected_scope_issues(scope: Mapping[str, Any]) -> list[dict[str, str]]:
    issues = []
    required = ("dates", "pairs", "grid", "reference_date", "reference_pixel",
                "units", "mask_rule_sha256", "orbit_direction")
    for key in required:
        if key not in scope or scope[key] is None:
            issues.append({"severity": "BLOCKED", "code": "EXPECTED_SCOPE_UNSET",
                           "message": f"expected scope field {key!r} is required"})
    grid = scope.get("grid")
    if isinstance(grid, Mapping):
        for key in ("length", "width", "coordinate_mode"):
            if grid.get(key) is None:
                issues.append({"severity": "BLOCKED", "code": "EXPECTED_GRID_UNSET",
                               "message": f"expected grid field {key!r} is required"})
    pixel = scope.get("reference_pixel")
    if isinstance(pixel, Mapping) and (pixel.get("x") is None or pixel.get("y") is None):
        issues.append({"severity": "BLOCKED", "code": "REFERENCE_PIXEL_UNSET",
                       "message": "expected reference pixel x/y must be frozen before validation"})
    mask_hash = scope.get("mask_rule_sha256")
    if mask_hash is not None and (not isinstance(mask_hash, str)
                                  or not re.fullmatch(r"[0-9a-fA-F]{64}", mask_hash)):
        issues.append({"severity": "BLOCKED", "code": "MASK_RULE_HASH_INVALID",
                       "message": "mask_rule_sha256 must identify a frozen rule by SHA-256"})
    return issues


def _connected_cycle_basis(pairs: Sequence[tuple[str, str]]) -> tuple[list[list[tuple[int, int]]], int]:
    """Return a deterministic signed fundamental cycle basis and component count."""
    vertices = sorted({date for pair in pairs for date in pair})
    parent = {item: item for item in vertices}

    def find(value: str) -> str:
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    tree: dict[str, list[tuple[str, int, int]]] = {item: [] for item in vertices}
    cycles: list[list[tuple[int, int]]] = []
    for edge_index, (left, right) in enumerate(pairs):
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left
            tree[left].append((right, edge_index, 1))
            tree[right].append((left, edge_index, -1))
            continue
        queue: list[tuple[str, list[tuple[int, int]]]] = [(left, [])]
        seen = {left}
        path: list[tuple[int, int]] | None = None
        for node, steps in queue:
            if node == right:
                path = steps
                break
            for neighbor, idx, sign in tree[node]:
                if neighbor not in seen:
                    seen.add(neighbor)
                    queue.append((neighbor, steps + [(idx, sign)]))
        if path is None:
            continue
        # Close the path from right back to left along this ascending-date edge.
        cycles.append(path + [(edge_index, -1)])
    components = len({find(item) for item in vertices})
    return cycles, components


def _verify_lineage(work: Path, receipt_path: Path | None,
                    issues: list[dict[str, str]]) -> dict[str, Any]:
    record_path = work / "mintpy-execution-record.json"
    lineage: dict[str, Any] = {"status": "BLOCKED", "execution_record": str(record_path),
                               "launch_receipt": None, "output_hashes_verified": False}
    if not record_path.is_file():
        issues.append({"severity": "BLOCKED", "code": "EXECUTION_RECORD_MISSING",
                       "message": "mintpy-execution-record.json is required for output lineage"})
        return lineage
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        issues.append({"severity": "FAIL", "code": "EXECUTION_RECORD_INVALID",
                       "message": f"execution record is unreadable: {type(exc).__name__}"})
        return lineage
    if not isinstance(record, dict):
        issues.append({"severity": "FAIL", "code": "EXECUTION_RECORD_INVALID",
                       "message": "execution record must be a JSON object"})
        return lineage
    if record.get("status") != "SUCCEEDED":
        issues.append({"severity": "BLOCKED", "code": "EXECUTION_NOT_SUCCEEDED",
                       "message": "execution record status must be SUCCEEDED"})
    process = record.get("process")
    process = process if isinstance(process, dict) else {}
    if (process.get("returncode") != 0 or process.get("timed_out") is not False
            or process.get("cancelled") is not False or process.get("process_tree_stopped") is not True):
        issues.append({"severity": "BLOCKED", "code": "PROCESS_RECEIPT_INCOMPLETE",
                       "message": "process record must prove zero exit, no timeout/cancel, and stopped process tree"})
    recorded_receipt = record.get("launch_receipt")
    if not isinstance(recorded_receipt, str) or not recorded_receipt:
        issues.append({"severity": "BLOCKED", "code": "LAUNCH_RECEIPT_MISSING",
                       "message": "execution record does not name its launch receipt"})
        return lineage
    selected_receipt = Path(receipt_path) if receipt_path is not None else Path(recorded_receipt or "")
    if not recorded_receipt or not selected_receipt.is_file():
        issues.append({"severity": "BLOCKED", "code": "LAUNCH_RECEIPT_MISSING",
                       "message": "the exact MintPy launch receipt referenced by the execution record is unavailable"})
        return lineage
    try:
        if Path(recorded_receipt).resolve() != selected_receipt.resolve():
            raise ValueError("supplied receipt path differs from execution record")
        receipt = json.loads(selected_receipt.read_text(encoding="utf-8"))
        if not isinstance(receipt, dict):
            raise ValueError("launch receipt must be a JSON object")
        if not isinstance(receipt.get("inputs"), list) or not isinstance(receipt.get("evidence_files"), list):
            raise ValueError("launch receipt input/evidence fingerprints must be lists")
        stored_hash = receipt.get("receipt_sha256")
        body = dict(receipt)
        body.pop("receipt_sha256", None)
        from .launch_contract import canonical_sha256
        if (receipt.get("adapter") != "mintpy" or receipt.get("status") != "READY_TO_LAUNCH"
                or not stored_hash or canonical_sha256(body) != stored_hash
                or record.get("launch_receipt_sha256") != stored_hash):
            raise ValueError("launch receipt identity/hash does not match the execution record")
        engine = receipt.get("engine")
        declared = engine.get("declared") if isinstance(engine, dict) else None
        build_digest = declared.get("build_digest") if isinstance(declared, dict) else None
        if not isinstance(build_digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", build_digest):
            raise ValueError("declared engine build digest is missing or invalid")
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        issues.append({"severity": "FAIL", "code": "LAUNCH_RECEIPT_INVALID",
                       "message": f"launch receipt lineage is invalid: {str(exc)}"})
        return lineage
    outputs = record.get("outputs")
    artifacts = outputs.get("artifacts") if isinstance(outputs, dict) else None
    artifacts = artifacts if isinstance(artifacts, dict) else {}
    hashes_ok = True
    for relative, _kind in _PRODUCTS.values():
        path = work / relative
        expected_hash = artifacts.get(relative)
        if not path.is_file() or not expected_hash:
            hashes_ok = False
            issues.append({"severity": "BLOCKED", "code": "OUTPUT_HASH_MISSING",
                           "message": f"execution record lacks a hash for {relative}"})
        elif _sha256(path) != expected_hash:
            hashes_ok = False
            issues.append({"severity": "FAIL", "code": "OUTPUT_HASH_MISMATCH",
                           "message": f"current output bytes differ from execution record for {relative}"})
    lineage.update({"status": "VERIFIED" if hashes_ok else "BLOCKED",
                    "launch_receipt": str(selected_receipt.resolve()),
                    "launch_receipt_sha256": stored_hash,
                    "execution_record_sha256": _sha256(record_path),
                    "engine_build_digest": build_digest,
                    "input_fingerprint_count": len(receipt.get("inputs", [])),
                    "evidence_fingerprint_count": len(receipt.get("evidence_files", [])),
                    "output_hashes_verified": hashes_ok})
    if not receipt.get("inputs") or not receipt.get("evidence_files"):
        issues.append({"severity": "BLOCKED", "code": "INPUT_LINEAGE_EMPTY",
                       "message": "launch receipt must bind input and evidence fingerprints"})
        lineage["status"] = "BLOCKED"
    return lineage


def validate_mintpy_hdf5_products(work_directory: Path, expected_scope: Mapping[str, Any], *,
                                  launch_receipt_path: Path | None = None,
                                  max_tile_bytes: int = 8 * 1024 * 1024) -> dict[str, Any]:
    """Inspect MintPy products in bounded tiles and emit a non-scientific report.

    ``expected_scope`` must be frozen independently of these outputs. Missing
    expectations produce BLOCKED checks rather than inferred defaults. Coherence
    and phase closure are descriptive only; this function has no science thresholds.
    """
    root = Path(work_directory).resolve()
    issues = _expected_scope_issues(expected_scope)
    if isinstance(max_tile_bytes, bool) or not isinstance(max_tile_bytes, int) or max_tile_bytes <= 0:
        issues.append({"severity": "BLOCKED", "code": "TILE_BUDGET_INVALID",
                       "message": "max_tile_bytes must be a positive integer"})
        max_tile_bytes = 1
    product_paths = {key: root / relative for key, (relative, _kind) in _PRODUCTS.items()}
    product_hashes: dict[str, str] = {}
    for key, path in product_paths.items():
        if not path.is_file() or path.stat().st_size <= 0:
            issues.append({"severity": "BLOCKED", "code": "HDF5_PRODUCT_MISSING",
                           "message": f"required product is missing or empty: {path.relative_to(root)}"})
        else:
            product_hashes[str(path.relative_to(root)).replace("\\", "/")] = _sha256(path)
    lineage = _verify_lineage(root, launch_receipt_path, issues)

    try:
        import h5py
    except ImportError:
        issues.append({"severity": "BLOCKED", "code": "H5PY_RUNTIME_MISSING",
                       "message": "install the project hdf5 extra (h5py) in the validation runtime"})
        return _report(root, issues, product_hashes, lineage, None, None)
    if any(not path.is_file() or path.stat().st_size <= 0 for path in product_paths.values()):
        return _report(root, issues, product_hashes, lineage, None, None)

    checks: dict[str, Any] = {"expected_scope_sha256": canonical_sha256(expected_scope),
                              "datasets": {}, "metadata": {}, "support": {},
                              "coherence": {"status": "BLOCKED"},
                              "temporal_phase_closure": {"status": "BLOCKED"}}
    try:
        handles = {key: h5py.File(path, "r") for key, path in product_paths.items()}
    except (OSError, ValueError) as exc:
        for handle in locals().get("handles", {}).values():
            handle.close()
        issues.append({"severity": "FAIL", "code": "HDF5_OPEN_FAILED",
                       "message": f"one or more products cannot be opened as HDF5: {type(exc).__name__}"})
        return _report(root, issues, product_hashes, lineage, checks, None)

    def close_handles() -> None:
        for handle in handles.values():
            handle.close()

    try:
        scope_dates = [_date(value) for value in expected_scope.get("dates", [])]
        expected_pairs = []
        for item in expected_scope.get("pairs", []):
            if len(item) != 2:
                raise ValueError("each expected pair must contain two acquisition dates")
            left, right = _date(item[0]), _date(item[1])
            if left >= right:
                raise ValueError("expected IFG pairs must be chronologically ordered")
            expected_pairs.append((left, right))
        if len(set(scope_dates)) != len(scope_dates) or scope_dates != sorted(scope_dates):
            raise ValueError("expected acquisition dates must be unique and sorted")
        if len(set(expected_pairs)) != len(expected_pairs):
            raise ValueError("expected IFG pairs must be unique")
    except (TypeError, ValueError) as exc:
        issues.append({"severity": "BLOCKED", "code": "EXPECTED_DATE_SCOPE_INVALID",
                       "message": str(exc)})
        close_handles()
        return _report(root, issues, product_hashes, lineage, checks, None)

    grid = expected_scope.get("grid") if isinstance(expected_scope.get("grid"), Mapping) else {}
    expected_length, expected_width = grid.get("length"), grid.get("width")
    if (isinstance(expected_length, bool) or not isinstance(expected_length, int)
            or isinstance(expected_width, bool) or not isinstance(expected_width, int)
            or expected_length <= 0 or expected_width <= 0):
        issues.append({"severity": "BLOCKED", "code": "EXPECTED_GRID_INVALID",
                       "message": "expected grid length/width must be positive integers"})
        close_handles()
        return _report(root, issues, product_hashes, lineage, checks, None)
    shape2d = (expected_length, expected_width)

    def issue(severity: str, code: str, message: str) -> None:
        issues.append({"severity": severity, "code": code, "message": message})

    def file_metadata(key: str, file_type: str) -> dict[str, Any]:
        handle = handles[key]
        attrs = handle.attrs
        missing = [name for name in ("FILE_TYPE", "LENGTH", "WIDTH") if name not in attrs]
        if missing:
            issue("FAIL", "ROOT_METADATA_MISSING", f"{key}: missing root attributes {missing}")
        actual_type = _text(attrs["FILE_TYPE"]) if "FILE_TYPE" in attrs else None
        if actual_type and actual_type.casefold() != file_type.casefold():
            issue("FAIL", "FILE_TYPE_MISMATCH", f"{key}: FILE_TYPE={actual_type!r}, expected {file_type!r}")
        try:
            length = int(attrs.get("LENGTH", -1))
            width = int(attrs.get("WIDTH", -1))
        except (TypeError, ValueError):
            length, width = -1, -1
        if (length, width) != shape2d:
            issue("FAIL", "GRID_SHAPE_MISMATCH", f"{key}: LENGTH/WIDTH={(length, width)}, expected {shape2d}")
        direction = _text(attrs.get("ORBIT_DIRECTION", "")).upper()
        expected_direction = str(expected_scope.get("orbit_direction", "")).upper()
        if direction and expected_direction and direction != expected_direction:
            issue("FAIL", "ORBIT_DIRECTION_MISMATCH", f"{key}: ORBIT_DIRECTION={direction!r}, expected {expected_direction!r}")
        elif not direction and key in {"ifgram_stack", "timeseries", "geometry"}:
            issue("BLOCKED", "ORBIT_DIRECTION_METADATA_MISSING", f"{key}: ORBIT_DIRECTION is absent")
        return {"file_type": actual_type, "length": length, "width": width,
                "orbit_direction": direction,
                "coordinates": _text(attrs.get("COORDINATES", "")),
                "epsg": _text(attrs.get("EPSG", "")) or None,
                "x_first": attrs.get("X_FIRST"), "y_first": attrs.get("Y_FIRST"),
                "x_step": attrs.get("X_STEP"), "y_step": attrs.get("Y_STEP"),
                "unit": _text(attrs.get("UNIT", "")) or None,
                "no_data_value": attrs.get("NO_DATA_VALUE")}

    for key, (_, file_type) in _PRODUCTS.items():
        checks["metadata"][key] = file_metadata(key, file_type)
    checks["metadata"]["coordinate_mode_expected"] = grid.get("coordinate_mode")
    if grid.get("coordinate_mode") == "GEOCODED":
        ts_attrs = handles["timeseries"].attrs
        expected_epsg = grid.get("epsg")
        if expected_epsg is None or "EPSG" not in ts_attrs:
            issue("BLOCKED", "CRS_EXPECTATION_MISSING", "geocoded validation requires expected EPSG and output EPSG metadata")
        elif str(_text(ts_attrs["EPSG"])) != str(expected_epsg):
            issue("FAIL", "CRS_MISMATCH", f"output EPSG {_text(ts_attrs['EPSG'])!r} differs from expected {expected_epsg!r}")
        for name in ("X_FIRST", "Y_FIRST", "X_STEP", "Y_STEP"):
            if grid.get(name.lower()) is None or name not in ts_attrs:
                issue("BLOCKED", "GRID_TRANSFORM_MISSING", f"geocoded validation requires expected and observed {name}")
            else:
                actual, expected = float(ts_attrs[name]), float(grid[name.lower()])
                if not math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-12):
                    issue("FAIL", "GRID_TRANSFORM_MISMATCH", f"{name} differs from the frozen expected grid")
    elif grid.get("coordinate_mode") == "RADAR":
        for name in ("latitude", "longitude"):
            if name not in handles["geometry"]:
                issue("FAIL", "GEOMETRY_DATASET_MISSING", f"radar geometry lacks /{name}")
    else:
        issue("BLOCKED", "COORDINATE_MODE_UNSET", "coordinate_mode must be RADAR or GEOCODED")

    def require_dataset(file_key: str, name: str, ndim: int | tuple[int, ...],
                        dtype_kinds: str) -> Any | None:
        handle = handles[file_key]
        if name not in handle or not isinstance(handle[name], h5py.Dataset):
            issue("FAIL", "DATASET_MISSING", f"{file_key}: required dataset /{name} is missing")
            return None
        dataset = handle[name]
        accepted_ndim = (ndim,) if isinstance(ndim, int) else ndim
        if dataset.ndim not in accepted_ndim or dataset.shape is None or any(size <= 0 for size in dataset.shape):
            issue("FAIL", "DATASET_SHAPE_INVALID", f"{file_key}/{name}: expected non-empty {accepted_ndim}-D dataset, got {dataset.shape}")
        if dataset.dtype.kind not in dtype_kinds:
            issue("FAIL", "DATASET_DTYPE_INVALID", f"{file_key}/{name}: dtype {dataset.dtype} is not in {dtype_kinds!r}")
        checks["datasets"][f"{file_key}/{name}"] = {"shape": list(dataset.shape or ()),
                                                     "dtype": str(dataset.dtype),
                                                     "chunks": list(dataset.chunks) if dataset.chunks else None}
        return dataset

    def require_float32(file_key: str, name: str, dataset: Any | None) -> None:
        if dataset is not None and not (dataset.dtype.kind == "f" and dataset.dtype.itemsize == 4):
            issue("FAIL", "DATASET_DTYPE_INVALID",
                  f"{file_key}/{name}: MintPy contract expects float32, got {dataset.dtype}")

    stack = handles["ifgram_stack"]
    require_dataset("ifgram_stack", "date", (1, 2), "OSU")
    # MintPy's documented ifgramStack date axis is (m, 2); enforce it below while
    # allowing a documented pair-encoded one-dimensional string representation.
    if "date" in stack and isinstance(stack["date"], h5py.Dataset):
        date_dataset = stack["date"]
        if not ((date_dataset.ndim == 2 and date_dataset.shape[1] == 2)
                or date_dataset.ndim == 1):
            issue("FAIL", "PAIR_DATE_SHAPE_INVALID", f"ifgramStack/date shape must be (m,2), got {date_dataset.shape}")
        try:
            actual_pair_labels = _read_dates(date_dataset)
        except (TypeError, ValueError, UnicodeError) as exc:
            actual_pair_labels = []
            issue("FAIL", "PAIR_DATE_VALUES_INVALID", str(exc))
    else:
        actual_pair_labels = []
    expected_pair_labels = [f"{a}_{b}" for a, b in expected_pairs]
    if len(set(actual_pair_labels)) != len(actual_pair_labels):
        issue("FAIL", "PAIR_DATES_DUPLICATE", "ifgramStack/date contains duplicate pair IDs")
    if set(actual_pair_labels) != set(expected_pair_labels):
        issue("FAIL", "PAIR_SET_MISMATCH", "ifgramStack/date pairs differ from the frozen expected graph")
    if len(actual_pair_labels) != len(expected_pair_labels):
        issue("FAIL", "PAIR_COUNT_MISMATCH", "ifgramStack/date pair count differs from the expected graph")

    pair_count = len(actual_pair_labels)
    unwrap = require_dataset("ifgram_stack", "unwrapPhase", 3, _FLOAT)
    coherence = require_dataset("ifgram_stack", "coherence", 3, _FLOAT)
    components = require_dataset("ifgram_stack", "connectComponent", 3, "iu")
    drop_ifgram = require_dataset("ifgram_stack", "dropIfgram", 1, "biu")
    stack_bperp = require_dataset("ifgram_stack", "bperp", 1, _FLOAT)
    for name, dataset in (("unwrapPhase", unwrap), ("coherence", coherence),
                          ("bperp", stack_bperp)):
        require_float32("ifgram_stack", name, dataset)
    if components is not None and not (components.dtype.kind == "i" and components.dtype.itemsize == 2):
        issue("FAIL", "DATASET_DTYPE_INVALID",
              f"ifgram_stack/connectComponent: MintPy contract expects int16, got {components.dtype}")
    for name, dataset in (("unwrapPhase", unwrap), ("coherence", coherence),
                          ("connectComponent", components)):
        if dataset is not None and dataset.shape != (pair_count, *shape2d):
            issue("FAIL", "IFGRAM_SHAPE_MISMATCH", f"ifgramStack/{name} has shape {dataset.shape}, expected {(pair_count, *shape2d)}")
    if stack_bperp is not None and stack_bperp.shape != (pair_count,):
        issue("FAIL", "BASELINE_SHAPE_MISMATCH", f"ifgramStack/bperp has shape {stack_bperp.shape}, expected {(pair_count,)}")
    if drop_ifgram is not None and drop_ifgram.shape != (pair_count,):
        issue("FAIL", "DROP_IFGRAM_SHAPE_MISMATCH", "dropIfgram length must match the pair axis")
    kept = np.ones(pair_count, dtype=bool)
    if drop_ifgram is not None and drop_ifgram.shape == (pair_count,):
        values = np.asarray(drop_ifgram[()])
        if np.any((values != 0) & (values != 1)):
            issue("FAIL", "DROP_IFGRAM_VALUES_INVALID", "dropIfgram values must be boolean/0/1")
        kept = values.astype(bool)
    checks["datasets"]["ifgram_stack/kept_pair_count"] = int(np.count_nonzero(kept))

    ts_dates = require_dataset("timeseries", "date", 1, "OSU")
    ts = require_dataset("timeseries", "timeseries", 3, _FLOAT)
    ts_bperp = require_dataset("timeseries", "bperp", 1, _FLOAT)
    require_float32("timeseries", "timeseries", ts)
    require_float32("timeseries", "bperp", ts_bperp)
    actual_dates: list[str] = []
    if ts_dates is not None:
        try:
            actual_dates = [_date(item) for item in ts_dates[()]]
        except (TypeError, ValueError, UnicodeError) as exc:
            issue("FAIL", "TIMESERIES_DATES_INVALID", str(exc))
    if actual_dates != scope_dates:
        issue("FAIL", "ACQUISITION_DATES_MISMATCH", "timeseries/date differs from the frozen acquisition dates/order")
    if ts is not None and ts.shape != (len(scope_dates), *shape2d):
        issue("FAIL", "TIMESERIES_SHAPE_MISMATCH", f"timeseries dataset has shape {ts.shape}, expected {(len(scope_dates), *shape2d)}")
    if ts_bperp is not None and ts_bperp.shape != (len(scope_dates),):
        issue("FAIL", "TIMESERIES_BASELINE_SHAPE_MISMATCH", "timeseries/bperp length must match acquisition dates")
    ts_unit = _text(handles["timeseries"].attrs.get("UNIT", "")).casefold()
    expected_unit = _text((expected_scope.get("units") or {}).get("timeseries", "")).casefold()
    if not ts_unit or not expected_unit:
        issue("BLOCKED", "TIMESERIES_UNIT_UNSET", "timeseries UNIT and frozen expected unit are required")
    elif ts_unit != expected_unit:
        issue("FAIL", "TIMESERIES_UNIT_MISMATCH", f"timeseries UNIT={ts_unit!r}, expected {expected_unit!r}")
    ref_date_value = _text(handles["timeseries"].attrs.get("REF_DATE", ""))
    expected_ref_date = expected_scope.get("reference_date")
    if not ref_date_value or expected_ref_date is None:
        issue("BLOCKED", "REFERENCE_DATE_UNSET", "observed and frozen REF_DATE are required")
    else:
        try:
            if _date(ref_date_value) != _date(expected_ref_date):
                issue("FAIL", "REFERENCE_DATE_MISMATCH", "timeseries REF_DATE differs from frozen temporal reference")
        except ValueError as exc:
            issue("FAIL", "REFERENCE_DATE_INVALID", str(exc))
    ref_pixel = expected_scope.get("reference_pixel") or {}
    try:
        ref_x = int(handles["timeseries"].attrs["REF_X"])
        ref_y = int(handles["timeseries"].attrs["REF_Y"])
    except (KeyError, TypeError, ValueError):
        ref_x = ref_y = -1
        issue("BLOCKED", "OUTPUT_REFERENCE_PIXEL_MISSING", "timeseries REF_X/REF_Y attributes are required")
    if (ref_x, ref_y) != (ref_pixel.get("x"), ref_pixel.get("y")):
        issue("FAIL", "REFERENCE_PIXEL_MISMATCH", "timeseries REF_X/REF_Y differ from the frozen reference pixel")
    if not (0 <= ref_x < expected_width and 0 <= ref_y < expected_length):
        issue("FAIL", "REFERENCE_PIXEL_OUT_OF_BOUNDS", "timeseries reference pixel lies outside the declared grid")
    if expected_ref_date is not None and actual_dates:
        try:
            normalized_ref_date = _date(expected_ref_date)
            if normalized_ref_date not in actual_dates:
                issue("FAIL", "REFERENCE_DATE_NOT_IN_STACK", "frozen reference date is not an acquisition in the output stack")
            elif (ts is not None and ts.shape == (len(scope_dates), *shape2d)
                  and 0 <= ref_x < expected_width and 0 <= ref_y < expected_length):
                reference_index = actual_dates.index(normalized_ref_date)
                reference_value = float(np.asarray(ts[reference_index, ref_y, ref_x]).item())
                if not math.isfinite(reference_value) or reference_value != 0.0:
                    issue("FAIL", "REFERENCE_PIXEL_VALUE_INVALID", "value at declared REF_DATE/REF_X/REF_Y must be finite zero")
        except ValueError as exc:
            issue("FAIL", "REFERENCE_DATE_INVALID", str(exc))

    velocity = require_dataset("velocity", "velocity", 2, _FLOAT)
    require_float32("velocity", "velocity", velocity)
    if velocity is not None and velocity.shape != shape2d:
        issue("FAIL", "VELOCITY_SHAPE_MISMATCH", f"velocity shape {velocity.shape}, expected {shape2d}")
    velocity_unit = _text(handles["velocity"].attrs.get("UNIT", "")).casefold().replace(" ", "")
    expected_velocity_unit = _text((expected_scope.get("units") or {}).get("velocity", "")).casefold().replace(" ", "")
    if not velocity_unit or not expected_velocity_unit:
        issue("BLOCKED", "VELOCITY_UNIT_UNSET", "velocity UNIT and frozen expected unit are required")
    elif velocity_unit != expected_velocity_unit:
        issue("FAIL", "VELOCITY_UNIT_MISMATCH", f"velocity UNIT={velocity_unit!r}, expected {expected_velocity_unit!r}")
    for key in ("REF_DATE", "REF_X", "REF_Y"):
        if _text(handles["velocity"].attrs.get(key, "")) != _text(handles["timeseries"].attrs.get(key, "")):
            issue("FAIL", "VELOCITY_REFERENCE_MISMATCH", f"velocity and timeseries {key} metadata differ")

    temporal = require_dataset("temporal_coherence", "temporalCoherence", 2, _FLOAT)
    mask = require_dataset("mask", "mask", 2, "biu")
    if temporal is not None and temporal.shape != shape2d:
        issue("FAIL", "TEMPORAL_COHERENCE_SHAPE_MISMATCH", "temporal coherence grid differs from expected grid")
    if mask is not None and mask.shape != shape2d:
        issue("FAIL", "MASK_SHAPE_MISMATCH", "mask grid differs from expected grid")
    require_float32("temporal_coherence", "temporalCoherence", temporal)

    tc_count = 0
    tc_sum = 0.0
    tc_min = math.inf
    tc_max = -math.inf
    tc_out_of_range = False
    if temporal is not None and temporal.shape == shape2d:
        tc_nodata = _dataset_nodata(temporal, handles["temporal_coherence"].attrs)
        for ys, xs in _tiles(expected_length, expected_width, temporal.dtype.itemsize, max_tile_bytes):
            block = np.asarray(temporal[ys, xs])
            valid = _valid_numeric(block, tc_nodata)
            if np.any(valid):
                values = block[valid]
                tc_count += int(values.size)
                tc_sum += float(np.sum(values, dtype=np.float64))
                tc_min = min(tc_min, float(np.min(values)))
                tc_max = max(tc_max, float(np.max(values)))
                tc_out_of_range |= bool(np.any((values < 0) | (values > 1)))
        if tc_count == 0:
            issue("FAIL", "TEMPORAL_COHERENCE_SUPPORT_EMPTY", "temporalCoherence has no finite values")
        if tc_out_of_range:
            issue("FAIL", "TEMPORAL_COHERENCE_RANGE_INVALID", "temporalCoherence values must be in [0,1]")

    geo_datasets: dict[str, Any] = {}
    for name in ("height", "latitude", "longitude", "incidenceAngle", "azimuthAngle"):
        geo_datasets[name] = require_dataset("geometry", name, 2, _FLOAT)
        require_float32("geometry", name, geo_datasets[name])
        if geo_datasets[name] is not None and geo_datasets[name].shape != shape2d:
            issue("FAIL", "GEOMETRY_SHAPE_MISMATCH", f"geometry/{name} grid differs from expected grid")

    support_summary = {"mask_pixels": 0, "timeseries_valid_pixels_per_date": [],
                       "ifgram_valid_pixels_per_pair": [], "geometry_finite_pixels": {}}
    coherence_stats: list[dict[str, Any]] = []
    mask_ds = mask
    if mask_ds is not None and mask_ds.shape == shape2d:
        mask_pixels = 0
        mask_valid = True
        for ys, xs in _tiles(expected_length, expected_width, mask_ds.dtype.itemsize, max_tile_bytes):
            block = np.asarray(mask_ds[ys, xs])
            if np.any((block != 0) & (block != 1)):
                mask_valid = False
            mask_pixels += int(np.count_nonzero(block == 1))
        support_summary["mask_pixels"] = mask_pixels
        if not mask_valid:
            issue("FAIL", "MASK_NOT_BINARY", "maskTempCoh/mask must contain only boolean/0/1 values")
        if mask_pixels == 0:
            issue("FAIL", "MASK_SUPPORT_EMPTY", "maskTempCoh contains no included pixel")

    if ts is not None and ts.shape == (len(scope_dates), *shape2d) and mask_ds is not None and mask_ds.shape == shape2d:
        ts_nodata = _dataset_nodata(ts, handles["timeseries"].attrs)
        for frame in range(len(scope_dates)):
            count = 0
            for ys, xs in _tiles(expected_length, expected_width, ts.dtype.itemsize, max_tile_bytes):
                values = np.asarray(ts[frame, ys, xs])
                valid = _valid_numeric(values, ts_nodata) & (np.asarray(mask_ds[ys, xs]) == 1)
                count += int(np.count_nonzero(valid))
            support_summary["timeseries_valid_pixels_per_date"].append({"date": scope_dates[frame], "count": count})
            if count == 0:
                issue("FAIL", "TIMESERIES_SUPPORT_EMPTY", f"no finite masked time-series support for {scope_dates[frame]}")

    if (unwrap is not None and coherence is not None and components is not None
            and unwrap.shape == (pair_count, *shape2d)
            and coherence.shape == (pair_count, *shape2d)
            and components.shape == (pair_count, *shape2d)):
        unw_nodata = _dataset_nodata(unwrap, stack.attrs)
        coh_nodata = _dataset_nodata(coherence, stack.attrs)
        total_coh_count = 0
        total_coh_sum = 0.0
        total_coh_min = math.inf
        total_coh_max = -math.inf
        for index, label in enumerate(actual_pair_labels):
            valid_support = 0
            coh_count = 0
            coh_sum = 0.0
            coh_min = math.inf
            coh_max = -math.inf
            coherence_range_bad = False
            component_bad = False
            for ys, xs in _tiles(expected_length, expected_width,
                                 max(unwrap.dtype.itemsize, coherence.dtype.itemsize,
                                     components.dtype.itemsize), max_tile_bytes):
                phase_block = np.asarray(unwrap[index, ys, xs])
                coh_block = np.asarray(coherence[index, ys, xs])
                cc_block = np.asarray(components[index, ys, xs])
                finite_phase = _valid_numeric(phase_block, unw_nodata)
                finite_coh = _valid_numeric(coh_block, coh_nodata)
                if np.any(cc_block < 0):
                    component_bad = True
                in_range = (coh_block >= 0.0) & (coh_block <= 1.0)
                if np.any(finite_coh & ~in_range):
                    coherence_range_bad = True
                usable_coh = coh_block[finite_coh]
                if usable_coh.size:
                    coh_count += int(usable_coh.size)
                    coh_sum += float(np.sum(usable_coh, dtype=np.float64))
                    coh_min = min(coh_min, float(np.min(usable_coh)))
                    coh_max = max(coh_max, float(np.max(usable_coh)))
                valid_support += int(np.count_nonzero(finite_phase & finite_coh & (cc_block > 0)))
            if component_bad:
                issue("FAIL", "CONNECT_COMPONENT_NEGATIVE", f"negative component label in IFG {label}")
            if coherence_range_bad:
                issue("FAIL", "COHERENCE_RANGE_INVALID", f"coherence outside [0,1] in IFG {label}")
            support_summary["ifgram_valid_pixels_per_pair"].append({
                "pair": label, "count": valid_support, "kept": bool(kept[index]) if index < len(kept) else None})
            if kept[index] and valid_support == 0:
                issue("FAIL", "IFGRAM_SUPPORT_EMPTY", f"no finite connected-component support for kept IFG {label}")
            if coh_count:
                total_coh_count += coh_count
                total_coh_sum += coh_sum
                total_coh_min = min(total_coh_min, coh_min)
                total_coh_max = max(total_coh_max, coh_max)
            coherence_stats.append({"pair": label, "finite_count": coh_count,
                                    "valid_unwrapped_component_support": valid_support,
                                    "min": coh_min if coh_count else None,
                                    "max": coh_max if coh_count else None,
                                    "mean": coh_sum / coh_count if coh_count else None})
        checks["coherence"] = {
            "status": "DESCRIPTIVE_ONLY" if total_coh_count else "BLOCKED",
            "interpretation": "No acceptance threshold applied; values are schema/range/support diagnostics only.",
            "unit": "dimensionless",
            "finite_sample_count": total_coh_count,
            "minimum": total_coh_min if total_coh_count else None,
            "maximum": total_coh_max if total_coh_count else None,
            "mean": total_coh_sum / total_coh_count if total_coh_count else None,
            "per_pair": coherence_stats,
            "temporal_coherence": {
                "status": "DESCRIPTIVE_ONLY" if tc_count else "BLOCKED",
                "finite_count": tc_count,
                "minimum": tc_min if tc_count else None,
                "maximum": tc_max if tc_count else None,
                "mean": tc_sum / tc_count if tc_count else None,
                "acceptance_threshold_applied": False}}

        cycle_pairs = [tuple(label.split("_", 1)) for label in actual_pair_labels]
        cycles, component_count = _connected_cycle_basis(cycle_pairs)
        checks["temporal_phase_closure"] = {
            "status": "BLOCKED", "method": "deterministic fundamental cycles over actual IFG date pairs",
            "graph_component_count": component_count, "diagnostic_cycle_count": len(cycles),
            "cycles": [], "interpretation": "Descriptive wrapped residual and integer-closure diagnostics only; no threshold applied."}
        if component_count != 1:
            issue("FAIL", "IFGRAM_GRAPH_DISCONNECTED", f"actual HDF5 pair graph has {component_count} components")
        if not cycles:
            checks["temporal_phase_closure"]["status"] = "NOT_APPLICABLE"
            checks["temporal_phase_closure"]["reason"] = "the exact IFG graph contains no independent loop"
        elif len(cycle_pairs) == pair_count:
            all_cycle_support = True
            for cycle_index, cycle in enumerate(cycles):
                missing_kept = [edge_idx for edge_idx, _ in cycle
                                if edge_idx >= len(kept) or not kept[edge_idx]]
                if missing_kept:
                    all_cycle_support = False
                    checks["temporal_phase_closure"]["cycles"].append({
                        "cycle_index": cycle_index, "status": "BLOCKED",
                        "reason": "one or more cycle edges are marked dropIfgram"})
                    continue
                abs_hist = np.zeros(360, dtype=np.int64)
                integer_hist: dict[str, int] = defaultdict(int)
                valid_count = 0
                abs_sum = 0.0
                abs_max = 0.0
                for ys, xs in _tiles(expected_length, expected_width, unwrap.dtype.itemsize, max_tile_bytes):
                    closure: np.ndarray | None = None
                    common = None
                    for edge_idx, sign in cycle:
                        phase_block = np.asarray(unwrap[edge_idx, ys, xs], dtype=np.float64)
                        cc_block = np.asarray(components[edge_idx, ys, xs])
                        edge_valid = _valid_numeric(phase_block, unw_nodata) & (cc_block > 0)
                        common = edge_valid if common is None else (common & edge_valid)
                        signed = phase_block * sign
                        closure = signed if closure is None else closure + signed
                    if closure is None or common is None or not np.any(common):
                        continue
                    closed = closure[common]
                    turns = np.rint(closed / (2.0 * math.pi)).astype(np.int64)
                    residual = closed - turns * (2.0 * math.pi)
                    abs_residual = np.abs(residual)
                    valid_count += int(abs_residual.size)
                    abs_sum += float(np.sum(abs_residual, dtype=np.float64))
                    abs_max = max(abs_max, float(np.max(abs_residual)))
                    bins = np.minimum(359, np.floor(abs_residual * (360.0 / math.pi)).astype(np.int64))
                    abs_hist += np.bincount(bins, minlength=360)
                    values, counts = np.unique(turns, return_counts=True)
                    for value, count in zip(values.tolist(), counts.tolist()):
                        integer_hist[str(int(value))] += int(count)
                def quantile(q: float) -> float | None:
                    if not valid_count:
                        return None
                    target = max(1, math.ceil(q * valid_count))
                    index = int(np.searchsorted(np.cumsum(abs_hist), target, side="left"))
                    return min(math.pi, (index + 0.5) * math.pi / 360.0)
                if not valid_count:
                    all_cycle_support = False
                checks["temporal_phase_closure"]["cycles"].append({
                    "cycle_index": cycle_index, "status": "DESCRIPTIVE_ONLY" if valid_count else "BLOCKED",
                    "signed_edges": [{"pair": actual_pair_labels[idx], "sign": sign} for idx, sign in cycle],
                    "common_valid_pixel_count": valid_count,
                    "wrapped_residual_abs_mean_rad": abs_sum / valid_count if valid_count else None,
                    "wrapped_residual_abs_p95_rad_approx": quantile(0.95),
                    "wrapped_residual_abs_max_rad": abs_max if valid_count else None,
                    "integer_closure_cycle_histogram": dict(sorted(integer_hist.items(), key=lambda item: int(item[0])))})
            if all_cycle_support:
                checks["temporal_phase_closure"]["status"] = "DESCRIPTIVE_ONLY"
            else:
                checks["temporal_phase_closure"]["status"] = "INCOMPLETE_SUPPORT"
    support_summary["geometry_finite_pixels"] = {}
    for name, dataset in geo_datasets.items():
        if dataset is None or dataset.shape != shape2d:
            continue
        valid_count = 0
        observed_min = math.inf
        observed_max = -math.inf
        out_of_range = False
        nodata = _dataset_nodata(dataset, handles["geometry"].attrs)
        for ys, xs in _tiles(expected_length, expected_width, dataset.dtype.itemsize, max_tile_bytes):
            block = np.asarray(dataset[ys, xs])
            valid = _valid_numeric(block, nodata)
            finite = np.isfinite(block)
            if name == "latitude":
                allowed = (block >= -90) & (block <= 90)
                out_of_range |= bool(np.any(finite & ~allowed))
                valid &= allowed
            elif name == "longitude":
                allowed = (block >= -180) & (block <= 180)
                out_of_range |= bool(np.any(finite & ~allowed))
                valid &= allowed
            elif name == "incidenceAngle":
                allowed = (block >= 0) & (block <= 90)
                out_of_range |= bool(np.any(finite & ~allowed))
                valid &= allowed
            elif name == "azimuthAngle":
                allowed = (block >= -360) & (block <= 360)
                out_of_range |= bool(np.any(finite & ~allowed))
                valid &= allowed
            valid_count += int(np.count_nonzero(valid))
            if np.any(valid):
                observed_min = min(observed_min, float(np.min(block[valid])))
                observed_max = max(observed_max, float(np.max(block[valid])))
        support_summary["geometry_finite_pixels"][name] = {
            "count": valid_count, "minimum": observed_min if valid_count else None,
            "maximum": observed_max if valid_count else None}
        if valid_count == 0:
            issue("FAIL", "GEOMETRY_SUPPORT_EMPTY", f"geometry/{name} has no finite in-range support")
        if out_of_range:
            issue("FAIL", "GEOMETRY_RANGE_INVALID", f"geometry/{name} contains finite values outside its documented range")
    support_summary["coherence"] = {key: checks["coherence"].get(key)
                                    for key in ("finite_sample_count", "minimum", "maximum", "mean")}
    checks["support"] = support_summary
    checks["metadata"]["los_geometry_convention"] = {
        "incidence_angle": "degrees from vertical",
        "azimuth_angle": "degrees anticlockwise from north",
        "displacement_positive_direction": "toward platform per MintPy convention; not independently validated by file inspection"}
    checks["metadata"]["reference"] = {
        "date": ref_date_value or None, "x": ref_x if ref_x >= 0 else None,
        "y": ref_y if ref_y >= 0 else None,
        "date_count": len(actual_dates), "pair_count": pair_count}
    close_handles()
    return _report(root, issues, product_hashes, lineage, checks, h5py.__version__)


def _report(root: Path, issues: list[dict[str, str]], hashes: dict[str, str],
            lineage: dict[str, Any], checks: dict[str, Any] | None,
            h5py_version: str | None) -> dict[str, Any]:
    has_blocker = any(item["severity"] == "BLOCKED" for item in issues)
    has_failure = any(item["severity"] == "FAIL" for item in issues)
    structural = "BLOCKED" if has_blocker else "FAIL" if has_failure else "PASS"
    status = ("BLOCKED" if structural == "BLOCKED" else
              "STRUCTURAL_VALIDATION_FAILED" if structural == "FAIL" else
              "STRUCTURAL_VALIDATION_COMPLETE")
    return {
        "schema_version": "1.0",
        "kind": "MINTPY_HDF5_SEMANTIC_DIAGNOSTIC_NOT_SCIENCE_ACCEPTED",
        "status": status,
        "structural_check_status": structural,
        "scientific_readiness": "NOT_VALIDATED",
        "scientific_acceptance": False,
        "work_directory": str(root),
        "h5py_version": h5py_version,
        "bounded_tile_bytes": True,
        "product_sha256": hashes,
        "lineage": lineage,
        "checks": checks,
        "issues": issues,
        "science_gate": {
            "coherence_acceptance": "NOT_EVALUATED; descriptive range/support only",
            "temporal_phase_closure_acceptance": "NOT_EVALUATED; per-pixel loop diagnostics only",
            "reason": "No independent scoped evaluator or approved numeric acceptance policy is invoked here."}
    }

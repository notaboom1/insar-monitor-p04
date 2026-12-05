"""Native, tiled SBAS workflow for prepared unwrapped interferograms.

The engine performs numerical inversion, not SAR preprocessing or scientific
acceptance. Supplied covariance describes the *spatially referenced* IFGs.
No atmosphere, reference-motion or integer-cycle correction is inferred.
"""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import platform
import shutil
import time
from typing import Any, Callable

import numpy as np

from ..artifact_helpers import new_json, protect_output
from .native_sbas import fit_linear_velocity, fundamental_cycle_closures, invert_pixel
from .native_sbas_io import StackReader, validate_header_limits, validate_shape_limits

IMPLEMENTED = True
ENGINE_ID = "insar-native-sbas"
ENGINE_VERSION = "0.2.0"
STATUS_CODES = {"NO_DATA": 0, "SOLVED": 1, "REFERENCE_ANCHOR": 2,
                "DISCONNECTED": 3, "ILL_CONDITIONED": 4}
JULIAN_YEAR_SECONDS = 365.25 * 86400.0


def _engine_fingerprint() -> dict[str, Any]:
    """Return a reproducible identity for the SBAS source and numerical runtime."""
    source_paths = (Path(__file__), Path(__file__).with_name("native_sbas_io.py"),
        Path(__file__).with_name("native_sbas.py"), Path(__file__).with_name("native_sbas_sparse.py"),
        Path(__file__).with_name("native_sbas_corrections.py"))
    source_hashes = {}
    for path in source_paths:
        before = path.stat()
        if path.is_symlink() or not path.is_file() or before.st_size <= 0 or before.st_size > 16 * 1024**2:
            raise NativeSBASWorkflowError("ENGINE_FINGERPRINT_INVALID", "SBAS source file is unavailable or outside its size limit")
        payload = path.read_bytes()
        after = path.stat()
        if (len(payload) != before.st_size or
                (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
            raise NativeSBASWorkflowError("ENGINE_FINGERPRINT_CHANGED", "SBAS source changed while its identity was calculated")
        source_hashes[path.name] = hashlib.sha256(payload).hexdigest()
    runtime = {}
    for name in ("numpy", "scipy", "h5py"):
        try:
            runtime[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            runtime[name] = "NOT_INSTALLED"
    core = {"algorithm": "sha256-canonical-engine-source-manifest-v1",
        "source_sha256": source_hashes,
        "runtime": runtime}
    canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return {**core, "sha256": hashlib.sha256(canonical).hexdigest()}


def _valid_engine_fingerprint(value: Any) -> bool:
    if not isinstance(value, dict) or value.get("algorithm") != "sha256-canonical-engine-source-manifest-v1":
        return False
    allowed = {"algorithm", "source_sha256", "runtime", "sha256"}
    if "id" in value or "version" in value:
        allowed |= {"id", "version"}
    if set(value) != allowed or not isinstance(value.get("source_sha256"), dict) or not isinstance(value.get("runtime"), dict):
        return False
    digest = value.get("sha256")
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        return False
    core = {key: value[key] for key in ("algorithm", "source_sha256", "runtime")}
    canonical = json.dumps(core, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest() == digest


class NativeSBASWorkflowError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


@dataclass(frozen=True)
class NativeSBASConfig:
    reference_pixel: tuple[int, int]
    reference_epoch: int | str
    uncertainty_mode: str
    mask_policy: str = "auto"
    component_policy: str = "same_reference"
    coherence_min: float | None = None
    max_condition: float = 1e8
    tile_rows: int = 8
    tile_columns: int = 128
    max_tile_bytes: int = 128 * 1024 * 1024
    max_header_bytes: int = 64 * 1024 * 1024
    max_covariance_bytes: int = 256 * 1024 * 1024
    max_solver_bytes: int = 256 * 1024 * 1024
    max_covariance_solves: int = 4096
    solver_max_iterations: int = 10000
    max_input_bytes: int = 32 * 1024**3
    max_output_bytes: int = 32 * 1024**3
    timeout_seconds: float = 3600.0
    store_residuals: bool = True
    store_covariance: bool = False
    solver_backend: str = "auto"
    correction_files: tuple[str, ...] = ()

    def __post_init__(self):
        pixel = self.reference_pixel
        if (not isinstance(pixel, (tuple, list)) or len(pixel) != 2
                or any(type(x) is not int or x < 0 for x in pixel)):
            raise NativeSBASWorkflowError("REFERENCE_PIXEL_INVALID", "expected two nonnegative integer indices")
        object.__setattr__(self, "reference_pixel", tuple(pixel))
        if not (type(self.reference_epoch) is int and self.reference_epoch >= 0
                or isinstance(self.reference_epoch, str) and self.reference_epoch):
            raise NativeSBASWorkflowError("REFERENCE_EPOCH_INVALID", "expected an index or exact input epoch label")
        if self.uncertainty_mode not in ("none", "residual_iid", "provided"):
            raise NativeSBASWorkflowError("UNCERTAINTY_MODE_INVALID", "choose none, residual_iid or provided")
        if self.mask_policy not in ("auto", "explicit", "components", "finite_declared"):
            raise NativeSBASWorkflowError("MASK_POLICY_INVALID", "unsupported validity policy")
        if self.component_policy not in ("same_reference", "unavailable_declared"):
            raise NativeSBASWorkflowError("COMPONENT_POLICY_INVALID", "unsupported unwrap-component policy")
        if self.coherence_min is not None and (type(self.coherence_min) not in (int, float)
                or not 0 <= self.coherence_min <= 1 or not math.isfinite(self.coherence_min)):
            raise NativeSBASWorkflowError("COHERENCE_POLICY_INVALID", "coherence_min must be within [0, 1]")
        for name, upper in (("max_condition", 1e14), ("timeout_seconds", 7 * 86400)):
            value = getattr(self, name)
            if type(value) not in (int, float) or not 0 < value <= upper or not math.isfinite(value):
                raise NativeSBASWorkflowError("RESOURCE_POLICY_INVALID", f"invalid {name}")
        if self.max_condition <= 1:
            raise NativeSBASWorkflowError("CONDITION_POLICY_INVALID", "max_condition must be greater than one")
        for name, upper in (("tile_rows", 2**31 - 1), ("tile_columns", 2**31 - 1),
                            ("max_covariance_solves", 2**31 - 1),
                            ("solver_max_iterations", 2**31 - 1),
                            ("max_tile_bytes", 2 * 1024**3),
                            ("max_header_bytes", 2 * 1024**3),
                            ("max_covariance_bytes", 2 * 1024**3),
                            ("max_solver_bytes", 2 * 1024**3),
                            ("max_input_bytes", 1024**4), ("max_output_bytes", 1024**4)):
            value = getattr(self, name)
            if type(value) is not int or not 0 < value <= upper:
                raise NativeSBASWorkflowError("RESOURCE_POLICY_INVALID", f"invalid {name}")
        if type(self.store_residuals) is not bool or type(self.store_covariance) is not bool:
            raise NativeSBASWorkflowError("CONFIG_TYPE_INVALID", "storage options must be boolean")
        if self.solver_backend not in ("auto", "dense", "sparse"):
            raise NativeSBASWorkflowError("SOLVER_INVALID", "choose auto, dense or sparse")
        if (not isinstance(self.correction_files, (list, tuple))
                or any(not isinstance(p, str) or not p for p in self.correction_files)
                or len(set(self.correction_files)) != len(self.correction_files)):
            raise NativeSBASWorkflowError("CORRECTION_FILES_INVALID", "use unique correction file paths")
        object.__setattr__(self, "correction_files", tuple(self.correction_files))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def load_native_sbas_config(path: Path | str) -> NativeSBASConfig:
    source = Path(path)
    if source.stat().st_size > 1024 * 1024:
        raise NativeSBASWorkflowError("CONFIG_TOO_LARGE", "configuration exceeds 1 MiB")
    try:
        document = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        if not isinstance(document, dict):
            raise ValueError("configuration must be an object")
        return NativeSBASConfig(**document)
    except (TypeError, ValueError, UnicodeError) as exc:
        if isinstance(exc, NativeSBASWorkflowError):
            raise
        raise NativeSBASWorkflowError("CONFIG_INVALID", "configuration fields or values are invalid") from exc


def epoch_times_years(dates: tuple[str, ...], time_basis: str) -> np.ndarray:
    """Elapsed Julian years, retaining date-only precision as date-only."""
    try:
        if time_basis == "UTC_DATE":
            parsed = [date.fromisoformat(x) for x in dates]
            values = np.array([(x - parsed[0]).days / 365.25 for x in parsed], dtype=float)
        elif time_basis == "UTC_INSTANT":
            parsed = [datetime.fromisoformat(x.replace("Z", "+00:00")) for x in dates]
            if any(x.tzinfo is None or x.utcoffset() is None for x in parsed):
                raise ValueError("timezone missing")
            parsed = [x.astimezone(timezone.utc) for x in parsed]
            values = np.array([(x - parsed[0]).total_seconds() / JULIAN_YEAR_SECONDS for x in parsed])
        else:
            raise ValueError("unknown time basis")
        if len(values) < 2 or not np.all(np.isfinite(values)) or np.any(np.diff(values) <= 0):
            raise ValueError("epochs must be strictly increasing")
    except (ValueError, TypeError, OverflowError, IndexError) as exc:
        raise NativeSBASWorkflowError("TIME_AXIS_INVALID", "invalid or unordered input epoch labels") from exc
    values.setflags(write=False)
    return values


def _hash_file(path: Path, check: Callable[[], None] = lambda: None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            check()
            digest.update(chunk)
    return digest.hexdigest()


def _finite_or_nan(value):
    return np.nan if value is None else float(value)


def _diagnostic_rms(values):
    """Keep finite residuals finite even when their direct squares overflow."""
    peak = float(np.max(np.abs(values)))
    if not math.isfinite(peak):
        raise NativeSBASWorkflowError("DIAGNOSTIC_NONFINITE", "closure residual is not finite")
    result = peak * float(np.sqrt(np.mean(np.square(values / peak)))) if peak else 0.0
    if not math.isfinite(result):
        raise NativeSBASWorkflowError("DIAGNOSTIC_NONFINITE", "closure RMS is not finite")
    return result


def _tile_mask(tile, reader, config: NativeSBASConfig, reference_components=None):
    valid = np.array(tile["valid"], dtype=bool, copy=True)
    valid &= np.isfinite(tile["displacement_m"])
    valid &= reader.keep[:, None, None]
    components = tile.get("components")
    if components is not None:
        valid &= components > 0
        if reference_components is not None:
            # Always use known component labels. An opt-out never bypasses them.
            valid &= components == reference_components[:, None, None]
    if config.coherence_min is not None:
        coherence = tile.get("coherence")
        valid &= np.isfinite(coherence) & (coherence >= config.coherence_min)
    return valid


def _check_policies(reader, config: NativeSBASConfig):
    if config.mask_policy == "explicit" and not reader.has_valid_mask:
        raise NativeSBASWorkflowError("VALID_MASK_REQUIRED", "this policy requires an explicit validity mask")
    if config.mask_policy == "components" and not reader.has_components:
        raise NativeSBASWorkflowError("COMPONENT_MASK_REQUIRED", "connected-component labels are absent")
    if config.mask_policy == "auto" and not (reader.has_valid_mask or reader.has_components):
        raise NativeSBASWorkflowError("VALIDITY_UNDECLARED", "provide a mask/components or explicitly choose finite_declared")
    if config.component_policy == "same_reference" and not reader.has_components:
        raise NativeSBASWorkflowError("COMPONENTS_UNAVAILABLE", "declare unavailable components explicitly for diagnostic inversion")
    if config.coherence_min is not None and not reader.has_coherence:
        raise NativeSBASWorkflowError("COHERENCE_UNAVAILABLE", "coherence threshold requires measured coherence")
    available = reader.uncertainty_type != "NONE"
    if (config.uncertainty_mode == "provided") != available:
        raise NativeSBASWorkflowError("UNCERTAINTY_POLICY_MISMATCH", "provided uncertainty must be used explicitly; it cannot be invented or ignored")


def _connected(pairs, keep, n):
    """Exact graph connectivity without allocating a dense design matrix."""
    parent = list(range(n))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for first, second in pairs[keep]:
        first, second = find(int(first)), find(int(second))
        if first != second:
            parent[second] = first
    return len({find(i) for i in range(n)}) == 1


def _window_layout(reader, config, corrections):
    m, height, width = reader.shape
    n = len(reader.dates)
    per_pixel = (m * (48 + reader.tile_bytes_per_value) + n * 24 + 256
                 + (n * n * 16 if config.store_covariance else 0)
                 + 2 * sum(c.estimated_bytes_per_pixel for c in corrections))
    capacity = min(config.max_tile_bytes // per_pixel, reader.max_tile_values // m)
    for correction in corrections:
        if correction.uncertainty == "independent_external_variance":
            capacity = min(capacity, config.max_covariance_bytes // (m * m * 8))
    if capacity < 1:
        raise NativeSBASWorkflowError("TILE_MEMORY_LIMIT", "one pixel exceeds the declared working-buffer budget")
    columns = min(width, config.tile_columns, capacity)
    rows = min(height, config.tile_rows, max(1, capacity // columns))
    return rows, columns, per_pixel * rows * columns


def run_native_sbas(input_path: Path | str, output_directory: Path | str, *,
                    config: NativeSBASConfig, input_format: str = "native",
                    progress: Callable[[dict[str, Any]], None] | None = None,
                    cancel: Callable[[], bool] | None = None,
                    expected_input_sha256: str | None = None,
                    expected_correction_identities: dict[str, dict] | None = None) -> dict[str, Any]:
    """Invert prepared IFGs with bounded 2D I/O and optional measured corrections.

    A completed run.json publishes the product. Corrections are bound to the
    exact input file, network, units and spatial reference. Unquantified model
    error suppresses formal standard deviations instead of being treated as zero.
    """
    if not isinstance(config, NativeSBASConfig):
        raise NativeSBASWorkflowError("CONFIG_REQUIRED", "use an explicit NativeSBASConfig")
    if config.max_tile_bytes < 256:
        raise NativeSBASWorkflowError("TILE_MEMORY_LIMIT", "one pixel cannot fit the declared working-buffer budget")
    engine_fingerprint = _engine_fingerprint()
    source = Path(input_path).resolve(strict=True)
    target = Path(output_directory).absolute()
    correction_paths = [Path(p).resolve(strict=True) for p in config.correction_files]
    protect_output(target, [source, *correction_paths], new_file=False)
    if target.exists() or target.is_symlink() or target.resolve() in source.parents:
        raise NativeSBASWorkflowError("OUTPUT_NOT_NEW", "select a new output directory outside the input path")
    if not source.is_file() or source.stat().st_size > config.max_input_bytes:
        raise NativeSBASWorkflowError("INPUT_SIZE_LIMIT", "input must be a bounded regular file")
    started = datetime.now(timezone.utc).isoformat()
    tick = time.monotonic()
    deadline = tick + config.timeout_seconds

    def checkpoint():
        if cancel is not None and cancel():
            raise NativeSBASWorkflowError("CANCELLED", "native computation cancelled")
        if time.monotonic() >= deadline:
            raise NativeSBASWorkflowError("DEADLINE_EXCEEDED", "native computation exceeded its deadline")

    def emit(stage, **fields):
        checkpoint()
        if progress is not None:
            progress({"stage": stage, **fields})

    emit("VALIDATING_INPUT")
    input_hash = _hash_file(source, checkpoint)
    if expected_input_sha256 is not None and input_hash != expected_input_sha256:
        raise NativeSBASWorkflowError("VALIDATION_PROTOCOL_INPUT_CHANGED",
            "prepared SBAS input bytes changed after protocol binding")
    if expected_correction_identities is not None:
        if set(expected_correction_identities) != {str(path) for path in correction_paths}:
            raise NativeSBASWorkflowError("VALIDATION_PROTOCOL_INPUT_CHANGED",
                "prepared SBAS correction inventory differs from protocol binding")
        for path in correction_paths:
            expected = expected_correction_identities[str(path)]
            if (_hash_file(path, checkpoint) != expected.get("sha256")
                    or path.stat().st_size != expected.get("size_bytes")):
                raise NativeSBASWorkflowError("VALIDATION_PROTOCOL_INPUT_CHANGED",
                    "prepared SBAS correction bytes changed after protocol binding")
    parameters = asdict(config)
    config_hash = hashlib.sha256(json.dumps(parameters, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    with ExitStack() as contexts:
        reader = contexts.enter_context(StackReader(source, input_format=input_format,
            max_input_bytes=config.max_input_bytes, max_header_bytes=config.max_header_bytes,
            max_tile_bytes=config.max_tile_bytes, max_covariance_bytes=config.max_covariance_bytes))
        _check_policies(reader, config)
        m, height, width = reader.shape
        n = len(reader.dates)
        ry, rx = config.reference_pixel
        if ry >= height or rx >= width:
            raise NativeSBASWorkflowError("REFERENCE_PIXEL_OUTSIDE", "reference pixel is outside the raster")
        if (config.uncertainty_mode == "provided"
                and reader.uncertainty_reference_pixel != config.reference_pixel):
            raise NativeSBASWorkflowError("UNCERTAINTY_REFERENCE_MISMATCH",
                "supplied covariance belongs to another spatial reference")
        try:
            if type(config.reference_epoch) is int:
                reference_index = config.reference_epoch
            else:
                try:
                    reference_index = reader.dates.index(config.reference_epoch)
                except ValueError:
                    requested = datetime.fromisoformat(config.reference_epoch.replace("Z", "+00:00"))
                    if requested.tzinfo is None or requested.utcoffset() is None:
                        raise ValueError("UTC offset required")
                    canonical = requested.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
                    reference_index = reader.dates.index(canonical)
            if reference_index >= n:
                raise ValueError("index")
        except (ValueError, IndexError) as exc:
            raise NativeSBASWorkflowError("REFERENCE_EPOCH_UNKNOWN", "reference epoch is absent from the input") from exc
        geometry_time_contract = reader.metadata.get("geometry_time_contract")
        if geometry_time_contract is not None:
            geometry_time_contract = {**geometry_time_contract,
                "spatial_reference": {"pixel_row_column": [ry, rx],
                    "epoch_index": int(reference_index), "epoch": reader.dates[reference_index],
                    "physically_stable": "NOT_ESTABLISHED"},
                "output_contract": {"displacement_unit": "m", "velocity_unit": "m/year",
                    "los_positive": "toward_satellite", "phase_sign_conversion": "away_positive_phase_to_toward_positive_LOS",
                    "mask": "native output status==VALID and finite values",
                    "component_datum": "input connected components gate IFG support; output is relative to selected spatial and temporal reference"}}
        times = epoch_times_years(reader.dates, reader.time_basis)
        if not _connected(reader.pairs, reader.keep, n):
            raise NativeSBASWorkflowError("GLOBAL_NETWORK_DISCONNECTED", "retained IFGs do not connect every input epoch")
        corrections = []
        if correction_paths:
            from .native_sbas_corrections import (CorrectionReader, correction_grid_id,
                apply_corrections_tile, validate_correction_effects)
            grid_id = correction_grid_id(input_hash, reader.shape)
            for path in correction_paths:
                correction = contexts.enter_context(CorrectionReader(path,
                    dates=reader.dates, pairs=reader.pairs, shape=reader.shape,
                    target_stack_sha256=input_hash, grid_id=grid_id,
                    max_input_bytes=config.max_input_bytes, max_tile_bytes=config.max_tile_bytes,
                    max_covariance_bytes=config.max_covariance_bytes))
                if (expected_correction_identities is not None
                        and correction.correction_id != expected_correction_identities[str(path)].get("sha256")):
                    raise NativeSBASWorkflowError("VALIDATION_PROTOCOL_INPUT_CHANGED",
                        "loaded correction identity differs from the preregistered input bytes")
                corrections.append(correction)
            validate_correction_effects(corrections)
        effects = [c.effect_id for c in corrections]
        if len(effects) != len(set(effects)):
            raise NativeSBASWorkflowError("CORRECTION_DUPLICATE_EFFECT", "the same physical effect cannot be subtracted twice")
        prior_corrections = reader.metadata.get("corrections_applied_by_engine", {})
        if not isinstance(prior_corrections, dict):
            raise NativeSBASWorkflowError("CORRECTION_LEDGER_INVALID", "input corrections must map hashes to physical effects")
        if any(c.correction_id in prior_corrections or c.effect_id in prior_corrections.values() for c in corrections):
            raise NativeSBASWorkflowError("CORRECTION_ALREADY_APPLIED", "input already contains a requested correction")
        correction_records = [dict(path=str(c.path), sha256=c.correction_id, kind=c.kind,
            effect_id=c.effect_id, uncertainty=c.uncertainty, source_sha256=c.source_sha256,
            model=c.model) for c in corrections]
        formal_known = (not corrections or (config.uncertainty_mode == "provided"
            and all(c.uncertainty == "independent_external_variance" for c in corrections)))
        uncertainty_scope = ("conditional_on_supplied_referenced_ifg_covariance" if config.uncertainty_mode == "provided"
            else "conditional_iid_residual_model" if config.uncertainty_mode == "residual_iid" else "not_provided")
        if corrections:
            uncertainty_scope = ("conditional_on_input_and_declared_independent_external_correction_covariance"
                if formal_known else "UNQUANTIFIED_CORRECTION_UNCERTAINTY")
        rows, columns, tile_estimate = _window_layout(reader, config, corrections)
        estimate = height * width * (n * 16 + 192 + (m * 8 if config.store_residuals else 0)
                                      + (n * n * 8 if config.store_covariance else 0)) + 1024**2
        if estimate > config.max_output_bytes:
            raise NativeSBASWorkflowError("OUTPUT_SIZE_LIMIT", "estimated output exceeds the declared disk budget")
        disk_parent = target.parent
        while not disk_parent.exists():
            disk_parent = disk_parent.parent
        if shutil.disk_usage(disk_parent).free < estimate:
            raise NativeSBASWorkflowError("INSUFFICIENT_DISK", "available disk is below the conservative output estimate")
        ref_tile = reader.read_window(ry, ry + 1, rx, rx + 1)
        ref_values = ref_tile["displacement_m"][:, 0, 0].copy()
        ref_components = (ref_tile["components"][:, 0, 0].copy()
                          if ref_tile.get("components") is not None else None)
        reference_valid = _tile_mask(ref_tile, reader, config)[:, 0, 0]
        if not np.all(reference_valid[reader.keep]):
            raise NativeSBASWorkflowError("REFERENCE_INVALID", "reference must be valid in every retained IFG")
        for correction in corrections:
            anchor = correction.read_window(ry, ry + 1, rx, rx + 1, (ry, rx))
            if not np.all(anchor["valid"][:, 0, 0][reader.keep]):
                raise NativeSBASWorkflowError("CORRECTION_REFERENCE_INVALID", "correction reference is missing at a retained observation")
        from .native_sbas_sparse import SparseSBASPolicy, sparse_cycle_closures, fit_linear_velocity_sparse
        sparse_policy = SparseSBASPolicy(max_workspace_bytes=config.max_solver_bytes,
            covariance_output=("full" if config.store_covariance else "diagonal") if formal_known else "none",
            max_covariance_solves=config.max_covariance_solves, max_iterations=config.solver_max_iterations)
        dense_estimate = m * (n-1) * 32 + n*n*32 + m*64
        if reader.covariance_m2 is not None or any(c.uncertainty == "independent_external_variance" for c in corrections):
            dense_estimate += m*m*32
        sparse = config.solver_backend == "sparse" or (config.solver_backend == "auto"
            and (n > 256 or m > 512 or dense_estimate > config.max_solver_bytes))
        if config.solver_backend == "dense" and dense_estimate > config.max_solver_bytes:
            raise NativeSBASWorkflowError("SOLVER_MEMORY_LIMIT", "dense solver estimate exceeds its declared allocation budget")
        target.mkdir(parents=True, exist_ok=False)
        partial = target / "native_sbas.partial.h5"
        complete = target / "native_sbas.h5"
        counts = {name: 0 for name in STATUS_CODES}
        completed_pixels = 0
        solver_kinds = set()
        formal_timeseries_pixels = 0
        formal_velocity_pixels = 0
        try:
            import h5py
            with h5py.File(partial, "x") as output:
                output.attrs.update({"SCHEMA_VERSION": "insar-native-sbas-output/1",
                    "ENGINE_ID": ENGINE_ID, "ENGINE_VERSION": ENGINE_VERSION,
                    "ENGINE_SHA256": engine_fingerprint["sha256"],
                    "SCIENTIFIC_READINESS": "NOT_VALIDATED", "UNIT": "m",
                    "LOS_POSITIVE": "toward_satellite", "TIME_BASIS": reader.time_basis,
                    "REF_Y": ry, "REF_X": rx, "REFERENCE_INDEX": reference_index,
                    "REFERENCE_EPOCH": reader.dates[reference_index],
                    "INPUT_SHA256": input_hash, "CONFIG_SHA256": config_hash,
                    "STATUS_CODES": json.dumps(STATUS_CODES, sort_keys=True),
                    "UNCERTAINTY_MODE": config.uncertainty_mode,
                    "UNCERTAINTY_SCOPE": uncertainty_scope, "UNCERTAINTY_DOMAIN": "referenced_ifg",
                    "CROSS_PIXEL_COVARIANCE": "NOT_PROVIDED",
                    "CORRECTIONS_APPLIED_BY_ENGINE": json.dumps(correction_records, sort_keys=True),
                    "COMPLETED": False})
                if geometry_time_contract is not None:
                    output.attrs["NATIVE_GEOMETRY_TIME_CONTRACT_JSON"] = json.dumps(
                        geometry_time_contract, sort_keys=True, separators=(",", ":"),
                        ensure_ascii=False, allow_nan=False)
                output.create_dataset("dates", data=np.asarray(reader.dates, dtype="S40"))
                output.create_dataset("pairs", data=reader.pairs)
                output.create_dataset("keepIfgram", data=reader.keep)
                output.create_dataset("timeYears", data=times).attrs["UNIT"] = "year"
                if reader.wavelength_m is not None:
                    output.attrs["WAVELENGTH_M"] = reader.wavelength_m
                arrays = {}

                def dataset(name, shape, dtype="f8", fillvalue=np.nan):
                    chunks = ((1,) * (len(shape) - 2) + (rows, columns))
                    arrays[name] = output.create_dataset(name, shape=shape, dtype=dtype,
                        chunks=chunks, fillvalue=fillvalue, compression="gzip", compression_opts=1)

                dataset("timeseries", (n, height, width))
                dataset("timeseriesStd", (n, height, width))
                for name in ("velocity", "velocityStd", "condition", "residualRMS", "temporalCoherence",
                             "closureRMS", "closureMaxAbs", "networkChiSquare", "velocityChiSquare",
                             "velocityResidualRMS"):
                    dataset(name, (height, width))
                dataset("status", (height, width), "u1", 0)
                for name in ("numInvIfgram", "rank", "cycleCount", "dof", "velocityDof"):
                    dataset(name, (height, width), "i8", -1 if name in ("dof", "velocityDof") else 0)
                for name in ("dof", "velocityDof"):
                    arrays[name].attrs["SCOPE"] = "nominal_observation_minus_design_rank"
                    arrays[name].attrs["CORRECTION_FIT_DOF_ACCOUNTED"] = False
                for name in ("networkChiSquare", "velocityChiSquare"):
                    arrays[name].attrs["UNCERTAINTY_SCOPE"] = uncertainty_scope
                if config.store_residuals:
                    dataset("residual", (m, height, width))
                if config.store_covariance:
                    dataset("timeseriesCovariance", (n, n, height, width))
                for name, ds in arrays.items():
                    ds.attrs["UNIT"] = ("m^2" if name == "timeseriesCovariance"
                        else "m/year" if name in ("velocity", "velocityStd")
                        else "m" if name in ("timeseries", "timeseriesStd", "residual", "residualRMS",
                            "closureRMS", "closureMaxAbs", "velocityResidualRMS") else "1")
                for y0 in range(0, height, rows):
                    y1 = min(y0 + rows, height)
                    for x0 in range(0, width, columns):
                        checkpoint()
                        x1 = min(x0 + columns, width)
                        tile = reader.read_window(y0, y1, x0, x1)
                        valid = _tile_mask(tile, reader, config, ref_components)
                        values = tile["displacement_m"] - ref_values[:, None, None]
                        correction_tiles = [c.read_window(y0, y1, x0, x1, (ry, rx)) for c in corrections]
                        if correction_tiles:
                            values, valid, _ = apply_corrections_tile(values, valid, correction_tiles,
                                applied_ids=prior_corrections)
                        buffers = {name: np.full(ds.shape[:-2] + (y1-y0, x1-x0), ds.fillvalue, dtype=ds.dtype)
                                   for name, ds in arrays.items()}
                        for yy in range(y1 - y0):
                            for xx in range(x1 - x0):
                                checkpoint()
                                used = valid[:, yy, xx]
                                if (y0 + yy, x0 + xx) == (ry, rx):
                                    counts["REFERENCE_ANCHOR"] += 1
                                    buffers["status"][yy, xx] = STATUS_CODES["REFERENCE_ANCHOR"]
                                    for name in ("timeseries", "timeseriesStd", "velocity", "velocityStd"):
                                        buffers[name][(..., yy, xx)] = 0
                                    if config.store_covariance:
                                        buffers["timeseriesCovariance"][:, :, yy, xx] = 0
                                    continue
                                covariance = reader.covariance_m2
                                if tile.get("variance_m2") is not None:
                                    variance = tile["variance_m2"]
                                    covariance = variance if variance.ndim == 1 else variance[:, yy, xx]
                                if config.uncertainty_mode == "provided":
                                    for correction_tile in correction_tiles:
                                        extra = correction_tile.get("covariance_m2")
                                        if extra is not None:
                                            covariance = (np.diag(covariance) if covariance.ndim == 1 else covariance) + extra[yy, xx]
                                solved = invert_pixel(values[:, yy, xx], reader.pairs, n,
                                    reference_index=reference_index, valid=used, covariance_m2=covariance,
                                    uncertainty_mode=config.uncertainty_mode, max_condition=config.max_condition,
                                    backend=config.solver_backend, sparse_policy=sparse_policy if sparse else None)
                                solver_kinds.add(getattr(solved, "condition_kind", "DENSE_SVD"))
                                counts[solved.status] += 1
                                buffers["status"][yy, xx] = STATUS_CODES[solved.status]
                                buffers["numInvIfgram"][yy, xx] = np.count_nonzero(solved.used_mask)
                                buffers["rank"][yy, xx] = solved.rank
                                buffers["dof"][yy, xx] = solved.dof
                                buffers["condition"][yy, xx] = _finite_or_nan(solved.condition)
                                if solved.status != "SOLVED":
                                    continue
                                buffers["timeseries"][:, yy, xx] = solved.timeseries_m
                                buffers["timeseriesStd"][reference_index, yy, xx] = 0
                                if formal_known:
                                    diagonal = getattr(solved, "variance_m2", None)
                                    if solved.covariance_m2 is not None:
                                        diagonal = np.diag(solved.covariance_m2)
                                        if config.store_covariance:
                                            buffers["timeseriesCovariance"][:, :, yy, xx] = solved.covariance_m2
                                    if diagonal is not None:
                                        buffers["timeseriesStd"][:, yy, xx] = np.sqrt(np.maximum(0, diagonal))
                                        formal_timeseries_pixels += 1
                                buffers["residualRMS"][yy, xx] = solved.residual_rms_m
                                if formal_known:
                                    buffers["networkChiSquare"][yy, xx] = _finite_or_nan(solved.chi_square)
                                if config.store_residuals:
                                    buffers["residual"][:, yy, xx] = solved.residual_m
                                if reader.wavelength_m is not None:
                                    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
                                        phase_residual = solved.residual_m[used] * (-4*np.pi/reader.wavelength_m)
                                    if not np.all(np.isfinite(phase_residual)):
                                        raise NativeSBASWorkflowError("PHASE_SCALE_INVALID", "phase residual is not finite")
                                    buffers["temporalCoherence"][yy, xx] = abs(np.mean(np.exp(1j*phase_residual)))
                                closure_function = sparse_cycle_closures if sparse else fundamental_cycle_closures
                                closure = closure_function(values[:, yy, xx], reader.pairs, n, valid=used,
                                    **({"policy": sparse_policy} if sparse else {}))
                                buffers["cycleCount"][yy, xx] = closure.cycle_count
                                if closure.cycle_count:
                                    buffers["closureRMS"][yy, xx] = _diagnostic_rms(closure.closures_m)
                                    buffers["closureMaxAbs"][yy, xx] = np.max(np.abs(closure.closures_m))
                                velocity_function = fit_linear_velocity_sparse if sparse else fit_linear_velocity
                                fit = velocity_function(values[:, yy, xx], reader.pairs, times,
                                    valid=used, covariance_m2=covariance,
                                    uncertainty_mode=config.uncertainty_mode, max_condition=config.max_condition,
                                    **({"policy": sparse_policy} if sparse else {}))
                                if fit.status == "SOLVED":
                                    buffers["velocity"][yy, xx] = fit.estimate_m_per_year
                                    if formal_known and fit.variance_m2_per_year2 is not None:
                                        buffers["velocityStd"][yy, xx] = math.sqrt(max(0, fit.variance_m2_per_year2))
                                        formal_velocity_pixels += 1
                                    buffers["velocityDof"][yy, xx] = fit.dof
                                    if formal_known:
                                        buffers["velocityChiSquare"][yy, xx] = _finite_or_nan(fit.chi_square)
                                    if not math.isfinite(fit.residual_rms_m):
                                        raise NativeSBASWorkflowError("DIAGNOSTIC_NONFINITE", "velocity residual RMS is not finite")
                                    buffers["velocityResidualRMS"][yy, xx] = fit.residual_rms_m
                        for name, data in buffers.items():
                            arrays[name][(..., slice(y0, y1), slice(x0, x1))] = data
                        output.flush()
                        completed_pixels += (y1-y0)*(x1-x0)
                        emit("INVERTING", completed_rows=y1 if x1 == width else y0, total_rows=height,
                             completed_pixels=completed_pixels, total_pixels=height*width,
                             window=[y0,y1,x0,x1], solved_pixels=counts["SOLVED"],
                             rejected_pixels=sum(counts[k] for k in ("NO_DATA", "DISCONNECTED", "ILL_CONDITIONED")))
                if not counts["SOLVED"]:
                    raise NativeSBASWorkflowError("NO_SOLVABLE_PIXELS", "no non-reference pixel has an identifiable time series")
                output.attrs["CONDITION_KINDS"] = json.dumps(sorted(solver_kinds))
                output.attrs["COMPLETED"] = True
                output.flush()
            # Release source/correction HDF5 handles before the final hash check (Windows share semantics).
            contexts.close()
            emit("VERIFYING_OUTPUT")
            if _hash_file(source, checkpoint) != input_hash:
                raise NativeSBASWorkflowError("INPUT_CHANGED", "source bytes changed during the run")
            if _engine_fingerprint() != engine_fingerprint:
                raise NativeSBASWorkflowError("ENGINE_CHANGED", "SBAS source or runtime identity changed during the run")
            for correction in corrections:
                if _hash_file(correction.path, checkpoint) != correction.correction_id:
                    raise NativeSBASWorkflowError("CORRECTION_CHANGED", "correction bytes changed during the run")
                if (expected_correction_identities is not None
                        and correction.path.stat().st_size != expected_correction_identities[str(correction.path)].get("size_bytes")):
                    raise NativeSBASWorkflowError("VALIDATION_PROTOCOL_INPUT_CHANGED",
                        "prepared SBAS correction size changed during the run")
            output_hash = _hash_file(partial, checkpoint)
            if partial.stat().st_size > config.max_output_bytes:
                raise NativeSBASWorkflowError("OUTPUT_SIZE_LIMIT", "actual product exceeds the declared disk budget")
            checkpoint()
            os.link(partial, complete)
            partial.unlink()
            report = {
                "schema_version": "insar-native-sbas-run/1", "state": "COMPLETED",
                "engine": {"id": ENGINE_ID, "version": ENGINE_VERSION, **engine_fingerprint},
                "started_utc": started, "finished_utc": datetime.now(timezone.utc).isoformat(),
                "elapsed_seconds": time.monotonic()-tick,
                "input": {"path": str(source), "format": input_format, "sha256": input_hash,
                          "bytes": source.stat().st_size},
                "product": {"path": complete.name, "sha256": output_hash, "bytes": complete.stat().st_size},
                "parameters": parameters, "config_sha256": config_hash,
                "shape": {"epochs": n, "ifgrams": m, "height": height, "width": width},
                "dates": list(reader.dates), "time_basis": reader.time_basis,
                "reference": {"pixel": [ry, rx], "epoch_index": reference_index,
                              "epoch": reader.dates[reference_index], "physically_stable": "NOT_ESTABLISHED"},
                "retained_ifgrams": int(reader.keep.sum()), "pixel_counts": counts,
                "input_metadata": reader.metadata,
                "geometry_time_contract": geometry_time_contract,
                "resources": {"tile_shape": [rows,columns], "tile_buffer_estimate_bytes": tile_estimate,
                    "logical_output_estimate_bytes": estimate, "solver_condition_kinds": sorted(solver_kinds)},
                "software": {"python": platform.python_version(), "platform": platform.platform(),
                    **{name: importlib.metadata.version(name) for name in ("numpy", "scipy", "h5py")}},
                "uncertainty": {"mode": config.uncertainty_mode, "scope": uncertainty_scope,
                    "formal_standard_deviations_available": bool(formal_timeseries_pixels or formal_velocity_pixels),
                    "formal_timeseries_pixel_count": formal_timeseries_pixels,
                    "formal_velocity_pixel_count": formal_velocity_pixels,
                    "dof_scope": "nominal_observation_minus_design_rank",
                    "correction_fit_dof_accounted": False,
                    "chi_square_scope": uncertainty_scope if formal_known else "NOT_REPORTED_UNQUANTIFIED_CORRECTION",
                    "cross_pixel_covariance": "NOT_PROVIDED",
                    "velocity_estimator": "GLS_ON_ORIGINAL_IFG_TIME_DIFFERENCES",
                    "network_and_velocity_residual_scales_are_distinct": True},
                "corrections_applied_by_engine": correction_records, "integer_ambiguity_resolved": False,
                "scientific_readiness": "NOT_VALIDATED", "scientific_acceptance": False,
                "windows_release_validated": False,
                "limitations": ["SBAS stage consumes unwrapped IFGs; SAFE preparation is a separate integrated stage",
                    "LOS is relative to the selected pixel and epoch, not vertical or an absolute datum",
                    "Network closures cannot identify every integer-cycle error",
                    "Only explicitly supplied correction fields are applied; absent effects are uncorrected",
                    "Formal uncertainty excludes unmodelled systematics and cross-pixel covariance",
                    "Date-only inputs cannot establish exact acquisition instants for GNSS or tide matching"],
            }
            new_json(target / "run.json", report)
            return report
        except BaseException as exc:
            state = "CANCELLED" if isinstance(exc, KeyboardInterrupt) or getattr(exc, "code", "") == "CANCELLED" else "FAILED"
            new_json(target / "incomplete.json", {"state": state, "error_type": type(exc).__name__,
                "reason": getattr(exc, "code", "UNEXPECTED_ERROR"), "scientific_readiness": "NOT_VALIDATED"})
            raise


def _checked_output_dataset(file, name, shape, kinds):
    """Read no data until local storage, exact shape and primitive type agree."""
    import h5py
    if not isinstance(file.get(name, getlink=True), h5py.HardLink):
        raise ValueError(f"{name} must be a local dataset")
    dataset = file[name]
    if (not isinstance(dataset, h5py.Dataset) or dataset.is_virtual or dataset.external
            or dataset.shape != shape or dataset.dtype.kind not in kinds
            or dataset.dtype.hasobject or dataset.dtype.fields
            or dataset.dtype.itemsize > (40 if kinds == "S" else 8)):
        raise ValueError(f"invalid storage, shape or type for {name}")
    properties = dataset.id.get_create_plist()
    if any(properties.get_filter(i)[0] not in (1, 2, 3, 32000)
           for i in range(properties.get_nfilters())):
        raise ValueError(f"unsupported filter for {name}")
    return dataset


def verify_native_sbas_output(run_directory: Path | str) -> dict[str, Any]:
    """Verify completed receipt and product identity; this is not science QA."""
    try:
        root = Path(run_directory).resolve(strict=True)
        receipt = root / "run.json"
        if receipt.is_symlink() or receipt.stat().st_size > 2 * 1024**2:
            raise ValueError("receipt size or path")
        report = json.loads(receipt.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        if (report["schema_version"] != "insar-native-sbas-run/1" or report["state"] != "COMPLETED"
                or report["product"]["path"] != "native_sbas.h5"
                or report["engine"].get("id") != ENGINE_ID
                or report["engine"].get("version") not in ("0.1.0", "0.2.0")
                or report["scientific_readiness"] != "NOT_VALIDATED"
                or report["scientific_acceptance"] is not False):
            raise ValueError("receipt contract")
        parameters = report["parameters"]
        validated_config = NativeSBASConfig(**parameters)
        config_hash = hashlib.sha256(json.dumps(parameters, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        if config_hash != report["config_sha256"]:
            raise ValueError("configuration identity")
        expected = report["shape"]
        n, m, height, width = (expected[key] for key in ("epochs", "ifgrams", "height", "width"))
        validate_header_limits(n, m, max_header_bytes=validated_config.max_header_bytes)
        validate_shape_limits((n, height, width), max_logical_bytes=parameters["max_output_bytes"],
                              bytes_per_value=16)
        if n * height * width * 16 > parameters["max_output_bytes"]:
            raise ValueError("logical output size")
        if len(report["dates"]) != n:
            raise ValueError("epoch count")
        epoch_times_years(tuple(report["dates"]), report["time_basis"])
        ref = report["reference"]
        if (ref["pixel"] != parameters["reference_pixel"] or len(ref["pixel"]) != 2
                or not 0 <= ref["pixel"][0] < height or not 0 <= ref["pixel"][1] < width
                or type(ref["epoch_index"]) is not int or not 0 <= ref["epoch_index"] < n
                or ref["epoch"] != report["dates"][ref["epoch_index"]]):
            raise ValueError("reference contract")
        product = root / report["product"]["path"]
        if (product.is_symlink() or not product.is_file()
                or product.stat().st_size != report["product"]["bytes"]
                or not 0 < product.stat().st_size <= parameters["max_output_bytes"]):
            raise ValueError("product identity")
        if _hash_file(product) != report["product"]["sha256"]:
            raise ValueError("product hash")
        import h5py
        with h5py.File(product, "r") as file:
            if (file.attrs.get("SCHEMA_VERSION") != "insar-native-sbas-output/1"
                    or file.attrs.get("ENGINE_ID") != ENGINE_ID
                    or file.attrs.get("ENGINE_VERSION") != report["engine"]["version"]
                    or not bool(file.attrs.get("COMPLETED", False))
                    or file.attrs.get("CONFIG_SHA256") != report["config_sha256"]
                    or file.attrs.get("INPUT_SHA256") != report["input"]["sha256"]
                    or file.attrs.get("SCIENTIFIC_READINESS") != "NOT_VALIDATED"
                    or file.attrs.get("UNIT") != "m"
                    or file.attrs.get("LOS_POSITIVE") != "toward_satellite"
                    or file.attrs.get("TIME_BASIS") != report["time_basis"]
                    or file.attrs.get("REF_Y") != ref["pixel"][0]
                    or file.attrs.get("REF_X") != ref["pixel"][1]
                    or file.attrs.get("REFERENCE_INDEX") != ref["epoch_index"]
                    or file.attrs.get("REFERENCE_EPOCH") != ref["epoch"]):
                raise ValueError("product metadata")
            engine = report.get("engine", {})
            if "sha256" in engine and (not _valid_engine_fingerprint(engine)
                    or file.attrs.get("ENGINE_SHA256") != engine["sha256"]):
                raise ValueError("engine fingerprint identity")
            if report["engine"]["version"] == "0.2.0":
                if (file.attrs.get("UNCERTAINTY_SCOPE") != report["uncertainty"]["scope"]
                        or json.loads(file.attrs.get("CORRECTIONS_APPLIED_BY_ENGINE", "null"))
                        != report["corrections_applied_by_engine"]):
                    raise ValueError("correction or uncertainty receipt identity")
            for name in ("timeseries", "timeseriesStd"):
                _checked_output_dataset(file, name, (n, height, width), "f")
            for name in ("velocity", "velocityStd", "condition", "residualRMS", "temporalCoherence",
                         "closureRMS", "closureMaxAbs", "networkChiSquare", "velocityChiSquare",
                         "velocityResidualRMS"):
                _checked_output_dataset(file, name, (height, width), "f")
            for name in ("status", "numInvIfgram", "rank", "cycleCount", "dof", "velocityDof"):
                _checked_output_dataset(file, name, (height, width), "iu")
            dates = _checked_output_dataset(file, "dates", (n,), "S")
            if [x.decode("utf-8") for x in dates[...]] != report["dates"]:
                raise ValueError("epoch identity")
            _checked_output_dataset(file, "pairs", (m, 2), "iu")
            _checked_output_dataset(file, "keepIfgram", (m,), "b")
            _checked_output_dataset(file, "timeYears", (n,), "f")
            for flag, name, shape in (("store_residuals", "residual", (m, height, width)),
                                      ("store_covariance", "timeseriesCovariance", (n, n, height, width))):
                if parameters[flag]:
                    _checked_output_dataset(file, name, shape, "f")
                elif name in file:
                    raise ValueError("unexpected optional dataset")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise NativeSBASWorkflowError("OUTPUT_VERIFICATION_FAILED", "completed product identity or contract failed") from exc
    return {"status": "INTEGRITY_VERIFIED", "run": report, "scientific_readiness": "NOT_VALIDATED"}


def read_native_sbas_pixel(run_directory: Path | str, row: int, column: int) -> dict[str, Any]:
    """Read one pixel after receipt/hash verification, with optional full covariance."""
    verified = verify_native_sbas_output(run_directory)
    report = verified["run"]
    if (type(row) is not int or type(column) is not int or not 0 <= row < report["shape"]["height"]
            or not 0 <= column < report["shape"]["width"]):
        raise NativeSBASWorkflowError("PIXEL_OUTSIDE", "pixel indices are outside the product")
    import h5py
    with h5py.File(Path(run_directory) / "native_sbas.h5", "r") as file:
        result = {"dates": report["dates"], "time_basis": report["time_basis"],
                  "row": row, "column": column, "reference": report["reference"],
                  "timeseries_m": file["timeseries"][:, row, column],
                  "timeseries_std_m": file["timeseriesStd"][:, row, column],
                  "velocity_m_per_year": float(file["velocity"][row, column]),
                  "velocity_std_m_per_year": float(file["velocityStd"][row, column]),
                  "status_code": int(file["status"][row, column]),
                  "covariance_m2": file["timeseriesCovariance"][:, :, row, column]
                      if "timeseriesCovariance" in file else None,
                  "scientific_readiness": "NOT_VALIDATED"}
    return result

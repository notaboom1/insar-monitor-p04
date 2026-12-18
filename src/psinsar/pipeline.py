"""Synchronous library API, recoverable checkpoints and explicit science status."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import platform
import time
from numbers import Real

import numpy as np

from . import __version__
from .model import Stack, InputError, ProcessingCancelled, wrap_phase
from .selection import SelectionConfig, SelectionResult, select_ps
from .network import Network, UnwrapConfig, UnwrapResult, build_network, unwrap_phase
from .temporal_unwrap import SpaceTimeUnwrapConfig, unwrap_space_time
from .estimation import EstimationConfig, estimate_timeseries, estimate_aps, estimate_orbital_ramp
from .io import Result, atomic_target, read_result, export_result, json_safe, write_json

_SOURCE_SNAPSHOT = None


@dataclass(frozen=True)
class PipelineConfig:
    selection: SelectionConfig = field(default_factory=SelectionConfig)
    unwrap: UnwrapConfig = field(default_factory=UnwrapConfig)
    estimation: EstimationConfig = field(default_factory=EstimationConfig)
    unwrap_backend: str = "spatial"
    space_time: SpaceTimeUnwrapConfig = field(default_factory=SpaceTimeUnwrapConfig)
    network_neighbors: int = 8
    max_edge_length_m: float = 750.0
    reference_point_id: int | None = None
    min_selected_points: int = 6
    max_working_memory_mb: int = 4096
    max_geometry_model_error_rad: float = 0.05

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise InputError("Pipeline configuration must be a JSON object")
        value = dict(value)
        try:
            for name, kind in (("selection", SelectionConfig), ("unwrap", UnwrapConfig),
                               ("estimation", EstimationConfig), ("space_time", SpaceTimeUnwrapConfig)):
                if name in value:
                    value[name] = kind(**value[name])
            result = cls(**value)
            result.validate()
            return result
        except (TypeError, ValueError) as exc:
            raise InputError(f"Invalid pipeline configuration: {exc}") from exc

    def validate(self):
        for name, kind in (("selection", SelectionConfig), ("unwrap", UnwrapConfig),
                           ("estimation", EstimationConfig), ("space_time", SpaceTimeUnwrapConfig)):
            item = getattr(self, name)
            if not isinstance(item, kind):
                raise InputError(f"{name} must be a {kind.__name__}")
            item.validate()
        if self.unwrap_backend not in ("spatial", "space_time"):
            raise InputError("unwrap_backend must be spatial or space_time")
        for name in ("network_neighbors", "min_selected_points", "max_working_memory_mb"):
            item = getattr(self, name)
            if isinstance(item, bool) or not isinstance(item, int) or item < 1:
                raise InputError(f"{name} must be a positive integer")
        if self.min_selected_points < 3:
            raise InputError("min_selected_points must be at least 3")
        if self.reference_point_id is not None and (isinstance(self.reference_point_id, bool)
                or not isinstance(self.reference_point_id, (int, np.integer))):
            raise InputError("reference_point_id must be an integer or null")
        for name, allow_zero in (("max_edge_length_m", False), ("max_geometry_model_error_rad", True)):
            value = getattr(self, name)
            if (isinstance(value, (bool, np.bool_)) or not isinstance(value, Real)
                    or not np.isfinite(value) or value < 0 or (not allow_zero and value == 0)):
                raise InputError(f"{name} must be finite and {'nonnegative' if allow_zero else 'positive'}")


def _sha_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _checked_record_path(root, item, expected_filename, label):
    """Accept only the owned filename and a SHA-256 record inside the run."""
    if (not isinstance(item, dict) or item.get("filename") != expected_filename
            or not isinstance(item.get("sha256"), str) or len(item["sha256"]) != 64
            or any(character not in "0123456789abcdef" for character in item["sha256"])):
        raise InputError(f"{label} has an invalid file record")
    path = Path(root) / expected_filename
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise InputError(f"{label} escapes the run directory")
    return path


def _engine_digest():
    global _SOURCE_SNAPSHOT
    source_digest = hashlib.sha256(__version__.encode())
    package = Path(__file__).parent
    files = sorted(package.glob("*.py"))
    for path in files:
        source_digest.update(path.name.encode())
        source_digest.update(path.read_bytes())
    if not files:
        # Frozen distributions carry the exact source fingerprint from build.
        marker = package / "source.sha256"
        if marker.exists():
            source_digest.update(marker.read_bytes())
        else:
            raise InputError("Frozen engine source fingerprint is missing")
    source_hash = source_digest.hexdigest()
    if _SOURCE_SNAPSHOT is None:
        _SOURCE_SNAPSHOT = source_hash
    elif _SOURCE_SNAPSHOT != source_hash:
        raise InputError("Engine source changed after this process started; restart the worker before another run")
    digest = hashlib.sha256(source_hash.encode())
    # A different optional DLL or numerical runtime must not reuse a stale
    # checkpoint merely because the Python source has not changed.
    from .native import native_status
    import scipy
    import h5py
    native = native_status()
    backend = {"mode": native["mode"], "available": native["available"],
               "abi_version": native["abi_version"],
               "binary_sha256": native.get("loaded_sha256") if native["available"] else None,
               "numpy": np.__version__, "scipy": scipy.__version__, "h5py": h5py.__version__,
               "python": platform.python_version(), "platform": platform.system(),
               "machine": platform.machine()}
    digest.update(json.dumps(backend, sort_keys=True).encode())
    return digest.hexdigest()


@contextmanager
def _job_lock(directory):
    """An OS lock is automatically released after a worker crash."""
    path = Path(directory) / ".run.lock"
    with path.open("a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        locked = False
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except (OSError, BlockingIOError) as exc:
            raise InputError("Another worker is using this output directory") from exc
        try:
            yield
        finally:
            if locked:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_UN)


class _Checkpoints:
    def __init__(self, directory, identity, resume):
        self.root = Path(directory)
        self.file = self.root / "run_state.json"
        self.state = {"schema": "psinsar.job/1", "identity": identity,
                      "status": "RUNNING", "checkpoints": {}, "artifacts": {}}
        if self.file.exists():
            if not resume:
                raise InputError("Output directory already contains a run; use resume=True or a new directory")
            try:
                old = json.loads(self.file.read_text(encoding="utf-8"))
            except (ValueError, OSError) as exc:
                raise InputError("Cannot resume: run_state.json is unreadable or invalid") from exc
            if (not isinstance(old, dict) or old.get("schema") != "psinsar.job/1"
                    or old.get("status") not in {"RUNNING", "CANCELLED", "FAILED", "COMPLETED", "INVALIDATED"}
                    or not isinstance(old.get("checkpoints"), dict)
                    or not isinstance(old.get("artifacts"), dict)):
                raise InputError("Cannot resume: invalid run_state.json contract")
            if old["status"] == "INVALIDATED":
                raise InputError("Run artifacts have been invalidated; use a new output directory")
            if old.get("identity") != identity:
                raise InputError("Cannot resume: input, configuration, controls, or engine source changed")
            self.state = old
        elif (any((self.root / name).exists() for name in
                  ("result.h5", "points.csv", "points.geojson", "quality.json"))
              or any(self.root.glob("checkpoint_*.npz"))):
            raise InputError("Output directory contains artifacts without a valid run_state.json; use a new directory")

    def status(self, value, **extra):
        self.state.update(status=value, **extra)
        write_json(self.file, self.state)

    def load(self, name):
        item = self.state["checkpoints"].get(name)
        if item is None:
            return None
        path = _checked_record_path(self.root, item, f"checkpoint_{name}.npz", f"Checkpoint {name}")
        if not path.exists() or _sha_file(path) != item["sha256"]:
            raise InputError(f"Checkpoint {name} is missing or modified; use a new run directory")
        with np.load(path, allow_pickle=False) as data:
            metadata = json.loads(str(data["metadata_json"]))
            arrays = {key: data[key] for key in data.files if key != "metadata_json"}
        return arrays, metadata

    def save(self, name, arrays, metadata):
        path = self.root / f"checkpoint_{name}.npz"
        with atomic_target(path) as tmp:
            with tmp.open("wb") as handle:
                np.savez_compressed(handle, metadata_json=json.dumps(json_safe(metadata), allow_nan=False), **arrays)
        self.state["checkpoints"][name] = {"filename": path.name, "sha256": _sha_file(path)}
        self.status("RUNNING")


def _check_geometry(g, labels, refs, cfg):
    # Referencing introduces -g_ref(t)*h_ref. A single height column is valid
    # when this profile is proportional to each target's profile. Bound the
    # approximation using the explicit height search interval and reject an
    # unsupported geometry rather than silently biasing velocity.
    worst = 0.0
    for label, ref in refs.items():
        target = g[labels == int(label)]
        ref_profile = g[int(ref)]
        norms = np.sum(target ** 2, axis=1)
        coefficient = np.divide(target @ ref_profile, norms, out=np.zeros(len(target)), where=norms > 1e-18)
        residual = ref_profile - coefficient[:, None] * target
        worst = max(worst, float(np.max(np.abs(residual), initial=0)) * cfg.selection.dem_error_max_m)
    if cfg.estimation.estimate_dem and worst > cfg.max_geometry_model_error_rad:
        raise InputError(f"Spatial-reference DEM geometry is not sufficiently proportional: error bound {worst:.4g} rad "
                         f"exceeds {cfg.max_geometry_model_error_rad:.4g}; a joint reference-height model is required")
    return worst


def run(stack: Stack, config: PipelineConfig | None = None, *, output_dir=None,
        progress=None, cancel=None, resume=False, stable_control_mask=None) -> Result:
    """Process a prepared stack in-process; optionally persist a resumable run.

    progress receives ``(stage, fraction)``; cancel is a fast callable returning
    bool. Run this API in the application's background worker, never its UI
    event loop. A completed computation never implies scientific acceptance.
    """
    cfg = config or PipelineConfig()
    cfg.validate()
    if not isinstance(resume, (bool, np.bool_)):
        raise InputError("resume must be boolean")
    if not isinstance(stack, Stack):
        raise InputError("run expects a validated Stack instance")
    # Arrays remain writable to support integration with host applications.
    # Revalidate now so mutations after construction cannot bypass the public
    # scientific contract. Callers must not mutate a stack during a run.
    stack.validate()
    if resume and output_dir is None:
        raise InputError("resume requires output_dir")
    controls = None
    if stable_control_mask is not None:
        controls = np.asarray(stable_control_mask)
        if controls.dtype.kind != "b" or controls.shape != (stack.shape[0],):
            raise InputError("stable_control_mask must be a boolean array matching input points")
    if cfg.estimation.orbital_ramp != "none" and controls is None:
        raise InputError("Orbital ramp estimation needs explicit stable_control_mask")
    estimated_mb = int(np.ceil((stack.shape[0] * stack.shape[1] * 8 * 18
                              + stack.shape[0] * cfg.network_neighbors * 128) / 1024 ** 2))
    if estimated_mb > cfg.max_working_memory_mb:
        raise InputError(f"Estimated working set {estimated_mb} MiB exceeds configured {cfg.max_working_memory_mb} MiB; "
                         "use run_tiled, supply a spatial crop, or raise the explicit memory budget")
    identity = {"input_sha256": stack.fingerprint(), "engine_sha256": _engine_digest(),
                "config": asdict(cfg), "controls_sha256": None if controls is None else hashlib.sha256(controls.tobytes()).hexdigest()}
    if output_dir is None:
        try:
            result = _run(stack, cfg, None, identity, progress, cancel, controls, estimated_mb)
            if _engine_digest() != identity["engine_sha256"]:
                raise InputError("Engine implementation changed during processing; restart with a fixed build")
            if cancel is not None and cancel():
                raise ProcessingCancelled("processing cancelled")
            if progress:
                progress("complete", 1.0)
            return result
        except RuntimeError as exc:
            if not isinstance(exc, ProcessingCancelled) and str(exc).lower() == "processing cancelled":
                raise ProcessingCancelled("processing cancelled") from exc
            raise
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    with _job_lock(root):
        checkpoints = _Checkpoints(root, identity, resume)
        if checkpoints.state["status"] == "COMPLETED":
            expected = {"result_h5": "result.h5", "csv": "points.csv",
                        "geojson": "points.geojson", "quality_json": "quality.json"}
            try:
                records = checkpoints.state["artifacts"]
                if not {"result_h5", "csv", "quality_json"}.issubset(records) or set(records) - set(expected):
                    raise InputError("Completed artifact inventory is missing or modified")
                paths = {}
                # Verify every reported artifact before announcing successful
                # reuse. A modified table must not accompany valid HDF5 data.
                for name, item in records.items():
                    p = _checked_record_path(root, item, expected[name], f"Completed artifact {name}")
                    if not p.is_file() or _sha_file(p) != item["sha256"]:
                        raise InputError(f"Completed artifact {name} is missing or modified")
                    paths[name] = str(p.resolve())
                result = read_result(paths["result_h5"])
                result.artifacts = paths
            except (InputError, OSError, ValueError, KeyError) as exc:
                checkpoints.status("INVALIDATED", error={"type": type(exc).__name__, "message": str(exc)})
                if isinstance(exc, InputError):
                    raise
                raise InputError(f"Completed result is unreadable: {exc}; use a new output directory") from exc
            if progress:
                progress("resumed_completed", 1.0)
            return result
        checkpoints.status("RUNNING", error=None)
        try:
            result = _run(stack, cfg, checkpoints, identity, progress, cancel, controls, estimated_mb)
            if _engine_digest() != identity["engine_sha256"]:
                raise InputError("Engine implementation changed during processing; restart with a fixed build")
            if cancel is not None and cancel():
                raise ProcessingCancelled("processing cancelled")
            if progress:
                progress("output_start", 0.0)
            artifacts = export_result(root, result)
            records = {key: {"filename": Path(path).name, "sha256": _sha_file(path)} for key, path in artifacts.items()}
            if cancel is not None and cancel():
                raise ProcessingCancelled("processing cancelled")
            checkpoints.status("COMPLETED", artifacts=records)
            if progress:
                progress("complete", 1.0)
            return result
        except Exception as exc:
            cancelled = isinstance(exc, ProcessingCancelled) or "processing cancelled" in str(exc).lower()
            checkpoints.status("CANCELLED" if cancelled else "FAILED", error={"type": type(exc).__name__, "message": str(exc)})
            if cancelled and not isinstance(exc, ProcessingCancelled):
                raise ProcessingCancelled("processing cancelled") from exc
            raise


def _run(stack, cfg, checkpoints, identity, progress, cancel, controls, estimated_mb):
    start = time.perf_counter()
    timings = {}
    def check():
        if cancel is not None and cancel():
            raise ProcessingCancelled("processing cancelled")
    def emit(stage, fraction):
        check()
        if progress:
            progress(stage, float(fraction))
    emit("validate", 1.0)
    emit("selection_start", 0.0)
    t0 = time.perf_counter()
    saved = checkpoints.load("selection") if checkpoints else None
    if saved is not None:
        arrays, diagnostics = saved
        selection = SelectionResult(**arrays, diagnostics=diagnostics)
        emit("selection_resumed", 1.0)
    else:
        selection = select_ps(stack.phase_rad, stack.amplitude, stack.xy_m, stack.topo_phase_per_m,
            reference_epoch=stack.reference_epoch, config=cfg.selection,
            amplitude_dispersion=stack.amplitude_dispersion, progress=emit, cancel=cancel)
        if checkpoints:
            values = {key: value for key, value in vars(selection).items() if key != "diagnostics"}
            checkpoints.save("selection", values, selection.diagnostics)
    timings["selection_seconds"] = time.perf_counter() - t0
    indices = selection.indices
    if len(indices) < cfg.min_selected_points:
        raise InputError(f"Only {len(indices)} PS points selected; need at least {cfg.min_selected_points}. "
                         "Inspect selection checkpoint and data quality before changing thresholds")
    selected = stack.subset(indices)
    quality = np.clip(selection.coherence[indices], 0, 1)
    if cfg.reference_point_id is None:
        # Choose an internal computational datum, not a claim of stable ground.
        availability = np.sum(np.isfinite(selected.phase_rad), axis=1)
        anchor = int(np.lexsort((selected.point_ids, -quality, -availability))[0])
    else:
        match = np.flatnonzero(selected.point_ids == cfg.reference_point_id)
        if len(match) != 1:
            raise InputError("Requested reference_point_id was not selected; datum will not be silently replaced")
        anchor = int(match[0])
    initial_height = selection.dem_error_m[indices]
    initial_dem_phase = selected.topo_phase_per_m * initial_height[:, None]
    corrected = wrap_phase(selected.phase_rad - initial_dem_phase)
    emit("unwrap_start", 0.0)
    t0 = time.perf_counter()
    saved = checkpoints.load("unwrap") if checkpoints else None
    if saved is not None:
        arrays, metadata = saved
        network = Network(arrays["edges"], arrays["distances_m"], arrays["component_labels"], metadata["network"])
        refs = {int(k): int(v) for k, v in metadata["references"].items()}
        unwrapped = UnwrapResult(arrays["unwrapped_phase_rad"], arrays["component_labels"], refs,
                                arrays["edge_residual_rms_rad"], metadata["unwrap"],
                                {key.removeprefix("support_"): value for key, value in arrays.items()
                                 if key.startswith("support_")})
        emit("unwrap_resumed", 1.0)
    else:
        network = build_network(selected.xy_m, neighbors=cfg.network_neighbors, max_edge_length_m=cfg.max_edge_length_m)
        if cfg.unwrap_backend == "space_time":
            unwrapped = unwrap_space_time(corrected, network, days=selected.years * 365.25,
                reference_epoch=stack.reference_epoch, reference_point=anchor,
                point_quality=quality, config=cfg.space_time, spatial_config=cfg.unwrap,
                progress=emit, cancel=cancel)
        else:
            unwrapped = unwrap_phase(corrected, network, reference_epoch=stack.reference_epoch,
                reference_point=anchor, point_quality=quality, config=cfg.unwrap, progress=emit, cancel=cancel)
        if checkpoints:
            checkpoints.save("unwrap", {"edges": network.edges, "distances_m": network.distances_m,
                "component_labels": network.component_labels, "unwrapped_phase_rad": unwrapped.phase_rad,
                "edge_residual_rms_rad": unwrapped.edge_residual_rms_rad,
                **{"support_" + key: value for key, value in unwrapped.support.items()}},
                {"network": network.diagnostics, "unwrap": unwrapped.diagnostics, "references": unwrapped.reference_points})
    timings["unwrap_seconds"] = time.perf_counter() - t0
    labels, refs = unwrapped.component_labels, unwrapped.reference_points
    geometry_bound = _check_geometry(selected.topo_phase_per_m, labels, refs, cfg)
    relative_dem_phase = initial_dem_phase.copy()
    reference_ids = np.empty(len(indices), dtype=np.int64)
    for label, ref in refs.items():
        members = labels == int(label)
        relative_dem_phase[members] -= initial_dem_phase[int(ref)]
        reference_ids[members] = selected.point_ids[int(ref)]
    # Restore the removed DEM term after phase branches were resolved. Fit all
    # remaining DEM error jointly with velocity so it is not counted twice.
    phase = unwrapped.phase_rad + relative_dem_phase
    emit("estimation_start", 0.0)
    t0 = time.perf_counter()
    estimate = lambda p: estimate_timeseries(p, selected.years, selected.topo_phase_per_m,
        selected.wavelength_m, reference_epoch=selected.reference_epoch, config=cfg.estimation, cancel=cancel)
    fit = estimate(phase)
    ramp = np.zeros_like(phase)
    aps = np.zeros_like(phase)
    aps_support = {"aps_supported": np.zeros(phase.shape, dtype=bool)}
    aps_diagnostics = {"enabled": False}
    if cfg.estimation.orbital_ramp == "plane":
        without_dem = phase - selected.topo_phase_per_m * fit.dem_error_m[:, None]
        ramp = estimate_orbital_ramp(without_dem, selected.xy_m, labels, refs, controls[indices],
                                    reference_epoch=selected.reference_epoch, cancel=cancel)
        phase = phase - ramp
        fit = estimate(phase)
        emit("orbital_ramp", 1.0)
    if cfg.estimation.aps_enabled:
        residual = phase - fit.model_phase_rad
        aps, aps_support, aps_diagnostics = estimate_aps(residual, selected.xy_m, selected.years * 365.25, labels, refs,
            reference_epoch=selected.reference_epoch, config=cfg.estimation, cancel=cancel, return_support=True)
        aps_diagnostics["enabled"] = True
        phase = phase - np.where(aps_support["aps_supported"], aps, 0.0)
        fit = estimate(phase)
        emit("atmospheric_model", 1.0)
    if not np.any(fit.fit_ok):
        raise InputError("No PS time series has an identifiable motion/DEM fit; check geometry and observation count")
    timings["estimation_seconds"] = time.perf_counter() - t0
    emit("estimation", 1.0)
    arrays = {"point_ids": selected.point_ids, "input_indices": indices, "xy_m": selected.xy_m,
        "dates": selected.dates, "component_labels": labels, "reference_point_ids": reference_ids,
        "wrapped_phase_rad": selected.phase_rad, "unwrapped_phase_rad": unwrapped.phase_rad + relative_dem_phase,
        "topo_phase_per_m": selected.topo_phase_per_m, "aps_phase_rad": aps, "orbital_ramp_phase_rad": ramp,
        "selection_dem_error_m": initial_height, "selection_coherence": quality,
        "selection_p_values": selection.p_values[indices], "amplitude_dispersion": selection.amplitude_dispersion[indices],
        "displacement_mm": fit.displacement_mm, "velocity_mm_year": fit.velocity_mm_year,
        "velocity_std_mm_year": fit.velocity_std_mm_year, "dem_error_m": fit.dem_error_m,
        "dem_phase_rad": selected.topo_phase_per_m * fit.dem_error_m[:, None],
        "dem_error_std_m": fit.dem_error_std_m, "residual_rms_rad": fit.residual_rms_rad,
        "temporal_coherence": fit.temporal_coherence, "valid_observations": fit.valid_observations,
        "fit_condition_number": fit.fit_condition_number, "fit_ok": fit.fit_ok,
        "network_edges": network.edges, "network_edge_length_m": network.distances_m,
        "network_edge_branch_residual_rms_rad": unwrapped.edge_residual_rms_rad,
        **unwrapped.support, **fit.support, **aps_support}
    if selected.lonlat_deg is not None:
        arrays["lonlat_deg"] = selected.lonlat_deg
    metadata = {"engine": "psinsar", "engine_version": __version__, "processing_status": "COMPLETED",
        "scientific_status": "NOT_INDEPENDENTLY_VALIDATED", "stamps_parity": "NOT_ESTABLISHED",
        "quality_status": "REVIEW_REQUIRED" if (not np.all(fit.fit_ok)
            or aps_diagnostics.get("unsupported_observations", 0) > 0) else unwrapped.diagnostics["quality_status"],
        "input_sha256": identity["input_sha256"], "engine_sha256": identity["engine_sha256"],
        "configuration": asdict(cfg), "input_provenance": stack.metadata,
        "input_point_count": stack.shape[0], "selected_point_count": len(indices),
        "epoch_count": stack.shape[1], "reference_epoch": int(stack.reference_epoch),
        "reference_date": str(stack.dates[stack.reference_epoch]), "phase_convention": stack.phase_convention,
        "wavelength_m": stack.wavelength_m, "los_positive": "towards_satellite", "displacement_units": "mm",
        "velocity_units": "mm/year", "year_days": 365.25, "coordinates_units": "m",
        "reference_kind": "user_selected" if cfg.reference_point_id is not None else "internal_computational_datum",
        "reference_point_ids": {str(label): str(int(selected.point_ids[ref])) for label, ref in refs.items()},
        "reference_ground_stability_verified": False,
        "geometry_approximation_bound_rad": geometry_bound,
        "selection": selection.diagnostics, "network": network.diagnostics,
        "unwrapping": unwrapped.diagnostics, "estimation": fit.diagnostics,
        "unwrap_backend": cfg.unwrap_backend, "atmospheric_model": aps_diagnostics,
        "aps_enabled": cfg.estimation.aps_enabled, "orbital_ramp": cfg.estimation.orbital_ramp,
        "estimated_working_set_mb": estimated_mb,
        "timings": {**timings, "total_compute_seconds": time.perf_counter() - start},
        "platform": {"system": platform.system(), "machine": platform.machine(), "python": platform.python_version()},
        "limitations": ["Unwrapping requires resolvable neighbour gradients of absolute phases or bounded-time changes; undetected integer aliasing is possible.",
            "Each disconnected spatial component has an independent datum.",
            "LOS is not vertical displacement; no GNSS control or physical reference stability is inferred.",
            "Formal uncertainties omit systematic atmosphere, reference motion and integer ambiguities."]}
    emit("compute_complete", 1.0)
    return Result(arrays=arrays, metadata=json_safe(metadata))

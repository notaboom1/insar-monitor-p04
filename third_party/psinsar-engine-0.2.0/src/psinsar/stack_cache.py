"""Bounded-memory canonical input materialization for local tiled processing.

HDF5 is copied by row chunks, NPZ members are streamed as NPY bytes. Cache
identity is content based; incomplete or modified caches are not accepted.
No input is fetched over the network and no source file is modified.
"""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import uuid
import zipfile

import numpy as np

from .model import InputError, ProcessingCancelled, CANONICAL_PHASE

CACHE_SCHEMA = "psinsar.input_cache/1"


def _hash(path, cancel=None):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while block := handle.read(1024 * 1024):
            if cancel is not None and cancel():
                raise ProcessingCancelled("processing cancelled")
            digest.update(block)
    return digest.hexdigest()


def _check(cancel):
    if cancel is not None and cancel():
        raise ProcessingCancelled("processing cancelled")


def _close_mmap(array):
    if isinstance(array, np.memmap):
        if array.mode != "r":
            array.flush()
        array._mmap.close()


def _attributes_hash(manifest):
    attributes = {key: value for key, value in manifest.items() if key not in ("arrays", "cache")}
    return hashlib.sha256(json.dumps(attributes, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()


def materialize_stack(source, directory, *, chunk_mb=16, progress=None, cancel=None):
    """Return a memory-mapped Stack from an atomic content-verified NPY cache.

    The directory is owned by this operation. Existing valid matching caches
    are reused; a different input or an edited cache needs a new directory.
    Source JSON/NPY directories are already memory mapped and need no copy.
    """
    from .io import _ARRAYS, read_stack, write_json
    source = Path(source).resolve()
    destination = Path(directory).resolve()
    if source.is_dir() or source.suffix.lower() == ".json":
        return read_stack(source)
    if isinstance(chunk_mb, bool) or not isinstance(chunk_mb, int) or chunk_mb < 1:
        raise InputError("chunk_mb must be a positive integer")
    if source.suffix.lower() not in (".h5", ".hdf5", ".npz"):
        raise InputError("Only canonical HDF5/NPZ inputs can be materialized")
    if destination == source or source.is_relative_to(destination):
        raise InputError("Input cache must not contain or replace its source file")
    _check(cancel)
    source_hash = _hash(source, cancel)
    if destination.exists():
        try:
            manifest = json.loads((destination / "stack.json").read_text(encoding="utf-8"))
            cache = manifest["cache"]
            if cache["schema"] != CACHE_SCHEMA or cache["source_sha256"] != source_hash:
                raise InputError("Input cache belongs to a different source or schema")
            if cache.get("attributes_sha256") != _attributes_hash(manifest):
                raise InputError("Input cache attributes are missing or modified")
            if not isinstance(cache["files"], dict) or not cache["files"]:
                raise InputError("Input cache has no array integrity records")
            if set(cache["files"]) != set(manifest["arrays"]):
                raise InputError("Input cache array and integrity records disagree")
            for key, record in cache["files"].items():
                if key not in _ARRAYS or manifest["arrays"][key] != key + ".npy":
                    raise InputError("Input cache contains an unexpected array path")
                path = destination / (key + ".npy")
                if not path.resolve().is_relative_to(destination) or _hash(path, cancel) != record["sha256"]:
                    raise InputError(f"Input cache array {key} is missing or modified")
            if progress:
                progress("input_cache_reused", 1.0)
            return read_stack(destination)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, InputError):
                raise
            raise InputError("Existing input cache is incomplete or invalid; use a new cache directory") from exc
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Create the sibling directory directly rather than through tempfile's
    # Windows chmod(0o700) path. Managed Windows ACLs can deny writes to that
    # freshly chmod'ed directory even when its parent is writable.
    for _ in range(8):
        staging = destination.parent / f".{destination.name}.preparing-{uuid.uuid4().hex}"
        try:
            staging.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise InputError("Could not allocate a unique input-cache staging directory")
    try:
        with ExitStack() as handles:
            if source.suffix.lower() == ".npz":
                reader = handles.enter_context(zipfile.ZipFile(source))
                with reader.open("manifest_json.npy") as stream:
                    attrs = json.loads(str(np.lib.format.read_array(stream, allow_pickle=False)))
                present = [key for key in _ARRAYS if key + ".npy" in reader.namelist()]
                total_bytes = sum(reader.getinfo(key + ".npy").file_size for key in present)
                # Integer geometry needs a float64 normalization file before
                # replacement. Account for that temporary disk peak as well.
                if "topo_phase_per_m" in present:
                    with reader.open("topo_phase_per_m.npy") as stream:
                        version = np.lib.format.read_magic(stream)
                        if version == (1, 0):
                            shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                        elif version == (2, 0):
                            shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
                        else:
                            raise InputError("Canonical NPZ geometry must use NPY format version 1 or 2")
                        if dtype.kind in "iu":
                            total_bytes += int(np.prod(shape)) * 8
                hdf = False
            else:
                import h5py
                reader = handles.enter_context(h5py.File(source, "r"))
                if "manifest_json" not in reader.attrs:
                    raise InputError("Not a canonical PS stack: manifest_json is missing")
                attrs = json.loads(reader.attrs["manifest_json"])
                present = [key for key in _ARRAYS if key in reader]
                total_bytes = sum(int(reader[key].size) * (8 if key == "topo_phase_per_m" and reader[key].dtype.kind in "iu"
                                  else int(reader[key].dtype.itemsize)) for key in present)
                hdf = True
            if not isinstance(attrs, dict):
                raise InputError("Stack manifest must be a JSON object")
            if shutil.disk_usage(destination.parent).free < total_bytes + max(64 * 1024**2, total_bytes // 20):
                raise InputError(f"Insufficient free disk for an input cache of about {total_bytes} bytes")
            reverse = attrs.get("phase_convention") == "reference_minus_secondary"
            records = {}
            for index, key in enumerate(present):
                _check(cancel)
                path = staging / (key + ".npy")
                if hdf:
                    dataset = reader[key]
                    if dataset.dtype.kind == "O" or dataset.ndim < 1:
                        raise InputError(f"Unsupported HDF5 dataset {key}: canonical arrays must be non-scalar and non-object")
                    # h5py attaches string-encoding metadata to fixed-width
                    # dtypes. Canonical NPY values use the same primitive
                    # bytes without nonportable dtype metadata.
                    dtype = np.dtype(dataset.dtype.str)
                    if key == "topo_phase_per_m" and dtype.kind in "iu":
                        dtype = np.dtype(np.float64)
                    mapped = np.lib.format.open_memmap(path, mode="w+", dtype=dtype, shape=dataset.shape)
                    try:
                        per_row = max(1, int(np.prod(dataset.shape[1:])) * max(dataset.dtype.itemsize, dtype.itemsize))
                        rows = max(1, chunk_mb * 1024**2 // per_row)
                        for start in range(0, len(dataset), rows):
                            _check(cancel)
                            block = dataset[start:start + rows].astype(dtype, copy=False)
                            if reverse and key in ("phase_rad", "topo_phase_per_m"):
                                block = -block
                            mapped[start:start + rows] = block
                    finally:
                        _close_mmap(mapped)
                else:
                    with reader.open(key + ".npy") as incoming, path.open("wb") as target:
                        while block := incoming.read(chunk_mb * 1024**2):
                            _check(cancel)
                            target.write(block)
                    # np.load rejects object arrays; the raw ZIP is never unpickled.
                    mapped = np.load(path, mmap_mode="r+" if reverse and key in ("phase_rad", "topo_phase_per_m") else "r", allow_pickle=False)
                    normalized = None
                    normalized_path = staging / f".{key}.normalized.npy"
                    try:
                        if mapped.ndim < 1:
                            raise InputError(f"Canonical array {key} cannot be scalar")
                        if key == "topo_phase_per_m" and mapped.dtype.kind in "iu":
                            normalized = np.lib.format.open_memmap(normalized_path, mode="w+", dtype=np.float64, shape=mapped.shape)
                            per_row = max(1, int(np.prod(mapped.shape[1:])) * 8)
                            rows = max(1, chunk_mb * 1024**2 // per_row)
                            for start in range(0, len(mapped), rows):
                                _check(cancel)
                                block = mapped[start:start + rows].astype(np.float64)
                                normalized[start:start + rows] = -block if reverse else block
                        elif reverse and key in ("phase_rad", "topo_phase_per_m"):
                            if mapped.dtype.kind != "f":
                                raise InputError(f"Canonical {key} must contain real floating-point values")
                            per_row = max(1, int(np.prod(mapped.shape[1:])) * mapped.dtype.itemsize)
                            rows = max(1, chunk_mb * 1024**2 // per_row)
                            for start in range(0, len(mapped), rows):
                                _check(cancel)
                                mapped[start:start + rows] *= -1
                    finally:
                        _close_mmap(mapped)
                        if normalized is not None:
                            _close_mmap(normalized)
                    if normalized_path.exists():
                        os.replace(normalized_path, path)
                records[key] = {"sha256": _hash(path, cancel), "bytes": path.stat().st_size}
                if progress:
                    progress("input_cache", (index + 1) / len(present))
            if reverse:
                attrs["metadata"] = {**attrs.get("metadata", {}), "input_phase_convention": "reference_minus_secondary"}
                attrs["phase_convention"] = CANONICAL_PHASE
            attrs["arrays"] = {key: key + ".npy" for key in present}
            attrs["cache"] = {"schema": CACHE_SCHEMA, "source_sha256": source_hash,
                              "attributes_sha256": _attributes_hash(attrs), "files": records}
            write_json(staging / "stack.json", attrs)
        # Verify before exposing the cache, then close every backing mapping
        # before directory rename (required by Windows file-sharing semantics).
        checked = read_stack(staging)
        for key in _ARRAYS:
            value = getattr(checked, key)
            while isinstance(value, np.ndarray) and value.base is not None:
                if isinstance(value, np.memmap):
                    _close_mmap(value)
                    break
                value = value.base
        del checked
        _check(cancel)
        if _hash(source, cancel) != source_hash:
            raise InputError("Source changed while preparing the input cache")
        # No overwriting of a competing writer's cache or an unrelated folder.
        if destination.exists():
            raise InputError("Another operation created the input cache directory")
        os.rename(staging, destination)
        return read_stack(destination)
    except (KeyError, zipfile.BadZipFile) as exc:
        raise InputError(f"Invalid canonical input archive: {exc}") from exc
    finally:
        if staging.exists():
            shutil.rmtree(staging)

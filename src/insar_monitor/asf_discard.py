"""Remove only owned, unfinished artifacts of a stopped ASF download."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import shutil

from .path_safety import is_junction
from .transfer import file_lock


def asset_identity(kind, spec, data_root):
    if kind == "asf_safe":
        from .asf_cart import safe_url
        name = spec["parent_slc_id"]
        url, filename, cache = safe_url(name), name + ".zip", "asf-safe-cache"
    elif kind == "asf_burst":
        from .ingestion import select_burst
        scene, url = select_burst(spec["plan"], spec["stack_index"], spec["epoch_index"], spec["burst_index"])
        filename, cache = scene.granule_id + ".zip", "asf-burst-cache"
    else:
        raise ValueError("Only ASF downloads can be discarded")
    key = hashlib.sha256((url + "\0" + filename).encode()).hexdigest()
    return Path(data_root) / cache / key, filename


def _plain(path):
    if path.is_symlink() or is_junction(path):
        raise ValueError("Linked download paths cannot be removed")
    return path


def _remove_file(path):
    _plain(path)
    if path.exists():
        if not path.is_file():
            raise ValueError("Unexpected download artifact")
        path.unlink()


def _check_tree(path):
    for child in path.iterdir():
        _plain(child)
        if child.is_dir():
            _check_tree(child)


def discard_partial(cache_entry, filename, job_directory, *, keep_cache=False, output_directory=None):
    """Never remove a published archive or a published SAFE. Caller owns the job lease."""
    cache_entry, job_directory = Path(cache_entry), Path(job_directory)
    _plain(cache_entry.parent)
    _plain(cache_entry)
    _plain(job_directory)
    output = _plain(Path(output_directory) if output_directory is not None else job_directory / "output")
    if not keep_cache and cache_entry.exists():
        _plain(cache_entry / ".lock")
        with file_lock(cache_entry / ".lock"):
            _remove_file(cache_entry / "asset.part")
            _remove_file(cache_entry / "partial.json")
    # A cancelled copy can leave a .part; the final ZIP is deliberately untouched.
    safe_output = _plain(output / "safe-download")
    _remove_file(safe_output / (filename + ".part"))
    burst_output = _plain(output / "burst-download")
    if burst_output.is_dir():
        for stage in burst_output.iterdir():
            if not re.fullmatch(r"b-[0-9a-f]{16}", stage.name):
                continue
            _plain(stage)
            if not stage.is_dir():
                raise ValueError("Unexpected extraction staging artifact")
            _check_tree(stage)
            shutil.rmtree(stage)

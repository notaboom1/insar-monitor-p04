"""Small host-facing helpers for provenance, cancellation and safe output paths."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import platform
import os
import sys
import tempfile
import threading
import time
from contextvars import ContextVar
from contextlib import contextmanager
from functools import wraps

import numpy as np

from .errors import ProcessingError, CancelledError

_OPEN_MAPPINGS = ContextVar('isce2_s1_open_mappings', default=None)


def track_memmap(value):
    owned = _OPEN_MAPPINGS.get()
    if owned is not None and isinstance(value,np.memmap):
        owned.append(value)
    return value


def close_memmaps(arrays):
    values = arrays.values() if isinstance(arrays,dict) else arrays
    for value in values:
        if isinstance(value,np.memmap) and not value._mmap.closed:
            if value.flags.writeable:
                value.flush()
            value._mmap.close()


def managed_memmaps(function):
    """Close all maps created by a call even when an exception retains frames."""
    @wraps(function)
    def wrapped(*args,**kwargs):
        owned=[]
        token=_OPEN_MAPPINGS.set(owned)
        try:
            return function(*args,**kwargs)
        finally:
            close_memmaps(owned)
            _OPEN_MAPPINGS.reset(token)
    return wrapped


class CancellationToken:
    def __init__(self):
        self._event = threading.Event()

    def cancel(self):
        self._event.set()

    def __call__(self):
        return self._event.is_set()


def check_cancelled(cancelled):
    if cancelled is not None and cancelled():
        raise CancelledError()


def sha256_file(path, *, cancelled=None, progress=None):
    digest = hashlib.sha256()
    total = Path(path).stat().st_size if progress else 0
    done, last = 0, 0.0
    if progress:
        progress(0, total)
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(8*1024*1024), b''):
            check_cancelled(cancelled)
            digest.update(chunk)
            done += len(chunk)
            if progress and (done == total or time.monotonic() - last >= 0.2):
                last = time.monotonic()
                progress(done, total)
    return digest.hexdigest()


def _windows_long_path(path):
    path = Path(path)
    if os.name != "nt":
        return path
    value = os.path.abspath(path)
    prefix = "\\\\?\\"
    if value.startswith(prefix):
        return Path(value)
    if value.startswith("\\\\"):
        return Path(prefix + "UNC\\" + value[2:])
    return Path(prefix + value)


def _replace_json_with_retry(temporary, path):
    # Windows can briefly deny replacement while a reader or scanner holds
    # the destination without delete sharing. Other errors remain immediate.
    for attempt in range(9):
        try:
            temporary.replace(path)
            return
        except OSError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 8:
                raise
            time.sleep(min(0.02 * 2**attempt, 0.32))


def write_json(path, body):
    """Atomically replace one UTF-8 JSON journal, with no NaN or object pickle."""
    path = _windows_long_path(path)
    encoded = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True,
                         allow_nan=False) + '\n'
    temporary = None
    try:
        # Each writer owns a distinct file even when journals are updated
        # concurrently. The final rename remains atomic on the same volume.
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                dir=path.parent, prefix=".json-", suffix=".writing", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
        _replace_json_with_retry(temporary, path)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def reserve_output(path, inputs=()):
    root = Path(path).resolve()
    for source in inputs:
        source = Path(source).resolve()
        if root == source or root in source.parents or source in root.parents:
            raise ProcessingError('OUTPUT_INPUT_OVERLAP', 'Output must be outside every input path')
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ProcessingError('OUTPUT_NOT_EMPTY', 'Use a new or empty output directory')
    root.mkdir(parents=True, exist_ok=True)
    try:
        with (root/'run.lock').open('x', encoding='utf-8') as stream:
            stream.write('Exclusive processing output\n')
    except FileExistsError as exc:
        raise ProcessingError('OUTPUT_BUSY', 'Another processor owns this output directory') from exc
    return root


_SOURCE_DIGESTS = ContextVar("isce2_s1_source_digests", default=None)
_SOURCE_VERIFY = ContextVar("isce2_s1_source_verify", default=None)


def _source_identity(path):
    value = path.stat()
    return (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)


@contextmanager
def source_digest_session():
    """Share complete hashes of explicitly checked sources for one scene only.

    The regular SHA-256 and artifact verification functions always read the
    entire file. Input reuse is never persisted or inherited by a later worker.
    """
    existing = _SOURCE_VERIFY.get()
    if existing is not None:
        yield existing
        return
    checked = {}

    def current(path, identity):
        if _source_identity(path) != identity:
            raise ProcessingError("INPUT_CHANGED", "A verified scene source changed during processing")

    def verify(source, *, cancelled=None, progress=None):
        check_cancelled(cancelled)
        path = Path(source).resolve(strict=True)
        if path in checked:
            identity, value = checked[path]
            current(path, identity)
            if progress:
                progress(identity[2], identity[2])
            return value
        before = _source_identity(path)
        value = (sha256_file(path, cancelled=cancelled, progress=progress) if progress
                 else sha256_file(path, cancelled=cancelled))
        current(path, before)
        checked[path] = (before, value)
        return value

    def cached(path, *, cancelled=None, progress=None):
        if path in checked:
            return verify(path, cancelled=cancelled, progress=progress)
        return (sha256_file(path, cancelled=cancelled, progress=progress) if progress
                else sha256_file(path, cancelled=cancelled))

    token = _SOURCE_DIGESTS.set(cached)
    verify_token = _SOURCE_VERIFY.set(verify)
    try:
        yield verify
        for path, (identity, _) in checked.items():
            current(path, identity)
    finally:
        _SOURCE_VERIFY.reset(verify_token)
        _SOURCE_DIGESTS.reset(token)


def input_fingerprints(paths, *, cancelled=None, register_sources=False, progress=None):
    entries = []
    paths = sorted({Path(p).resolve() for p in paths}, key=str)
    sizes = {path: path.stat().st_size for path in paths} if progress else {}
    total = sum(sizes.values())
    completed = 0
    for path in paths:
        check_cancelled(cancelled)
        before = path.stat()
        verify = _SOURCE_VERIFY.get() if register_sources else None
        if register_sources and verify is None:
            raise RuntimeError('Source registration requires a source digest session')
        calculate = verify or _SOURCE_DIGESTS.get() or sha256_file
        if progress:
            def report(done, size):
                progress(completed + done, total)
            digest = calculate(path, cancelled=cancelled, progress=report)
            completed += sizes[path]
        else:
            digest = calculate(path, cancelled=cancelled)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ProcessingError('INPUT_CHANGED', 'An input changed while computing its checksum')
        entries.append({'path':str(path), 'size':after.st_size, 'mtime_ns':after.st_mtime_ns, 'sha256':digest})
    return entries


def assert_inputs_unchanged(entries):
    for entry in entries:
        stat = Path(entry['path']).stat()
        if (stat.st_size,stat.st_mtime_ns) != (entry['size'],entry['mtime_ns']):
            raise ProcessingError('INPUT_CHANGED', 'An input changed during processing')


def environment_record():
    import scipy
    import tifffile
    import h5py
    import erfa
    from ._native import backend_info
    return {'python':sys.version.split()[0], 'platform':platform.platform(),
            'numpy':np.__version__, 'scipy':scipy.__version__,
            'tifffile':tifffile.__version__, 'h5py':h5py.__version__,
            'pyerfa':erfa.__version__,
            'native':backend_info()}


class Deadline:
    def __init__(self, cancelled=None, seconds=None):
        self.cancelled = cancelled
        self.end = None if seconds is None else time.monotonic()+seconds

    def __call__(self):
        if self.end is not None and time.monotonic() > self.end:
            raise ProcessingError('DEADLINE_EXCEEDED', 'Processing exceeded the host-selected deadline')
        return bool(self.cancelled and self.cancelled())

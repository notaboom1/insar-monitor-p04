"""Small host-facing helpers for provenance, cancellation and safe output paths."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import platform
import sys
import threading
import time
from contextvars import ContextVar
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


def sha256_file(path, *, cancelled=None):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(8*1024*1024), b''):
            check_cancelled(cancelled)
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path, body):
    """Atomically replace one UTF-8 JSON journal, with no NaN or object pickle."""
    path = Path(path)
    temporary = path.with_name(path.name+'.writing')
    encoded = json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True,
                         allow_nan=False) + '\n'
    with temporary.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(encoded)
        stream.flush()
    temporary.replace(path)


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


def input_fingerprints(paths, *, cancelled=None):
    entries = []
    for path in sorted({Path(p).resolve() for p in paths}, key=str):
        check_cancelled(cancelled)
        before = path.stat()
        digest = sha256_file(path, cancelled=cancelled)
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

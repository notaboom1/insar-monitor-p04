"""Path safety checks that work on every supported Python version."""
from __future__ import annotations

from pathlib import Path


_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003


def is_junction(path: Path) -> bool:
    """Return whether *path* is a Windows directory junction.

    ``Path.is_junction`` was added in Python 3.12, while this package supports
    Python 3.11. On older Windows runtimes use the reparse metadata returned
    by ``lstat``; if the filesystem does not expose the tag, reject any
    reparse point conservatively. Callers separately reject symbolic links.
    """
    check = getattr(path, "is_junction", None)
    if callable(check):
        try:
            return bool(check())
        except (OSError, ValueError):
            return True

    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True

    attributes = getattr(info, "st_file_attributes", 0)
    if not attributes & _FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    tag = getattr(info, "st_reparse_tag", None)
    return tag is None or tag == _IO_REPARSE_TAG_MOUNT_POINT


def windows_extended_path(path: Path) -> Path:
    """Use the Windows extended-length namespace for local filesystem I/O."""
    import os
    if os.name != "nt":
        return path
    absolute = os.path.abspath(path)
    if absolute.startswith("\\\\?\\"):
        return Path(absolute)
    if absolute.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + absolute[2:])
    return Path("\\\\?\\" + absolute)

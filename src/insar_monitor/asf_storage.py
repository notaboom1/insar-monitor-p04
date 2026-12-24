"""Project-owned storage for large ASF files; queue journals remain local."""
from pathlib import Path
import json
import re

from .path_safety import is_junction, windows_extended_path


def project_base(project_directory, *, create=False):
    root = Path(project_directory)
    if not root.is_absolute() or not root.is_dir() or root.is_symlink() or is_junction(root):
        raise ValueError("Папка проекту недоступна або є посиланням.")
    root = root.resolve(strict=True)
    for name in ("SAR", "ASF"):
        root = root / name
        if root.is_symlink() or is_junction(root):
            raise ValueError("Посилання в папці даних ASF не підтримуються.")
        if create:
            root.mkdir(exist_ok=True)
        if root.exists() and not root.is_dir():
            raise ValueError("Шлях даних ASF не є папкою.")
    return root


def job_output(directory, record):
    project = record.get("asf_project_directory")
    if not project:
        return Path(directory) / "output"
    if record.get("kind") not in {"asf_safe", "asf_burst", "asf_stack", "asf_unpack"}:
        raise ValueError("Некоректний тип проектного завдання ASF.")
    job_id = record.get("id", "")
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise ValueError("Некоректний ідентифікатор завдання.")
    path = project_base(project)
    for name in ("jobs", job_id, "output"):
        path = path / name
        if path.is_symlink() or is_junction(path):
            raise ValueError("Посилання в папці завдання ASF не підтримуються.")
    return path


def cache_base(data_root, project_directory=None, *, create=True):
    if not project_directory:
        return Path(data_root)
    base = project_base(project_directory, create=create) / "cache"
    if base.is_symlink() or is_junction(base):
        raise ValueError("Посилання на кеш ASF не підтримується.")
    if create:
        base.mkdir(exist_ok=True)
    return base


def asf_download_present(output, kind, result):
    """Check for the published payload without hashing multi-gigabyte files on every poll.

    This is an availability check. Completion still requires the worker's integrity checks.
    """
    from .parent_slc import PARENT

    try:
        root = windows_extended_path(Path(output))
        if kind == "asf_safe":
            descriptor = result.get("asf_safe_report") or {}
            parent = descriptor.get("parent_slc_id")
            if descriptor.get("filename") != "asf-safe-report.json" or not isinstance(parent, str) or not re.fullmatch(PARENT, parent):
                return False
            report_path = root / "asf-safe-report.json"
            folder = root / "safe-download"
            archive = folder / (parent + ".zip")
            if any(p.is_symlink() or is_junction(p) for p in (report_path, folder, archive)):
                return False
            if not report_path.is_file() or report_path.stat().st_size > 1024 * 1024 or not archive.is_file():
                return False
            report = json.loads(report_path.read_text(encoding="utf-8"))
            return (report.get("parent_slc_id") == parent and type(report.get("bytes")) is int
                    and archive.stat().st_size == report["bytes"])
        if kind == "asf_burst":
            descriptor = result.get("asf_burst_report") or {}
            if descriptor.get("filename") != "asf-burst-report.json":
                return False
            report_path = root / "asf-burst-report.json"
            if report_path.is_symlink() or is_junction(report_path) or not report_path.is_file() or report_path.stat().st_size > 1024 * 1024:
                return False
            report = json.loads(report_path.read_text(encoding="utf-8"))
            safe = windows_extended_path(Path(report["validation"]["safe_path"]))
            if safe.is_symlink() or is_junction(safe) or not safe.is_dir() or safe.suffix.upper() != ".SAFE":
                return False
            safe = safe.resolve(strict=True)
            return safe.is_relative_to(root.resolve(strict=True)) and (safe / "manifest.safe").is_file()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False
    return False

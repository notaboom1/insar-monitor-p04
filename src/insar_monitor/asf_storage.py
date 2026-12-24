"""Project-owned storage for large ASF files; queue journals remain local."""
from pathlib import Path
import re

from .path_safety import is_junction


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

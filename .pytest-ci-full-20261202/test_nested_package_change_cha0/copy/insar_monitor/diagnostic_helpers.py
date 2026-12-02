"""Fail-closed boundaries for optional diagnostic helper programs."""
from __future__ import annotations

from pathlib import Path
import importlib.util
import subprocess
import sys


class DiagnosticBlocked(RuntimeError):
    """A diagnostic cannot run from the reproducible source snapshot."""


def require_tracked_helper(checkout: Path, relative_path: str) -> Path:
    """Resolve an executable helper only from a tracked source location."""
    root = Path(checkout).resolve()
    relative = Path(relative_path)
    if relative.is_absolute() or ".." in relative.parts or relative.parts[:2] != ("scripts", "helpers"):
        raise DiagnosticBlocked("Diagnostic helper must be declared under scripts/helpers")
    unresolved = root / relative
    candidate = unresolved.resolve()
    if not candidate.is_relative_to(root) or not candidate.is_file():
        raise DiagnosticBlocked(
            f"Required tracked helper is unavailable: {relative.as_posix()}; "
            "the diagnostic is BLOCKED and ignored work/ code will not be executed"
        )
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise DiagnosticBlocked("Diagnostic helper path contains a symlink")
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--error-unmatch", "--", relative.as_posix()],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DiagnosticBlocked("Cannot verify helper is tracked; diagnostic is BLOCKED") from exc
    if result.returncode != 0:
        raise DiagnosticBlocked(
            f"Required helper is not tracked by Git: {relative.as_posix()}; diagnostic is BLOCKED"
        )
    return candidate


def load_tracked_helper(checkout: Path, relative_path: str):
    """Import a helper only after confirming it is a tracked source file."""
    path = require_tracked_helper(checkout, relative_path)
    name = "_insar_tracked_helper_" + path.stem
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise DiagnosticBlocked(f"Cannot load tracked diagnostic helper: {relative_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(name, None)
        raise
    finally:
        if sys.path and sys.path[0] == str(path.parent):
            sys.path.pop(0)
    return module

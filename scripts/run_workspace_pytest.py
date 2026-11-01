"""Run tests with workspace-local temporary directories on ACL-limited Windows.

Only tmp_path placement changes; tests and assertions remain unchanged.
Each fixture receives an empty directory. Failed cleanup is reported/retained.
"""
from pathlib import Path
import shutil
import os
import sys
from uuid import uuid4
import warnings

import pytest

repo = Path(__file__).resolve().parents[1]
# Tests that import helper modules as ``scripts.*`` need the repository root
# on sys.path when this wrapper is invoked as a file rather than ``-m pytest``.
sys.path.insert(0, str(repo))
sys.path.insert(0, str(repo / "src"))


class WorkspaceTemporaryPaths:
    def __init__(self):
        self.workspace = (repo / "work").resolve()
        if os.name == "nt":
            self.workspace = Path("\\\\?\\" + str(self.workspace))
        self.root = self.workspace / ("test-temp-" + uuid4().hex)
        self.root.mkdir(parents=True)

    @pytest.fixture
    def tmp_path(self):
        path = self.root / uuid4().hex
        path.mkdir()
        yield path

    def cleanup(self):
        resolved = self.root.resolve()
        if resolved.parent != self.workspace or not resolved.name.startswith("test-temp-"):
            raise RuntimeError("Temporary cleanup target escaped workspace")
        try:
            shutil.rmtree(resolved)
        except OSError:
            warnings.warn(f"Test temporary files retained: {resolved}")


if __name__ == "__main__":
    plugin = WorkspaceTemporaryPaths()
    try:
        code = pytest.main(["-p", "no:cacheprovider", *sys.argv[1:]], plugins=[plugin])
    finally:
        plugin.cleanup()
    sys.exit(code)

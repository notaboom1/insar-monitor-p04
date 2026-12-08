from datetime import datetime, timedelta
from pathlib import Path
import subprocess
import sys
from types import ModuleType

import pytest

from insar_monitor.asf_burst2safe_compat import patch_duplicate_parent_metadata


class Node:
    def __init__(self, tag, text=None, children=()):
        self.tag = tag
        self.text = text
        self.children = list(children)

    def find(self, name):
        return next((item for item in self.children if item.tag == name), None)

    def findall(self, pattern):
        assert pattern == "*"
        return list(self.children)


def row(when, line):
    return Node("burst", children=[Node("azimuthTime", when), Node("line", str(line))])


class ListOfListElements:
    def __init__(self, lists, slc_lengths):
        self.inputs = [Node("list", children=items) for items in lists]
        self.time_field = "azimuthTime"
        self.has_line = True
        self.slc_lengths = slc_lengths

    def get_unique_elements(self):
        raise AssertionError("compatibility patch was not installed")


def install_fake_upstream(monkeypatch):
    package = ModuleType("burst2safe")
    package.__path__ = []
    base = ModuleType("burst2safe.base")
    base.ListOfListElements = ListOfListElements
    utils = ModuleType("burst2safe.utils")
    utils.set_text = lambda element, text: setattr(element, "text", str(text))
    monkeypatch.setitem(sys.modules, "burst2safe", package)
    monkeypatch.setitem(sys.modules, "burst2safe.base", base)
    monkeypatch.setitem(sys.modules, "burst2safe.utils", utils)


def test_duplicate_parent_xml_is_skipped_and_later_line_offsets_are_preserved(monkeypatch):
    install_fake_upstream(monkeypatch)
    patch_duplicate_parent_metadata("2.0.3")
    start = datetime(2024, 1, 5, 5, 14, 0)
    first = [row(start.isoformat(), 1), row((start + timedelta(seconds=1)).isoformat(), 2)]
    duplicate = [row(start.isoformat(), 1), row((start + timedelta(seconds=1)).isoformat(), 2)]
    next_slc = [row((start + timedelta(seconds=1)).isoformat(), 1),
                row((start + timedelta(seconds=2)).isoformat(), 2)]
    merger = ListOfListElements([first, duplicate, next_slc], [2, 2, 2])

    merged = merger.get_unique_elements()

    assert [item.find("azimuthTime").text for item in merged] == [
        start.isoformat(), (start + timedelta(seconds=1)).isoformat(),
        (start + timedelta(seconds=2)).isoformat(),
    ]
    assert [item.find("line").text for item in merged] == ["1", "2", "6"]


def test_compatibility_patch_rejects_unreviewed_burst2safe_versions(monkeypatch):
    install_fake_upstream(monkeypatch)

    with pytest.raises(RuntimeError, match="only reviewed for version 2.0.3"):
        patch_duplicate_parent_metadata("2.0.4")


def test_standalone_worker_loads_compatibility_adapter_under_isolated_python():
    repository = Path(__file__).resolve().parents[1]
    worker = repository / "src" / "insar_monitor" / "asf_local_worker.py"
    completed = subprocess.run(
        [sys.executable, "-I", "-B", str(worker)], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding="utf-8", errors="replace", timeout=30, shell=False)

    assert completed.returncode == 2
    assert "usage:" in completed.stderr.lower()
    assert "ModuleNotFoundError" not in completed.stderr

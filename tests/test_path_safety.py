from pathlib import Path

from insar_monitor.path_safety import is_junction


def test_is_junction_false_for_regular_file_and_directory(tmp_path: Path):
    file_path = tmp_path / "ordinary.txt"
    file_path.write_text("ok", encoding="utf-8")

    assert not is_junction(file_path)
    assert not is_junction(tmp_path)


def test_is_junction_false_for_missing_path(tmp_path: Path):
    assert not is_junction(tmp_path / "missing")


def test_is_junction_uses_runtime_method_when_available(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "is_junction", lambda self: self.name == "linked", raising=False)

    assert is_junction(tmp_path / "linked")
    assert not is_junction(tmp_path / "ordinary")

from pathlib import Path

import pytest

from insar_monitor import provenance


def _checkout(tmp_path: Path, monkeypatch) -> Path:
    root = tmp_path / "checkout"
    package = root / "src" / "insar_monitor"
    package.mkdir(parents=True)
    (package / "provenance.py").write_text("# package source\n", encoding="utf-8")
    (root / "scripts").mkdir()
    (root / "scripts" / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nversion='0.1'\n", encoding="utf-8")
    monkeypatch.setattr(provenance, "__file__", str(package / "provenance.py"))
    return root


def test_checkout_identity_includes_scripts_and_build_config(tmp_path, monkeypatch):
    root = _checkout(tmp_path, monkeypatch)
    original = provenance.source_identity(root)
    assert "scripts/helper.py" in original["paths"]
    assert "pyproject.toml" in original["paths"]

    helper = root / "scripts" / "helper.py"
    helper.write_text("VALUE = 2\n", encoding="utf-8")
    after_script_change = provenance.source_identity(root)
    assert original["sha256"] != after_script_change["sha256"]

    config = root / "pyproject.toml"
    config.write_text("[project]\nversion='0.2'\n", encoding="utf-8")
    after_config_change = provenance.source_identity(root)
    assert after_script_change["sha256"] != after_config_change["sha256"]


def test_checkout_identity_refuses_a_root_that_does_not_own_imported_package(tmp_path, monkeypatch):
    _checkout(tmp_path, monkeypatch)
    other = tmp_path / "other"
    (other / "src" / "insar_monitor").mkdir(parents=True)
    with pytest.raises(ValueError, match="does not own the imported package"):
        provenance.source_identity(other)

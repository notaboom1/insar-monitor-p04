from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_desktop_asf_handoff_and_esd_form_contracts():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the offline desktop form contract harness")
    result = subprocess.run(
        [node, str(ROOT / "tests" / "desktop_form_contract.js"),
         str(ROOT / "src" / "insar_monitor" / "desktop_web" / "app.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "desktop form contracts passed" in result.stdout
    html = (ROOT / "src" / "insar_monitor" / "desktop_web" / "index.html").read_text(encoding="utf-8")
    assert 'id="safe-polarization"' in html
    assert 'id="esd-residual-tolerance"' in html
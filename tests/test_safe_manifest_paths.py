"""Isolated upstream Windows-compatibility tests; lxml belongs to SAR runtime."""
import pytest
pytest.importorskip("lxml")
from scripts.safe_manifest_paths import normalize_generated_manifest


def test_normalize_preserves_original_and_radar_bytes(tmp_path):
    safe = tmp_path / "synthetic.SAFE"
    (safe / "measurement").mkdir(parents=True)
    payload = safe / "measurement/x.tiff"
    payload.write_bytes(b"synthetic radar bytes")
    original = b'<m><fileLocation href="./measurement\\x.tiff"/></m>'
    (safe / "manifest.safe").write_bytes(original)
    normalize_generated_manifest(safe)
    assert b'./measurement/x.tiff' in (safe / "manifest.safe").read_bytes()
    assert (tmp_path / "synthetic.SAFE-manifest-original.xml").read_bytes() == original
    assert payload.read_bytes() == b"synthetic radar bytes"


@pytest.mark.parametrize("href", ["../outside", "https://example.test/x", "./x/../outside", "C:/outside"])
def test_normalize_refuses_unsafe_reference_without_rewrite(tmp_path, href):
    safe = tmp_path / "synthetic.SAFE"
    safe.mkdir()
    original = f'<m><fileLocation href="{href}"/></m>'.encode()
    (safe / "manifest.safe").write_bytes(original)
    with pytest.raises(RuntimeError):
        normalize_generated_manifest(safe)
    assert (safe / "manifest.safe").read_bytes() == original

"""Desktop local-job viewer tests using the test suite's synthetic SAFE fixture."""

import json
from base64 import b64decode
from io import BytesIO

import numpy as np
import pytest
from PIL import Image
from test_native_desktop import (
    authenticate,
    client_for,
    finish,
    use_source_tree_for_worker,
)
from test_native_pipeline import _safe_input, _sbas_input

from insar_monitor.desktop_coreg import _assets, _image, _index
from insar_monitor.processing.native_pipeline import run_native_job, validate_native_job


def test_incremental_receipt_is_readable_before_stack_completion(tmp_path):
    spec = validate_native_job(_safe_input(tmp_path, 3, 1))
    root = tmp_path / "run" / "safe_stack"
    seen = []

    def check(event):
        if event.get("stage") != "coregister_acquisition" or event.get("index") != 1:
            return
        doc = json.loads((root / "manifest.json").read_text())
        assert not doc.get("artifacts")
        index = _index({"state": "RUNNING"}, spec, doc)
        assert index["dates"] == ["20240113"]
        assert index["completed_pairs"] == 1
        assert index["total_pairs"] == 2
        files, details = _assets(root, doc, "20240113", 0)
        assert (
            _image(files, details["shape"], tuple(details["window"]), None, 64)[
                "valid_samples"
            ]
            > 0
        )
        seen.append(index)

    run_native_job(spec, tmp_path / "run", progress=check)
    assert len(seen) == 1


@pytest.mark.parametrize("method", ["ps", "sbas"])
def test_local_job_preview_pixel_masks_and_corruption(tmp_path, monkeypatch, method):
    use_source_tree_for_worker(monkeypatch)
    spec = _safe_input(tmp_path, 5 if method == "ps" else 3, 1, method=method)
    if method == "ps":
        spec["pixel_roi"] = {"space": "wgs84", "bbox": [4.074, 0.576, 4.089, 0.583]}
    with client_for(tmp_path) as client:
        assert client.get("/api/jobs/" + "1" * 32 + "/coreg").status_code == 401
        authenticate(client)
        queue = client.app.state.queue
        job = queue.submit(spec)
        base = "/api/jobs/" + job["id"] + "/coreg"
        final = finish(queue, job["id"], timeout=60)
        assert final["state"] == "COMPLETED", final.get("error")
        root = queue.root / job["id"] / "output" / "safe_stack"
        index = client.get(base).json()
        assert index["dates"][:2] == ["20240113", "20240125"]
        assert index["reference"] == "20240101"
        assert not index["scientific_acceptance"]
        url = base + "/20240113/0"
        img = client.get(url).json()
        assert img["esd_residual_px"] is None and img["esd_applied"] is False
        assert img["shape"] == [48, 60]
        ref = root / "reference/burst_0000"
        sec = root / "coregistered/20240113/burst_0000/full"
        source = np.load(sec / "secondary.npy")
        a, b, c, d = img["window"]
        sy, _, sx, _ = img["storage_window"]
        valid = (
            np.load(ref / ("roi_mask.npy" if method == "ps" else "valid.npy")) != 0
        ) & (np.load(sec / "valid.npy") != 0)
        rgba = np.asarray(Image.open(BytesIO(b64decode(img["png"]))))
        np.testing.assert_array_equal(rgba[:, :, 3], valid[a-sy:b-sy, c-sx:d-sx] * 255)
        assert img["valid_samples"] == int(valid.sum())
        assert client.get(url).json() == img
        sample = client.get(url + "?row=24&col=30").json()
        assert sample["valid"]
        assert sample["secondary_amplitude"] == pytest.approx(
            abs(complex(source[24-sy, 30-sx]))
        )
        assert sample["latitude"] == np.load(ref / "latitude.npy")[24-sy, 30-sx]
        if method == "sbas":
            r, c = np.argwhere(~valid)[0]
            missing = client.get(url + f"?row={r+sy}&col={c+sx}").json()
            assert not missing["valid"] and missing["master_amplitude"] is None
            assert (
                missing["longitude"] is None and missing["secondary_amplitude"] is None
            )
        assert client.get(url + "?box=20,26,26,35").json()["preview_shape"] == [6, 9]
        assert max(client.get(url + "?side=32").json()["preview_shape"]) <= 32
        for bad in (
            "?box=0,200,5,10",
            "?box=1,3",
            "?box=1,2,4,4",
            "?row=0",
            "?row=-1&col=0",
        ):
            assert client.get(url + bad).status_code == 400
        assert client.get(url + "?side=1201").status_code == 422
        assert client.get(base + "/20240113/9").status_code == 404
        assert client.get(base + "/19990101/0").status_code == 404
        # Same-size mutations must also invalidate a previously cached image.
        path = sec / "secondary.npy"
        with path.open("r+b") as buf:
            buf.seek(-1, 2)
            byte = buf.read(1)
            buf.seek(-1, 2)
            buf.write(bytes([byte[0] ^ 1]))
        assert client.get(url).status_code == 400
        path.unlink()
        assert client.get(url).status_code == 400


def test_reject_unrelated_jobs(tmp_path, monkeypatch):
    use_source_tree_for_worker(monkeypatch)
    with client_for(tmp_path) as client:
        authenticate(client)
        queue = client.app.state.queue
        job = queue.submit(_sbas_input(tmp_path))
        assert client.get("/api/jobs/" + job["id"] + "/coreg").status_code == 409
        finish(queue, job["id"])

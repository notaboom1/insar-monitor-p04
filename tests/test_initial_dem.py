"""Offline DSM/geoid fixtures. No real scenes and no network."""

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path

import httpx
import numpy as np
import pytest
import rasterio
from affine import Affine

from insar_monitor import initial_dem as dem
from isce2_s1.geometry import RegularDEM


def raster(path, *, geoid=False, x=10, y=51, datum=None, crs=4326, unit="m", value=120.0, region=(10, 51)):
    w, h = (8640, 4321) if geoid else (2400, 3600)
    dx, dy = (1 / 24, 1 / 24) if geoid else (1 / w, 1 / h)
    transform = Affine(dx, 0, (-180 if geoid else x) - dx / 2, 0, -dy, (90 if geoid else y + 1) + dy / 2)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=w,
        height=h,
        count=1,
        dtype="float32",
        transform=transform,
        crs=crs,
        tiled=True,
        compress="deflate",
        nodata=-9999,
        sparse_ok=True,
    ) as ds:
        ds.update_tags(AREA_OR_POINT="Point")
        if datum:
            ds.update_tags(vertical_datum=datum)
        ds.set_band_unit(1, unit)
        if geoid:
            ds.update_tags(TYPE="VERTICAL_OFFSET_GEOGRAPHIC_TO_VERTICAL", target_crs_epsg_code="3855")
            ds.set_band_description(1, "geoid_undulation")
        for _, win in ds.block_windows(1):
            west = transform.c + win.col_off * dx
            north = transform.f - win.row_off * dy
            east, south = west + win.width * dx, north - win.height * dy
            left, bottom = region
            if west < left + 1 and east > left and north > bottom and south < bottom + 1:
                ds.write(np.full((win.height, win.width), value, "f4"), 1, window=win)
    return path.read_bytes()


def sources(tmp_path, monkeypatch, *, value=42.5):
    base = tmp_path / "проєкт з пробілом"
    base.mkdir()
    geoid = raster(tmp_path / "n.tif", geoid=True, value=value, crs=4979)
    properties = dict(
        name=dem.GEOID,
        source_crs_code="EPSG:4979",
        target_crs_code="EPSG:3855",
        sha256sum=hashlib.sha256(geoid).hexdigest(),
    )
    payloads = {
        dem.PROJ + "files.geojson": json.dumps({"features": [{"properties": properties}]}).encode(),
        dem.PROJ + dem.GEOID: geoid,
        dem._url(10, 51): raster(tmp_path / "h.tif"),
    }
    calls = []

    @contextmanager
    def stream(method, url, **kw):
        assert method == "GET" and not kw["trust_env"] and not kw["follow_redirects"]
        calls.append(url)
        data = payloads[url]
        yield httpx.Response(200, headers={"Content-Length": str(len(data))}, stream=httpx.ByteStream(data))

    monkeypatch.setattr(dem.httpx, "stream", stream)
    return dict(base=str(base), bounds=[10.4, 51.4, 10.5, 51.5]), payloads, calls


@pytest.mark.parametrize("n", [42.5, -12.25])
def test_datum_sign_cache_and_tamper(tmp_path, monkeypatch, n):
    spec, _, calls = sources(tmp_path, monkeypatch, value=n)
    events = []
    result = dem.build_dem(spec, events.append, lambda: False)
    assert not result["reused"] and len(calls) == 3
    assert events[-1]["fraction"] > 0.9
    product = RegularDEM.load(result["path"])
    assert np.allclose(product.heights, 120 + n, atol=1.0e-5)
    assert product.latitudes[0] <= 51.35 and product.longitudes[-1] >= 10.55
    assert dem.build_dem(spec, events.append, lambda: False)["reused"] and len(calls) == 3
    Path(result["path"]).write_bytes(b"damaged")
    with pytest.raises(ValueError, match="DEM_CHECKSUM"):
        dem.build_dem(spec, events.append, lambda: False)


@pytest.mark.parametrize("bad", [dict(datum="EGM96"), dict(unit="ft"), dict(crs=3857), dict(value=-9999)])
def test_reject_invalid_tile(tmp_path, bad):
    path = tmp_path / "bad.tif"
    raster(path, **bad)
    with pytest.raises(ValueError, match="DEM_"):
        dem._heights(
            {(10, 51): path}, np.arange(37440, 37442) / 3600, np.arange(185040, 185043) / 3600, lambda: False
        )


def test_missing_grid_and_limits(tmp_path, monkeypatch):
    spec, payloads, calls = sources(tmp_path, monkeypatch)
    payloads[dem.PROJ + dem.GEOID] = b"untrusted"
    with pytest.raises(ValueError, match="DEM_CHECKSUM"):
        dem.build_dem(spec, lambda _: None, lambda: False)
    assert len(calls) == 2
    assert not list(tmp_path.rglob("*.part")) and not list(tmp_path.rglob("*.npz"))
    with pytest.raises(ValueError, match="DEM_LIMIT"):
        dem.layout([-20, 1, 9, 10])
    with pytest.raises(ValueError, match="DEM_EXTENT"):
        dem.layout([-180, 1, -179, 2])
    monkeypatch.setattr(dem, "QUOTA", 1)
    with pytest.raises(ValueError, match="DEM_DISK"):
        dem.build_dem(spec, lambda _: None, lambda: False)


def test_unavailable_and_cancel(tmp_path, monkeypatch):
    spec, _, _ = sources(tmp_path, monkeypatch)

    def offline(*args, **kwargs):
        raise httpx.ConnectTimeout("offline")

    with pytest.raises(InterruptedError):
        dem.build_dem(spec, lambda _: None, lambda: True)
    monkeypatch.setattr(dem.httpx, "stream", offline)
    with pytest.raises(ValueError, match="DEM_NETWORK"):
        dem.build_dem(spec, lambda _: None, lambda: False)
    assert not list(tmp_path.rglob("*.part"))


def test_ps_los_is_not_absolute(tmp_path):
    from insar_monitor.desktop_dem import iter_height_csv

    source = tmp_path / "motion.csv"
    source.write_text("id,x,y,los_mm,coherence\n1,0,0,5,.9\n")
    with pytest.raises(ValueError):
        list(iter_height_csv(source))


def test_project_dem_worker_cached_offline(tmp_path, monkeypatch):
    from insar_monitor.desktop_jobs import atomic_json, sha256_file
    from insar_monitor.desktop_multi_iw import plan_area
    from test_multi_iw import inputs
    from test_native_desktop import authenticate, client_for, finish, use_source_tree_for_worker

    use_source_tree_for_worker(monkeypatch)
    body = inputs(tmp_path)
    plan = plan_area(body["area"])
    tiles = dem.layout(plan["dem_bounds"])[-1]
    with client_for(tmp_path) as client:
        headers = authenticate(client)
        project = client.post(
            "/api/projects", headers=headers, json={"name": "Місцевість", "parent_directory": str(tmp_path)}
        ).json()["project"]
        q = client.app.state.queue
        cache = Path(q.project_directory(project["id"])) / ".sarvex-dem-v1"
        cache.mkdir()

        def seed(url, payload):
            path = cache / url.rsplit("/", 1)[-1]
            path.write_bytes(payload)
            atomic_json(
                path.with_suffix(path.suffix + ".json"),
                dict(url=url, bytes=len(payload), sha256=sha256_file(path)),
            )

        geoid = raster(tmp_path / "geoid.tif", geoid=True, crs=4979, region=tiles[0], value=20.0)
        seed(dem.PROJ + dem.GEOID, geoid)
        props = dict(
            name=dem.GEOID,
            source_crs_code="EPSG:4979",
            target_crs_code="EPSG:3855",
            sha256sum=hashlib.sha256(geoid).hexdigest(),
        )
        seed(dem.PROJ + "files.geojson", json.dumps({"features": [{"properties": props}]}).encode())
        for x, y in tiles:
            seed(dem._url(x, y), raster(tmp_path / "tile.tif", x=x, y=y, region=(x, y)))
        payload = dict(project_id=project["id"], area=body["area"], plan_id=plan["id"])
        for previous in (False, True):
            response = client.post("/api/processing/initial-dem", json=payload, headers=headers)
            assert response.status_code == 201, response.text
            done = finish(q, response.json()["id"], 60)
            assert done["state"] == "COMPLETED", done.get("error")
            report = done["result"]["report"]
            assert report["reused"] is previous
            assert Path(report["path"]).parent == cache
            assert np.allclose(RegularDEM.load(report["path"]).heights, 140.0)
        other = dict(body, project_id=project["id"], dem_job=done["id"])
        rejected = client.post("/api/processing/iw-runs", json=other, headers=headers)
        assert rejected.status_code == 400 and "DEM" in rejected.text

        # A valid enrollment binds the worker to this exact DEM content.
        other["specification"]["dem"] = report["path"]
        schedule = q._schedule
        monkeypatch.setattr(q, "_schedule", lambda: None)
        batch = client.post("/api/processing/iw-runs", json=other, headers=headers)
        assert batch.status_code == 201, batch.text
        assert len(batch.json()["jobs"]) == 2, batch.json()["blocked"]
        Path(report["path"]).write_bytes(b"changed after preflight")
        monkeypatch.setattr(q, "_schedule", schedule)
        for child_id in batch.json()["jobs"].values():
            job = finish(q, child_id, 60)
            assert job["state"] == "FAILED" and "DEM changed" in job["error"]["message"]


def test_adaptive_memory_and_blocked_output(tmp_path, monkeypatch):
    monkeypatch.setattr(dem, "available_memory", lambda: 8 * 1024**3)
    x0, y0, x1, y1, _ = dem.layout([10, 51, 12, 52])
    assert (x1 - x0 + 1) * (y1 - y0 + 1) > 24_000_000
    monkeypatch.setattr(dem, "available_memory", lambda: 1000000)
    with pytest.raises(ValueError, match="DEM_LIMIT"):
        dem.layout([10, 51, 12, 52])
    monkeypatch.setattr(dem, "available_memory", lambda: 8 * 1024**3)
    spec, _, _ = sources(tmp_path, monkeypatch)
    calls = []
    original = dem._heights

    def observed(paths, lon, lat, cancelled):
        calls.append(len(lat))
        return original(paths, lon, lat, cancelled)

    monkeypatch.setattr(dem, "_heights", observed)
    with pytest.raises(InterruptedError):
        dem.build_dem(spec, lambda _: None, lambda: len(calls) >= 2)
    assert not list(tmp_path.rglob("*.part")) and not list(tmp_path.rglob("*.npz"))
    calls.clear()
    result = dem.build_dem(spec, lambda _: None, lambda: False)
    grid = RegularDEM.load(result["path"])
    assert len(calls) > 1 and sum(calls) == len(grid.latitudes) and max(calls) <= dem.BLOCK_ROWS
    assert np.allclose(grid.heights, 162.5)


def test_stream_without_length_stays_bounded_and_recoverable(tmp_path, monkeypatch):
    from contextlib import contextmanager

    payload = b"abc" * 56

    @contextmanager
    def stream(method, url, **kw):
        yield httpx.Response(200, stream=httpx.ByteStream(payload))

    monkeypatch.setattr(dem.httpx, "stream", stream)
    url = dem._url(10, 51)

    def fetch(limit=1024):
        return dem._fetch(tmp_path, url, limit, lambda: False, lambda fraction: None)

    with pytest.raises(ValueError, match="DEM_LIMIT"):
        fetch(42)
    assert not list(tmp_path.glob("*.part"))
    replace = dem.os.replace

    def simulate_crash(src, dst):
        if str(src).endswith(".json.pending"):
            raise OSError("interrupted between data and receipt")
        replace(src, dst)

    monkeypatch.setattr(dem.os, "replace", simulate_crash)
    with pytest.raises(OSError, match="interrupted"):
        fetch()
    monkeypatch.setattr(dem.os, "replace", replace)
    assert len(list(tmp_path.glob("*.pending"))) == 1

    def offline(*args, **kwargs):
        pytest.fail("A committed download must survive offline recovery")

    monkeypatch.setattr(dem.httpx, "stream", offline)
    path, meta = fetch()
    assert path.read_bytes() == payload and meta["bytes"] == len(payload)
    assert not list(tmp_path.glob("*.pending"))
    regular = path.with_suffix(".tif.json")
    regular.rename(regular.with_suffix(".json.pending"))
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="DEM_CHECKSUM"):
        fetch()
    assert path.read_bytes() == b"changed"

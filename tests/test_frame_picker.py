import pytest
from pydantic import ValidationError

from insar_monitor import asf_availability
from insar_monitor.catalogue import AsfCatalogue
from conftest import FakeSDK, sdk_product


def test_frame_availability_is_grouped_by_orbit_and_direction(monkeypatch, request_model):
    def feature(orbit, direction, frame, pol="VV+VH"):
        return {"properties": {"pathNumber": orbit, "flightDirection": direction,
                               "frameNumber": frame, "polarization": pol}}
    class Source:
        def __init__(self, *args, **kwargs): pass
        def lookup(self, params, *, deadline):
            return [feature(103, "ASCENDING", 373), feature(103, "ASCENDING", 374),
                    feature(103, "ASCENDING", 373), feature(103, "DESCENDING", 380),
                    feature(42, "DESCENDING", None), feature(42, "DESCENDING", 390, "HH")]
    monkeypatch.setattr(asf_availability, "AsfHttpSource", Source)
    query = request_model.model_copy(update={"slc_polarization": "VV+VH"})
    result = asf_availability.available_orbits(query, "SLC")
    frames = {(r["relative_orbit"], r["direction"]): r["frame_numbers"] for r in result["frames"]}
    assert frames == {(103, "ASCENDING"): [373, 374], (103, "DESCENDING"): [380]}
    assert result["catalogue_complete"]


def test_multiple_frames_sent_and_filtered(request_model):
    products = [sdk_product(ident=str(n)) for n in (373, 374, 380)]
    for product, n in zip(products, (373, 374, 380)):
        product.properties["frameNumber"] = n
    sdk = FakeSDK([products])
    result = AsfCatalogue(sdk).search(request_model.model_copy(update={"frame_numbers": [373, 380]}))
    assert sdk.kwargs["frame"] == "373,380"
    assert [p.frame_number for p in result.products] == [373, 380]
    assert result.rejected[0]["reason"] == "WRONG_FRAME"


@pytest.mark.parametrize("frames", [[], [True], [1, 1], [7201], [-1], ["373"]])
def test_invalid_frames(request_model, frames):
    data = request_model.model_dump()
    data["frame_numbers"] = frames
    with pytest.raises(ValidationError):
        type(request_model).model_validate(data)


def test_legacy_and_multiple_cannot_be_combined(request_model):
    data = request_model.model_dump()
    data.update(frame_number=373, frame_numbers=[374])
    with pytest.raises(ValidationError):
        type(request_model).model_validate(data)


def test_frame_picker_follows_selected_orbits(tmp_path):
    import json
    import os
    import subprocess
    import sys
    import time

    if not os.getenv("SARVEX_TEST_BROWSER"):
        pytest.skip("Set SARVEX_TEST_BROWSER")
    pw = pytest.importorskip("playwright.sync_api")
    launch = tmp_path / "launch.json"
    server = subprocess.Popen(
        [sys.executable, "-m", "insar_monitor.desktop", "--no-browser",
         "--data-directory", str(tmp_path / "db"), "--connection-file", str(launch)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(300):
            if launch.is_file(): break
            assert server.poll() is None
            time.sleep(.1)
        info = json.loads(launch.read_text(encoding="utf-8"))
        with pw.sync_playwright() as runtime:
            browser = runtime.chromium.launch(executable_path=os.environ["SARVEX_TEST_BROWSER"], headless=True)
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            errors, queries = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            def availability(route):
                body = route.request.post_data_json
                if body["phase"] == "bounds":
                    route.fulfill(json={"first_date": "2014-10-01", "last_date": "2026-12-18"})
                else:
                    route.fulfill(json={"catalogue_complete": True, "orbits": [
                        {"relative_orbit": 103, "directions": ["ASCENDING"]},
                        {"relative_orbit": 104, "directions": ["ASCENDING"]}],
                        "frames": [
                        {"relative_orbit": 103, "direction": "ASCENDING", "frame_numbers": [373, 374]},
                        {"relative_orbit": 104, "direction": "ASCENDING", "frame_numbers": [380]}]})
            def search(route):
                queries.append(route.request.post_data_json["query"])
                route.fulfill(json={"archives": [], "catalogue_complete": True, "metadata_valid": True})
            page.route("**/api/asf-availability", availability)
            page.route("**/api/asf-full-slcs/search", search)
            page.goto(info["bootstrap_url"])
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("Frame picker test")
            page.locator("#new-project-parent").evaluate("(e,p)=>e.value=p", str(tmp_path))
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="data"]').click()
            page.evaluate("""() => {
              const type=document.querySelector('#asf-file-type');type.value='SLC';
              document.querySelector('#asf-stack-direction').value='ASCENDING';
              document.querySelector('#asf-stack-start').value='2026-01-01';
              document.querySelector('#asf-stack-end').value='2026-12-18';
              const aoi=document.querySelector('#asf-stack-aoi');
              aoi.value=JSON.stringify({type:'Polygon',coordinates:[[[20,50],[21,50],[21,51],[20,51],[20,50]]]});
              document.querySelector('#asf-stack-points').value='';
              type.dispatchEvent(new Event('change',{bubbles:true}));
            }""")
            pw.expect(page.locator("#asf-orbit-summary")).to_be_enabled(timeout=15000)
            page.locator("#asf-orbit-summary").click()
            page.locator('#asf-orbit-options input[value="103"]').check()
            page.evaluate("document.querySelector('#asf-orbit-popover').hidePopover()")
            pw.expect(page.locator("#asf-frame-summary")).to_have_text("Усі доступні")
            page.locator("#asf-frame-summary").click()
            assert page.locator("#asf-frame-options input").count() == 2
            page.locator('#asf-frame-options input[value="373"]').check()
            page.locator('#asf-frame-options input[value="374"]').check()
            page.evaluate("document.querySelector('#asf-frame-popover').hidePopover()")
            with page.expect_response("**/api/asf-full-slcs/search"):
                page.locator("#asf-full-slc-search").click()
            assert queries[-1]["frame_numbers"] == [373, 374]
            page.locator("#asf-frame-summary").click()
            page.locator("#asf-frame-options button").click()
            with page.expect_response("**/api/asf-full-slcs/search"):
                page.locator("#asf-full-slc-search").click()
            assert "frame_numbers" not in queries[-1]
            assert not errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=20)

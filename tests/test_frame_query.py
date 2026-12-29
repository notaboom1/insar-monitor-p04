import pytest
from pydantic import ValidationError

from insar_monitor.catalogue import AsfCatalogue
from conftest import FakeSDK, sdk_product


@pytest.mark.parametrize("frame", [0, 373, 7200])
def test_frame_is_sent_and_checked(request_model, frame):
    query = request_model.model_copy(update={"frame_number": frame})
    matching = sdk_product(ident="MATCH")
    matching.properties["frameNumber"] = str(frame)
    other = sdk_product(ident="OTHER")
    other.properties["frameNumber"] = (frame + 1) % 7201
    unknown = sdk_product(ident="UNKNOWN")
    sdk = FakeSDK([[matching, other, unknown]])
    result = AsfCatalogue(sdk).search(query)
    assert sdk.kwargs["frame"] == frame
    assert [p.granule_id for p in result.products] == ["MATCH"]
    assert [r["reason"] for r in result.rejected] == ["WRONG_FRAME", "WRONG_FRAME"]


def test_no_frame_keeps_all_results(request_model):
    sdk = FakeSDK([[sdk_product()]])
    result = AsfCatalogue(sdk).search(request_model)
    assert "frame" not in sdk.kwargs
    assert len(result.products) == 1


@pytest.mark.parametrize("frame", [-1, 7201, True, 3.5, "373"])
def test_invalid_frame_rejected(request_model, frame):
    data = request_model.model_dump()
    data["frame_number"] = frame
    with pytest.raises(ValidationError):
        type(request_model).model_validate(data)


def test_frame_does_not_change_burst_queries(request_model):
    sdk = FakeSDK([[sdk_product(kind="BURST", polarization="VV")]])
    result = AsfCatalogue(sdk).search(request_model.model_copy(update={"frame_number": 373}), bursts=True)
    assert "frame" not in sdk.kwargs
    assert len(result.products) == 1


def test_optional_frame_in_browser(tmp_path):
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
            if launch.is_file():
                break
            assert server.poll() is None
            time.sleep(0.1)
        info = json.loads(launch.read_text(encoding="utf-8"))
        with pw.sync_playwright() as runtime:
            browser = runtime.chromium.launch(executable_path=os.environ["SARVEX_TEST_BROWSER"], headless=True)
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            queries = []
            def handle(route):
                queries.append(route.request.post_data_json["query"])
                route.fulfill(json={"archives": [], "catalogue_complete": True, "metadata_valid": True})
            page.route("**/api/asf-full-slcs/search", handle)
            page.goto(info["bootstrap_url"])
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("Frame test")
            page.locator("#new-project-parent").evaluate("(e,p)=>e.value=p", str(tmp_path))
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="data"]').click()
            page.evaluate("""() => {
                window.sarvexRequireOrbit=()=>{};
                const type=document.querySelector('#asf-file-type');
                type.value='SLC';type.dispatchEvent(new Event('change',{bubbles:true}));
                document.querySelector('#asf-stack-start').value='2026-01-01';
                document.querySelector('#asf-stack-end').value='2026-12-18';
                document.querySelector('#asf-stack-aoi').value=JSON.stringify({
                  type:'Polygon',coordinates:[[[20,50],[21,50],[21,51],[20,51],[20,50]]]});
                document.querySelector('#asf-stack-points').value='';
            }""")
            pw.expect(page.locator("#asf-frame-field")).to_be_visible()
            pw.expect(page.locator("#asf-frame-summary")).to_have_text("Усі доступні")
            with page.expect_response("**/api/asf-full-slcs/search"):
                page.locator("#asf-full-slc-search").click()
            assert "frame_numbers" not in queries[-1]
            page.evaluate("window.sarvexRestoreFrames([373])")
            pw.expect(page.locator("#asf-frame-summary")).to_have_text("373")
            with page.expect_response("**/api/asf-full-slcs/search"):
                page.locator("#asf-full-slc-search").click()
            assert queries[-1]["frame_numbers"] == [373]
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=20)

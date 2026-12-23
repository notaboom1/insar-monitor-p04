"""Full SAFE results show all returned frames without a duplicate filter."""
import json
import os
import subprocess
import sys
import time

import pytest


@pytest.mark.skipif(not os.getenv("SARVEX_TEST_BROWSER"), reason="Set SARVEX_TEST_BROWSER")
def test_full_safe_results_without_duplicate_frame_filter(tmp_path):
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
        def box(w, s, e, n):
            return {"type": "Polygon", "coordinates": [[[w,s],[e,s],[e,n],[w,n],[w,s]]]}
        archives = [
            {"parent_slc_id": name, "platform": "Sentinel-1D", "direction": "ASCENDING",
             "relative_orbit": 131, "absolute_orbit": 5947, "acquired_at": "2026-12-17T16:13:38Z",
             "frame_number": frame, "footprint": footprint, "url": "https://example.org/"}
            for name, frame, footprint in [
                ("A", 373, box(20,50,22,52)), ("B", 380, box(23,50,25,52)),
                ("C", 375, box(20,50,21,52)), ("D", None, box(20,50,21,52))]]
        with pw.sync_playwright() as runtime:
            browser = runtime.chromium.launch(executable_path=os.environ["SARVEX_TEST_BROWSER"], headless=True)
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/api/asf-full-slcs/search", lambda route: route.fulfill(
                json={"archives": archives, "catalogue_complete": True, "metadata_valid": True}))
            page.goto(info["bootstrap_url"])
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("SAFE coverage")
            page.locator("#new-project-parent").evaluate("(e,p)=>e.value=p", str(tmp_path))
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="data"]').click()
            page.evaluate("""aoi => {
                window.sarvexRequireOrbit=()=>{};
                document.querySelector('#asf-file-type').value='SLC';
                document.querySelector('#asf-file-type').dispatchEvent(new Event('change',{bubbles:true}));
                document.querySelector('#asf-stack-direction').value='ASCENDING';
                document.querySelector('#asf-stack-start').value='2026-01-01';
                document.querySelector('#asf-stack-end').value='2026-12-18';
                document.querySelector('#asf-stack-aoi').value=JSON.stringify(aoi);
                document.querySelector('#asf-stack-points').value='';
            }""", box(20,50,21,51))
            page.locator("#asf-full-slc-search").click()
            rows = page.locator("#asf-full-slc-search-list .full-slc-item")
            page.wait_for_timeout(500)
            pw.expect(rows).to_have_count(4)
            pw.expect(rows.nth(0)).to_be_visible()
            pw.expect(rows.nth(1)).to_be_visible()
            pw.expect(rows.nth(2)).to_be_visible()
            pw.expect(rows.nth(3)).to_be_visible()
            pw.expect(rows.nth(3)).to_be_visible()
            pw.expect(page.get_by_label("Фільтр Frame")).to_have_count(0)
            pw.expect(page.get_by_label("Включати сусідні ±2 кадри")).to_have_count(0)
            rows.nth(0).locator("input[type=checkbox]").check()
            pw.expect(page.locator("#asf-full-slc-cart-add")).to_be_enabled()
            pw.expect(rows.nth(3)).to_be_visible()
            assert not errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=20)

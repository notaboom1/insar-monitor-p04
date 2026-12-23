import json
import os
import subprocess
import sys
import time

import pytest

from insar_monitor.models import SearchRequest


@pytest.mark.skipif(not os.getenv("SARVEX_TEST_BROWSER"), reason="Set SARVEX_TEST_BROWSER")
def test_legacy_dual_pol_does_not_break_orbit_or_safe_search(tmp_path):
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
            queries, errors = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            def availability(route):
                body = route.request.post_data_json
                queries.append(body["query"])
                SearchRequest.model_validate(body["query"])
                if body["phase"] == "bounds":
                    route.fulfill(json={"first_date": "2014-10-01", "last_date": "2026-12-18"})
                else:
                    route.fulfill(json={"catalogue_complete": True,
                        "orbits": [{"relative_orbit": 103, "directions": ["ASCENDING"]}],
                        "frames": [{"relative_orbit": 103, "direction": "ASCENDING", "frame_numbers": [373]}]})
            def search(route):
                query = route.request.post_data_json["query"]
                queries.append(query)
                SearchRequest.model_validate(query)
                route.fulfill(json={"archives": [], "catalogue_complete": True, "metadata_valid": True})
            page.route("**/api/asf-availability", availability)
            page.route("**/api/asf-full-slcs/search", search)
            page.goto(info["bootstrap_url"])
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("Polarization regression")
            page.locator("#new-project-parent").evaluate("(e,p)=>e.value=p", str(tmp_path))
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="data"]').click()
            page.evaluate("""() => {
              const set=(id,value)=>document.getElementById(id).value=value;
              set('asf-file-type','SLC');set('asf-slc-polarization','VV+VH');
              // A legacy project could assign a dual-pol value to the single-channel select.
              set('asf-stack-polarization','VV+VH');
              set('asf-stack-direction','ASCENDING');set('asf-stack-start','2026-01-01');
              set('asf-stack-end','2026-12-18');set('asf-stack-points','');
              set('asf-stack-aoi',JSON.stringify({type:'Polygon',coordinates:[[[20,50],[21,50],[21,51],[20,51],[20,50]]]}));
              document.querySelector('#asf-file-type').dispatchEvent(new Event('change',{bubbles:true}));
              // Exercise request construction even if the hidden select becomes empty later.
              set('asf-stack-polarization','');
              document.querySelector('#asf-stack-start').dispatchEvent(new Event('change',{bubbles:true}));
            }""")
            pw.expect(page.locator("#asf-orbit-summary")).to_be_enabled(timeout=15000)
            with page.expect_response("**/api/asf-full-slcs/search"):
                page.locator("#asf-full-slc-search").click()
            assert any(q.get("slc_polarization") == "VV+VH" for q in queries)
            assert all(q["polarization"] == "VV" for q in queries if "polarization" in q)
            assert not errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=20)

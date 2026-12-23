"""Coordinate entry shares the map marker state and validates input."""
import json
import os
import subprocess
import sys
import time

import pytest


@pytest.mark.skipif(not os.getenv("SARVEX_TEST_BROWSER"), reason="Set SARVEX_TEST_BROWSER")
def test_coordinate_markers(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    launch = tmp_path / "launch.json"
    server = subprocess.Popen(
        [sys.executable, "-m", "insar_monitor.desktop", "--no-browser",
         "--data-directory", str(tmp_path / "db"), "--connection-file", str(launch)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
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
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(info["bootstrap_url"])
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("Marker coordinates")
            page.locator("#new-project-parent").evaluate("(e,p)=>e.value=p", str(tmp_path))
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="data"]').click()
            page.locator("#map-marker-panel > summary").click()
            page.locator("#map-marker-lat").fill("50,4501")
            page.locator("#map-marker-lon").fill("30.5234")
            page.locator("#map-marker-add-coordinates").click()
            assert page.evaluate("window.sarvexMapGetMarkers()") == [[30.5234, 50.4501]]
            page.locator("#map-marker-lat").fill("49.8")
            page.locator("#map-marker-lon").fill("31,2")
            page.locator("#map-marker-lon").press("Enter")
            assert page.evaluate("window.sarvexMapGetMarkerIdentity().ids") == [1, 2]
            page.locator("#map-marker-lat").fill("91")
            page.locator("#map-marker-lon").fill("30")
            page.locator("#map-marker-add-coordinates").click()
            pw.expect(page.locator("#map-markers-status")).to_contain_text("широту")
            page.locator("#map-marker-lat").fill("50")
            page.locator("#map-marker-lon").fill("181")
            page.locator("#map-marker-add-coordinates").click()
            pw.expect(page.locator("#map-markers-status")).to_contain_text("довготу")
            assert len(page.evaluate("window.sarvexMapGetMarkers()")) == 2
            page.locator('[data-remove-marker="0"]').click()
            assert page.evaluate("window.sarvexMapGetMarkerIdentity().ids") == [2]
            def add_marker():
                page.locator("#map-marker-lat").fill("50")
                page.locator("#map-marker-lon").fill("30")
                page.locator("#map-marker-add-coordinates").click()

            page.locator("#map-markers-clear").click()
            assert page.evaluate("window.sarvexMapGetMarkerIdentity()") == {"ids": [], "next_id": 1}
            for _ in range(4):
                add_marker()
            assert page.evaluate("window.sarvexMapGetMarkerIdentity().ids") == [1, 2, 3, 4]
            page.locator('[data-remove-marker="0"]').click()
            page.locator('[data-remove-marker="0"]').click()
            for _ in range(3):
                add_marker()
            assert page.evaluate("window.sarvexMapGetMarkerIdentity()") == {
                "ids": [3, 4, 1, 2, 5], "next_id": 6}
            # Existing projects may carry a high historical next_id.
            page.evaluate("window.sarvexMapSetMarkers([[30,50],[31,50]], {ids:[8,9],next_id:12})")
            add_marker()
            assert page.evaluate("window.sarvexMapGetMarkerIdentity().ids") == [8, 9, 1]
            page.evaluate("""() => {
                window.sarvexMapSetMarkers([[29.8,50],[30.2,50],[31,50]], {ids:[1,2,3],next_id:4});
                window.sarvexMapCenterOn(30,50,8);
            }""")
            page.locator("#map-tool-remove-marker").click()
            def marker_center(index):
                box = page.locator(f'[data-map-marker="{index}"] circle').bounding_box()
                return box["x"] + box["width"]/2, box["y"] + box["height"]/2

            x1, y1 = marker_center(0)
            x2, y2 = marker_center(1)
            page.mouse.move(x2 + 12, y2 + 12)
            page.mouse.down()
            page.mouse.move(x1 - 12, y1 - 12, steps=8)
            assert page.locator("[data-marker-erase-box]").count() == 1
            page.mouse.up()
            assert page.evaluate("window.sarvexMapGetMarkerIdentity().ids") == [3]
            x3, y3 = marker_center(0)
            page.mouse.click(x3, y3)
            assert page.evaluate("window.sarvexMapGetMarkerIdentity().ids") == []
            page.evaluate("window.sarvexMapSetMarkers([[30,50]], {ids:[7],next_id:8})")
            x3, y3 = marker_center(0)
            page.mouse.move(x3 - 15, y3 - 15)
            page.mouse.down()
            page.mouse.move(x3 + 15, y3 + 15, steps=5)
            page.keyboard.press("Escape")
            page.mouse.up()
            assert page.evaluate("window.sarvexMapGetMarkerIdentity().ids") == [7]
            assert not errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=20)

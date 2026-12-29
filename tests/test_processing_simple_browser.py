"""Browser checks for the guided project-data workflow. No network downloads."""
import json
import os
import subprocess
import sys
import time

import pytest


@pytest.mark.skipif(not os.getenv("SARVEX_TEST_BROWSER"), reason="Set SARVEX_TEST_BROWSER")
def test_method_project_data_and_technical_toggle(tmp_path):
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
            browser = runtime.chromium.launch(
                executable_path=os.environ["SARVEX_TEST_BROWSER"], headless=True)
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            page.set_default_timeout(10000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            groups = []
            for identity in ("BURST", "SAFE"):
                items = [{"date": f"202401{day:02}", "kind": identity,
                          "job_id": f"{identity}-{day}", "name": f"{identity}-{day}",
                          "path": str(tmp_path / f"{identity}-{day}.SAFE")}
                         for day in (1, 13, 25, 31)]
                groups.append({"key": identity, "identity": identity, "territory_id": identity+"-area", "orbit": 29,
                               "direction": "ASCENDING", "platform": "S1C", "swath": "IW2",
                               "polarization": "VV", "date_count": 4, "items": items})
            groups.append({"key": "DESC", "identity": "BURST", "territory_id": "BURST-area", "orbit": 153, "platform": "S1C",
                           "direction": "DESCENDING", "swath": "IW2", "polarization": "VV",
                           "burst_id": "153_327235_IW2", "date_count": 1,
                           "items": [{"date": "20240116", "kind": "BURST", "job_id": "desc",
                                      "name": "descending-burst", "path": str(tmp_path / "desc.SAFE")}]})
            groups.append({"key": "OTHER", "identity": "BURST", "territory_id": "other-area", "orbit": 29,
                           "direction": "ASCENDING", "platform": "S1C", "swath": "IW2", "polarization": "VV",
                           "date_count": 1, "items": [{"date": "20240201", "kind": "BURST",
                           "job_id": "other", "name": "other-burst", "path": str(tmp_path / "other.SAFE")}]})
            page.route("**/sar-inputs", lambda route: route.fulfill(
                json={"groups": groups, "archives": [], "issues": [], "unpacking": []}))
            page.goto(info["bootstrap_url"])
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("Simple workflow")
            page.locator("#new-project-parent").evaluate("(e,p)=>e.value=p", str(tmp_path))
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="processing"]').click()
            method = page.locator("[data-method-stage]")
            method.hover()
            pw.expect(page.get_by_role("tooltip")).to_contain_text("PS-InSAR")
            page.keyboard.press("Escape")
            pw.expect(page.get_by_role("tooltip")).to_be_hidden()
            method.focus()
            pw.expect(page.get_by_role("tooltip")).to_contain_text("SBAS")
            page.locator("[data-method-stage]").click()
            dialog = page.locator(".processing-stage-dialog")
            pw.expect(dialog).to_be_visible()
            before = dialog.bounding_box()
            header = dialog.locator("header").bounding_box()
            page.mouse.move(header["x"] + 25, header["y"] + 12)
            page.mouse.down()
            page.mouse.move(header["x"] + 85, header["y"] + 42, steps=8)
            page.mouse.up()
            moved = dialog.bounding_box()
            assert moved["x"] > before["x"] + 40
            assert moved["y"] > before["y"] + 15
            page.mouse.move(moved["x"] + moved["width"] - 3, moved["y"] + moved["height"] - 3)
            page.mouse.down()
            page.mouse.move(moved["x"] + moved["width"] + 65, moved["y"] + moved["height"] + 45, steps=8)
            page.mouse.up()
            resized = dialog.bounding_box()
            assert resized["width"] > moved["width"] + 30
            assert resized["height"] > moved["height"] + 20
            page.mouse.move(resized["x"] + 3, resized["y"] + resized["height"] / 2)
            page.mouse.down()
            page.mouse.move(resized["x"] + 35, resized["y"] + resized["height"] / 2, steps=6)
            page.mouse.up()
            narrower = dialog.bounding_box()
            assert narrower["x"] > resized["x"] + 20
            assert narrower["width"] < resized["width"] - 20
            page.mouse.move(narrower["x"] + narrower["width"] / 2, narrower["y"] + 3)
            page.mouse.down()
            page.mouse.move(narrower["x"] + narrower["width"] / 2, narrower["y"] + 23, steps=6)
            page.mouse.up()
            assert dialog.bounding_box()["y"] > narrower["y"] + 10
            dialog.locator('[data-method-choice="ps"]').click()
            pw.expect(dialog).to_contain_text("Дані й робоча область")
            method_box = page.locator("[data-method-stage]").bounding_box()
            input_box = page.locator('[data-preparation="true"]').bounding_box()
            assert method_box and input_box
            assert abs(method_box["y"] - input_box["y"]) < 2
            assert abs(method_box["height"] - input_box["height"]) < 2
            assert method_box["width"] <= 260 and input_box["width"] <= 260
            assert method_box["height"] <= 70 and input_box["height"] <= 70
            tabs = dialog.locator(".processing-inventory-tabs")
            bursts = tabs.get_by_role("button", name="Бурсти", exact=False)
            safe = tabs.get_by_role("button", name="SAFE", exact=False)
            pw.expect(bursts).to_be_visible()
            other = dialog.locator('[data-territory-id="other-area"]')
            other.hover()
            pw.expect(dialog.locator(".processing-territory-preview")).to_contain_text("other-burst")
            pw.expect(dialog.locator(".processing-territory-preview")).to_contain_text("2024-02-01")
            other.click()
            pw.expect(other).to_have_attribute("aria-pressed", "true")
            dialog.locator('[data-territory-id="BURST-area"]').click()
            pw.expect(dialog.locator('[data-territory-id="BURST-area"]')).to_have_attribute("aria-pressed", "true")
            direction = dialog.get_by_label("Напрямок і орбіта")
            descending = direction.locator("option").filter(has_text="Низхідна").get_attribute("value")
            ascending = direction.locator("option").filter(has_text="Висхідна").get_attribute("value")
            direction.select_option(descending)
            dialog.locator(".processing-date-details").evaluate("el=>el.open=true")
            pw.expect(dialog.locator(".processing-input-name").filter(has_text="descending-burst")).to_be_visible()
            direction.select_option(ascending)
            safe.click()
            pw.expect(safe).to_have_attribute("aria-pressed", "true")
            page.wait_for_function("window.sarvexGetAcquisitions().length === 4")
            assert page.locator("#kind").input_value() == "safe_ps"
            assert not page.get_by_text("Джерело даних і JSON").is_visible()
            dialog.get_by_label("Майстерзнімок", exact=True).select_option("20240125")
            dialog.locator(".processing-date-details").evaluate("el=>el.open=true")
            dialog.get_by_text("Використати вибрані дати").click()
            page.wait_for_function("window.sarvexGetAcquisitions()[0].safe.includes('SAFE-')")
            assert page.locator("#reference-date").input_value() == "20240125"
            page.keyboard.press("F5")
            pw.expect(page.get_by_text("Джерело даних і JSON")).to_be_visible()
            page.keyboard.press("F5")
            assert not page.get_by_text("Джерело даних і JSON").is_visible()
            dialog.evaluate("el=>window.testStageDialog=el")
            dialog.get_by_text("Уточнити область на карті").click()
            prep = page.locator(".prep-dialog")
            pw.expect(prep).to_be_visible()
            assert prep.evaluate("el=>el===window.testStageDialog")
            before = prep.bounding_box()
            header = prep.locator("header").first.bounding_box()
            page.mouse.move(header["x"] + 25, header["y"] + 12)
            page.mouse.down()
            page.mouse.move(header["x"] + 25, header["y"] + 42, steps=6)
            page.mouse.up()
            assert prep.bounding_box()["y"] >= before["y"]
            assert page.locator(".processing-module").filter(has_text="Інтерферограми й когерентність").count() == 0
            assert not prep.locator(".prep-technical").is_visible()
            page.keyboard.press("F5")
            pw.expect(prep.locator(".prep-technical")).to_be_visible()
            page.keyboard.press("F5")
            assert not prep.locator(".prep-technical").is_visible()
            assert not errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=20)

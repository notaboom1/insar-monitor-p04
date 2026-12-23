"""Local browser integration. Synthetic SAFE files only. No network or product mocks."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
import tifffile
from test_native_desktop import use_source_tree_for_worker
from test_native_pipeline import _safe_input


@pytest.mark.skipif(
    not os.getenv("SARVEX_TEST_BROWSER"),
    reason="Set SARVEX_TEST_BROWSER to a Chromium executable",
)
def test_workbench_rectangle_and_coregistered_pixels(tmp_path, monkeypatch):
    pw = pytest.importorskip("playwright.sync_api")
    use_source_tree_for_worker(monkeypatch)
    spec = _safe_input(tmp_path, 3, 1)
    # A nonuniform test target makes comparison of the two real worker buffers
    # meaningful. Only the amplitude of our synthetic fixture is changed.
    for epoch, acquisition in enumerate(spec["acquisitions"]):
        path = next(Path(acquisition["safe"]).glob("measurement/*.tiff"))
        data = tifffile.imread(path)
        row, col = np.indices(data.shape)
        gain = 1.0 + 0.15 * np.sin((row + col) / 3) + 0.21 * np.cos(col / 2)
        gain += 0.65 * ((row - 24) ** 2 + (col - 30) ** 2 < 80)
        gain[12:19, 16:21] += 0.3 * epoch
        tifffile.imwrite(
            path,
            (data * gain).astype(np.complex64),
            rowsperstrip=13,
            photometric="minisblack",
            metadata=None,
        )
    launch = tmp_path / "launch.json"
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "insar_monitor.desktop",
            "--no-browser",
            "--data-directory",
            str(tmp_path / "db"),
            "--connection-file",
            str(launch),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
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
                executable_path=os.environ["SARVEX_TEST_BROWSER"], headless=True
            )
            page = browser.new_page(viewport={"width": 1366, "height": 768})
            page.set_default_timeout(12000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("https://**", lambda route: route.abort())
            page.goto(info["bootstrap_url"])
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("Synthetic SAFE QA")
            page.locator("#new-project-parent").evaluate(
                "(e,path)=>{e.value=path}", str(tmp_path)
            )
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="processing"]').click()
            page.locator("#processing-workbench").wait_for()
            # Choose the native stack path and use the same AOI field as the map.
            page.evaluate("""()=>{const kind=document.querySelector('#kind');kind.value='safe_sbas';
              document.querySelector('#guided-method-choice').value='sbas';
              kind.dispatchEvent(new Event('change',{bubbles:true}));}""")
            page.keyboard.press("F5")
            page.locator(".processing-module").filter(
                has_text="Суміщення знімків"
            ).click()
            edit = page.locator(".coreg-editor")
            box = [4.076, 0.577, 4.087, 0.582]
            page.locator("#asf-stack-aoi").evaluate(
                "(e,s)=>{e.value=JSON.stringify(s)}",
                {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [4.076, 0.577],
                            [4.087, 0.577],
                            [4.087, 0.582],
                            [4.076, 0.582],
                            [4.076, 0.577],
                        ]
                    ],
                },
            )
            edit.get_by_text("Взяти прямокутник з карти").click()
            roi = page.locator("#pixel-roi")
            assert json.loads(roi.input_value()) == {"space": "wgs84", "bbox": box}
            page.locator("#asf-stack-aoi").evaluate("(e)=>{e.value='{}'}")
            edit.get_by_text("Взяти прямокутник з карти").click()
            assert json.loads(roi.input_value())["bbox"] == box
            edit.get_by_text("Увесь burst", exact=True).last.click()
            assert roi.input_value() == ""
            edit.locator("input").fill("9,40,11,52")
            edit.get_by_text("Застосувати межі").click()
            spec["pixel_roi"] = page.evaluate("""()=>{
                document.getElementById('swath').value='IW2';
                document.getElementById('safe-polarization').value='VV';
                document.getElementById('coregistration').value='geometry';
                return buildSpec().pixel_roi;
            }""")
            assert spec["pixel_roi"] == {"space": "radar", "window": [9, 40, 11, 52]}
            page.locator(".processing-stage-dialog").get_by_role("button", name="Закрити", exact=True).first.click()
            project = page.evaluate("window.sarvexActiveProjectId")
            job = page.evaluate(
                "body=>api('/api/jobs',body)",
                {
                    "label": "Synthetic ROI",
                    "specification": spec,
                    "project_id": project,
                },
            )
            page.evaluate("window.sarvexProcessing.refresh()")
            page.locator(".processing-queue-toggle").click()
            page.locator(".processing-queue-item").filter(
                has_text="Synthetic ROI"
            ).click()
            page.wait_for_function(
                "async id=>(await api('/api/jobs/'+id+'/coreg')).state==='COMPLETED'",
                arg=job["id"],
                timeout=60000,
            )
            page.evaluate("window.sarvexProcessing.refresh()")
            card = page.locator(".processing-step").filter(
                has=page.locator(".coreg-open")
            )
            if not card.evaluate("(node)=>node.open"):
                card.locator("summary").first.click()
            card.locator(".coreg-open").click()
            dlg = page.locator(".coreg-dialog")
            canvas = dlg.locator("canvas")
            canvas.wait_for(state="visible")
            assert canvas.evaluate("c=>[c.height,c.width]") == [31, 41]
            assert canvas.evaluate("""c=>{const b=c.getContext("2d").getImageData(0,0,c.width,c.height).data;
                return new Set(b.filter((_,i)=>i%4===0)).size>32}""")
            canvas.click()
            pw.expect(dlg.locator("output")).to_contain_text("r 24 · c 31")
            pw.expect(dlg.locator("output")).to_contain_text("A₂")
            dlg.locator("select").nth(2).select_option("split")
            dlg.locator("input[type=range]").fill("35")
            dlg.get_by_role("button", name="+", exact=True).click()
            pw.expect(canvas).not_to_have_attribute("width", "41")
            viewport = canvas.bounding_box()
            before = dlg.locator(".coreg-info b").first.inner_text()
            page.mouse.move(viewport["x"] + 60, viewport["y"] + 30)
            page.mouse.down()
            page.mouse.move(viewport["x"] + viewport["width"] / 2, viewport["y"] + 30)
            page.mouse.up()
            pw.expect(dlg.locator(".coreg-info b").first).not_to_have_text(before)
            dlg.locator("select").first.select_option("20240125")
            pw.expect(dlg.locator(".coreg-legend")).to_contain_text("20240125")
            assert canvas.evaluate("c=>c.width") == 41
            pw.expect(dlg.locator("header small")).to_contain_text(
                "COMPLETED", timeout=30000
            )
            dlg.get_by_text("Виділити вікно", exact=True).click()
            viewport = canvas.bounding_box()
            # Draw in reverse order. The two end pixels are included, the stored
            # right and bottom limits are exclusive and retain the full-grid origin.
            for i, t in enumerate((0.75, 0.25)):
                page.mouse.move(
                    viewport["x"] + viewport["width"] * t,
                    viewport["y"] + viewport["height"] * t,
                )
                if i == 0:
                    page.mouse.down()
            page.mouse.up()
            assert dlg.locator("input[readonly]").input_value() == "16, 33, 21, 42"
            if os.environ.get("SARVEX_TEST_IMAGE"):
                page.screenshot(path=str(Path(os.environ["SARVEX_TEST_IMAGE"])))
            page.keyboard.press("Escape")
            dlg.wait_for(state="detached")
            assert not errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=15)

"""Browser integration with synthetic SAFE, offline and local test tiles. No SAR jobs mocked."""

import json
import os
import subprocess
import sys
import time

import pytest
from test_native_desktop import use_source_tree_for_worker
from test_native_pipeline import _safe_input


@pytest.mark.skipif(
    not os.getenv("SARVEX_TEST_BROWSER"),
    reason="Set SARVEX_TEST_BROWSER to a Chromium executable",
)
@pytest.mark.parametrize("method", ["sbas", "ps"])
def test_choose_map_master_and_confirm(tmp_path, monkeypatch, method):
    pw = pytest.importorskip("playwright.sync_api")
    use_source_tree_for_worker(monkeypatch)
    spec = _safe_input(tmp_path, 5 if method == "ps" else 3, 1, method=method)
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
            if method == "ps":
                tile_svg = '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"><rect width="256" height="256" fill="#34ba67"/></svg>'
                page.route(
                    "**/api/basemap/tile/**",
                    lambda route: route.fulfill(
                        content_type="image/svg+xml", body=tile_svg
                    ),
                )
            else:
                page.route("**/api/basemap/tile/**", lambda route: route.abort())
            page.goto(info["bootstrap_url"])
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("Synthetic SAFE QA")
            page.locator("#new-project-parent").evaluate(
                "(e,path)=>{e.value=path}", str(tmp_path)
            )
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="processing"]').click()
            page.locator("#processing-workbench").wait_for()
            page.evaluate(
                """spec=>{
              window.sarvexSetAcquisitions(spec.acquisitions);
              const set=(k,v)=>document.getElementById(k).value=v;
              set('kind',spec.kind);set('guided-method-choice',spec.kind.slice(5));set('ps-mode','standard');
              set('dem',spec.dem);set('bursts', JSON.stringify(spec.bursts));
              set('swath','IW2');set('safe-polarization','VV');
              set('coregistration','geometry');set('reference-date',spec.reference_date);
              set('guided-pair-parameters',JSON.stringify({looks:[2,2],tile_rows:16}));
              document.getElementById('auto-precise-orbits').checked=false;
              document.getElementById('kind').dispatchEvent(new Event('change',{bubbles:true}));
            }""",
                spec,
            )
            tile = page.locator(".processing-module").filter(has_text="Дані й робоча область")
            tile.click()
            page.get_by_text("Уточнити область на карті").click()
            dlg = page.locator(".prep-dialog")
            master = dlg.locator("#prep-master")
            pw.expect(master).to_have_value("20240101")
            pw.expect(master.locator("option")).to_have_count(5 if method == "ps" else 3)
            master.select_option("20240113")
            pw.expect(master).to_have_value("20240113")
            pw.expect(master).to_be_enabled()
            dlg.get_by_text("Амплітуда master", exact=True).click()
            pw.expect(dlg.locator(".prep-image")).to_contain_text("20240113")
            assert dlg.locator("img").evaluate(
                "el=>[el.naturalWidth,el.naturalHeight]"
            ) == [60, 48]
            dlg.get_by_text("До карти", exact=True).click()
            canvas = dlg.locator("canvas")
            if method == "ps":
                dlg.locator(".prep-credit").wait_for()
            else:
                dlg.locator(".prep-offline").wait_for()
            run = dlg.get_by_text("Запустити кореєстрацію", exact=True)
            dlg.locator(".prep-picks input").first.uncheck()
            pw.expect(run).to_be_disabled()
            dlg.locator(".prep-picks input").first.check()
            coords = dlg.locator(".prep-coords input")
            for i, value in enumerate(("15", "45", "16", "46")):
                coords.nth(i).fill(value)
            pw.expect(run).to_be_disabled()
            dlg.get_by_text("Задати", exact=True).click()
            pw.expect(run).to_be_disabled()
            dlg.get_by_text("Весь вибір", exact=True).click()
            pw.expect(run).to_be_enabled()
            loc = canvas.bounding_box()
            for i, t in enumerate([0.72, 0.28]):
                page.mouse.move(
                    loc["x"] + loc["width"] * t, loc["y"] + loc["height"] * t
                )
                if not i:
                    page.mouse.down()
            page.mouse.up()
            coords = dlg.locator(".prep-coords input")
            bbox = [float(coords.nth(i).input_value()) for i in range(4)]
            assert bbox[0] < bbox[2] and bbox[1] < bbox[3]
            assert canvas.evaluate("""c=>{
                const ctx=c.getContext('2d'),p=ctx.getImageData(c.width/2,c.height/2,1,1).data,q=ctx.getImageData(5,5,1,1).data;
                return p[1]>p[0] && Math.abs(q[1]-q[0])<3 && q[1]<p[1];
            }""")
            if os.environ.get("SARVEX_TEST_IMAGE"):
                page.screenshot(path=os.environ["SARVEX_TEST_IMAGE"])
            dlg.get_by_text("Запустити кореєстрацію", exact=True).click()
            approve = dlg.get_by_text("Підтвердити й далі", exact=True)
            try:
                approve.wait_for(timeout=18000)
            except Exception:
                print(dlg.locator("footer").inner_text(), errors)
                raise
            pw.expect(approve).to_be_disabled()
            with pytest.raises(pw.Error, match="підтвердьте"):
                page.evaluate("()=>buildSpec()")
            page.keyboard.press("Escape")
            dlg.wait_for(state="detached")
            page.evaluate("window.sarvexProcessing.refresh()")
            page.locator(".processing-queue-toggle").click()
            page.locator(".processing-queue-item").filter(
                has_text="Кореєстрація"
            ).first.click()
            page.get_by_text("До карти й підтвердження", exact=True).click()
            pw.expect(approve).to_be_visible()
            dlg.get_by_text("Переглянути результат", exact=True).click()
            page.locator(".coreg-dialog canvas").wait_for()
            page.keyboard.press("Escape")
            page.locator(".coreg-dialog").wait_for(state="detached")
            pw.expect(approve).to_be_enabled()
            approve.click()
            dlg.wait_for(state="detached")
            pw.expect(page.locator(".processing-module").filter(
                has_text="Опорні точки")).to_be_visible()
            pw.expect(page.locator(".processing-module").filter(
                has_text="Інтерферограми й когерентність")).to_be_visible()
            expected = "Відбір і фільтр точок PS" if method == "ps" else "Інверсія мережі SBAS"
            pw.expect(page.locator(".processing-module").filter(has_text=expected)).to_be_visible()
            prepared = page.evaluate("()=>buildSpec()")
            assert prepared["pixel_roi"]["bbox"] == bbox
            assert prepared["reference_date"] == "20240113"
            assert prepared["coreg_source"]["job_id"]
            assert page.evaluate("""()=>{
                const d=document.getElementById("reference-date");
                const orig=d.value;d.value="20240101";
                const blocked=!window.sarvexPreparation.approved();
                d.value=orig;
                return blocked&&window.sarvexPreparation.approved();
            }""")
            for _ in range(12):
                step = page.locator(".setup-step.active").get_by_text(
                    "Підтвердити й далі", exact=True
                )
                if not step.count():
                    break
                step.click()
            submit = page.get_by_text("Запустити обробку", exact=True)
            pw.expect(submit).to_be_enabled()
            with page.expect_response(
                lambda r: r.url.endswith("/api/jobs") and r.request.method == "POST"
            ) as response:
                submit.click()
            job = response.value.json()
            assert response.value.ok, job
            for _ in range(120):
                result = page.evaluate("id=>api('/api/jobs/'+id+'/coreg')", job["id"])
                if result["state"] not in ("QUEUED", "RUNNING"):
                    break
                time.sleep(0.2)
            assert result["state"] == "COMPLETED", result.get("error")
            assert not errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=15)

"""Exercise the processing workspace with explicitly synthetic job fixtures."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

from insar_monitor.desktop_progress import DesktopProgress, reconcile_workflow


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--browser", default=os.environ.get(
        "SARVEX_TEST_BROWSER", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sarvex-workbench-") as temporary:
        root = Path(temporary)
        launch = root / "launch.json"
        proc = subprocess.Popen([sys.executable, "-B", "-m", "insar_monitor.desktop", "--no-browser",
            "--data-directory", str(root / "data"), "--connection-file", str(launch)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(300):
                if launch.exists():
                    break
                if proc.poll() is not None:
                    raise RuntimeError("Desktop exited during startup")
                time.sleep(.1)
            else:
                raise TimeoutError("Desktop startup timed out")
            info = json.loads(launch.read_text(encoding="utf-8"))
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=args.browser, headless=True)
                page = browser.new_page(viewport={"width": 1366, "height": 768})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(info["bootstrap_url"])
                page.locator("#create-project-open").click()
                page.locator("#new-project-name").fill("Перевірка інтерфейсу")
                page.locator("#new-project-parent").evaluate("(el, value) => { el.value = value; }", str(root))
                page.locator("#create-project-submit").click()
                page.locator('[data-project-stage="processing"]').click()
                page.locator("#processing-workbench").wait_for()
                project = page.evaluate("window.sarvexActiveProjectId")
                tracker = DesktopProgress({"kind": "sbas"})
                tracker.update({"stage": "WORKFLOW_STEP", "workflow_step": "input"})
                running = tracker.update({"stage": "INVERTING", "completed_pixels": 620, "total_pixels": 1000})
                failed = reconcile_workflow(running, "FAILED", {"code": "INPUT_CHECK_FAILED",
                    "message": "Контрольована помилка перевірки вхідних даних."})
                jobs = [{"id": "1"*32, "project_id": project, "label": "Тест · активний SBAS", "kind": "sbas",
                         "state": "RUNNING", "started_utc": datetime.now(timezone.utc).isoformat(),
                         "progress": {"workflow": running}},
                        {"id": "2"*32, "project_id": project, "label": "Тест · помилка SBAS", "kind": "sbas",
                         "state": "FAILED", "error": failed["error"], "progress": {"workflow": failed}}]
                jobs += [{"id": f"{i:032x}", "project_id": project, "label": f"Тест · черга {i}",
                          "kind": "ps", "state": "QUEUED",
                          "progress": {"workflow": DesktopProgress({"kind": "ps"}).pending()}}
                         for i in range(3, 103)]
                page.route("**/api/jobs", lambda route: route.fulfill(json={"jobs": jobs, "queue_status": {"state": "RUNNING"}})
                           if route.request.method == "GET" else route.abort())
                page.route("**/api/jobs/*/configuration", lambda route: route.fulfill(json={
                    "specification": {"kind": "sbas", "parameters": {"reference_pixel": [10, 20]}}, "sha256": "fixture"}))
                page.evaluate("window.sarvexProcessing.refresh()")
                page.get_by_role("button", name="Тест · активний SBAS").click()
                page.locator(".processing-step.active").wait_for()
                assert page.locator(".processing-step.active progress").get_attribute("value") == "0.62"
                for width, height in [(1366, 768), (1920, 1080)]:
                    page.set_viewport_size({"width": width, "height": height})
                    assert page.evaluate("document.documentElement.scrollHeight <= window.innerHeight")
                    page.screenshot(path=str(args.output / f"active-{width}x{height}.png"))
                    page.get_by_role("button", name="Тест · помилка SBAS").click()
                    page.locator(".processing-step.failed").wait_for()
                    assert page.locator(".processing-step.blocked").count() > 0
                    page.screenshot(path=str(args.output / f"failed-{width}x{height}.png"))
                    page.get_by_role("button", name="Тест · активний SBAS").click()
                page.get_by_role("button", name="Нова чернетка").click()
                page.locator("#processing-workbench").get_by_role("button", name="Розширений").click()
                page.locator('[data-setup="method"]').select_option("ps")
                page.locator('[data-setup="source"]').select_option("safe")
                assert page.locator("#kind").input_value() == "safe_ps"
                page.get_by_role("button", name="Підтвердити й далі").click()
                page.locator(".setup-warning").wait_for()
                page.evaluate("""() => {
                  window.sarvexSetAcquisitions([{safe:'fixture-a.SAFE'},{safe:'fixture-b.SAFE'}]);
                  for (const [id,v] of Object.entries({'reference-date':'20250101',swath:'IW1','safe-polarization':'VV'})) {
                    const x=document.getElementById(id); x.value=v; x.dispatchEvent(new Event('change',{bubbles:true}));
                  }
                }""")
                page.locator('[data-field="reference-date"]').wait_for()
                page.get_by_role("button", name="Підтвердити й далі").click()
                page.locator('[data-field="dem"]').wait_for()
                page.set_viewport_size({"width": 1366, "height": 768})
                page.screenshot(path=str(args.output / "guided-safe-1366x768.png"))
                page.set_viewport_size({"width": 1920, "height": 1080})
                page.locator('[data-field="dem"]').fill("fixture-dem.tif")
                page.get_by_role("button", name="Підтвердити й далі").click()
                page.locator('[data-field="coregistration"]').select_option("geometry")
                page.get_by_role("button", name="Підтвердити й далі").click()
                page.get_by_placeholder("Індекс burst").fill("0")
                page.get_by_role("button", name="Додати burst").click()
                page.locator('[data-field="burst:0:ID опорної точки"]').fill("42")
                page.locator('[data-field="burst:0:ID опорної точки"]').press("Tab")
                page.get_by_role("button", name="Підтвердити й далі").click()
                page.locator('[data-field="ps-mode"]').wait_for()
                page.locator('.setup-step summary').filter(has_text="Знімки й опорний знімок").click()
                page.locator('[data-field="reference-date"]').fill("20250113")
                page.locator('[data-field="reference-date"]').press("Tab")
                page.locator(".setup-step.locked").first.wait_for()
                assert page.get_by_role("button", name="Попередня перевірка").is_disabled()
                page.evaluate("""() => {
                  document.getElementById('specification').value = JSON.stringify({kind:'sbas',parameters:{max_condition:100000000}});
                  const toggle=document.getElementById('use-json'); toggle.checked=true;
                  toggle.dispatchEvent(new Event('change',{bubbles:true}));
                }""")
                page.locator('.processing-burst summary').filter(has_text="Інверсія мережі SBAS").click()
                condition = page.locator('[data-field="max_condition"]')
                condition.fill("12345")
                condition.press("Tab")
                assert json.loads(page.locator('#specification').input_value())["parameters"]["max_condition"] == 12345
                page.locator('[data-project-stage="data"]').click()
                assert json.loads(page.locator('#specification').input_value())["parameters"]["max_condition"] == 12345
                page.locator('[data-project-stage="processing"]').click()
                page.evaluate("""() => {
                  document.getElementById('ref-point').value='42';
                  const toggle=document.getElementById('use-json'); toggle.checked=false;
                  const kind=document.getElementById('kind'); kind.value='ps'; kind.dispatchEvent(new Event('change',{bubbles:true}));
                  toggle.dispatchEvent(new Event('change',{bubbles:true}));
                }""")
                page.locator('[data-field="input"]').fill("fixture.h5")
                page.get_by_role("button", name="Підтвердити й далі").click()
                page.locator('[data-field="ref-point"]').wait_for()
                page.get_by_role("button", name="Підтвердити й далі").click()
                page.locator('[data-field="ps-mode"]').wait_for()
                page.locator("#use-json").evaluate("x=>{x.checked=true;x.dispatchEvent(new Event('change',{bubbles:true}));}")
                page.locator("#specification").evaluate("""x=>{x.value=JSON.stringify({kind:'ps',parameters:{reference_point_id:42}});x.dispatchEvent(new Event('input',{bubbles:true}));}""")
                page.locator('.processing-burst summary').filter(has_text="Відбір стійких розсіювачів").click()
                dispersion = page.locator('[data-field="selection.amplitude_dispersion_max"]')
                dispersion.fill('0.35')
                dispersion.press('Tab')
                assert json.loads(page.locator('#specification').input_value())['parameters']['selection']['amplitude_dispersion_max'] == 0.35
                page.locator("#processing-workbench").get_by_role("button", name="Користувацький").click()
                assert not errors, errors
                page.request.post(info["origin"] + "/api/shutdown", headers={"X-Insar-Request": "1"}, data={})
                browser.close()
            print("Synthetic browser checks passed at 1366x768 and 1920x1080.")
        finally:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    main()

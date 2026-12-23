"""Exercise the unified workspace and rectangle tool with local fixtures."""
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
    parser.add_argument("--browser", default=os.environ.get(
        "SARVEX_TEST_BROWSER", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sarvex-unified-") as temporary:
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
                page = browser.new_page(viewport={"width": 1600, "height": 900})
                page.set_default_timeout(10000)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                tile = '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"><rect width="256" height="256" fill="#496448"/></svg>'
                page.route("**/api/basemap/tile/**", lambda route: route.fulfill(content_type="image/svg+xml", body=tile))
                page.goto(info["bootstrap_url"])
                page.locator("#create-project-open").click()
                page.locator("#new-project-name").fill("Перевірка блоків")
                page.locator("#new-project-parent").evaluate("(el, value) => { el.value = value; }", str(root))
                page.locator("#create-project-submit").click()
                page.locator("#asf-map").wait_for()
                assert page.locator("#map-tool-polygon").count() == 0
                page.evaluate("window.sarvexMapSetView({center:[30.52,50.45],zoom:10,basemap:'satellite'})")
                page.locator("#map-tool-rectangle").click()
                box = page.locator("#asf-map").bounding_box()
                def xy(x, y):
                    return box["x"] + box["width"]*x, box["y"] + box["height"]*y
                page.mouse.click(*xy(.25, .25))
                page.mouse.click(*xy(.7, .7))
                first = json.loads(page.locator("#asf-stack-aoi").input_value())
                assert page.evaluate("g => window.sarvexMapIsRectangle(g)", first)
                page.locator("#map-tool-rectangle").click()
                page.mouse.move(*xy(.4, .4))
                page.mouse.down()
                page.mouse.move(*xy(.85, .85), steps=8)
                page.mouse.up()
                second = json.loads(page.locator("#asf-stack-aoi").input_value())
                assert second != first and page.evaluate("g => window.sarvexMapIsRectangle(g)", second)
                assert page.locator("#asf-map [data-aoi]").count() == 1
                page.locator("#map-tool-rectangle").click()
                page.mouse.click(*xy(.2, .2))
                page.keyboard.press("Escape")
                assert json.loads(page.locator("#asf-stack-aoi").input_value()) == second
                assert not page.evaluate("window.sarvexMapIsRectangle({type:'MultiPolygon',coordinates:[]})")
                page.locator("#asf-stack-start").fill("2020-01-01")
                page.locator("#asf-stack-end").fill("2020-02-01")
                orbit_queries = []

                def orbit_fixture(route):
                    orbit_queries.append(route.request.post_data_json["query"])
                    route.fulfill(json={"catalogue_complete": True, "metadata_valid": True,
                        "orbits": [{"relative_orbit": 17, "directions": ["DESCENDING"], "acquisition_count": 4},
                                   {"relative_orbit": 64, "directions": ["DESCENDING"], "acquisition_count": 7}]})

                page.route("**/api/asf-stacks/orbits", orbit_fixture)
                assert page.locator("#asf-stack-search").is_disabled()
                page.locator("#asf-orbits-discover").click()
                try:
                    page.locator("#asf-stack-relative-orbit").select_option("64")
                except Exception as exc:
                    raise AssertionError((page.locator("#asf-orbits-status").inner_text(),
                                          orbit_queries, errors)) from exc
                assert "relative_orbit" not in orbit_queries[0]
                assert page.locator("#asf-stack-search").is_enabled()
                assert orbit_queries[0]["reference_buffer_m"] == 0
                assert page.locator("#asf-stack-buffer").count() == 0
                page.locator("#asf-stack-polarization").select_option("HH")
                assert page.locator("#asf-stack-relative-orbit").is_disabled()
                assert page.locator("#asf-stack-search").is_disabled()
                page.unroute("**/api/asf-stacks/orbits")
                page.route("**/api/asf-stacks/orbits", lambda route: route.fulfill(json={
                    "catalogue_complete": False, "metadata_valid": True, "orbits": []}))
                page.locator("#asf-orbits-discover").click()
                page.locator("#asf-orbits-status").get_by_text("Список неповний", exact=False).wait_for()
                assert page.locator("#asf-stack-relative-orbit").is_disabled()
                page.locator('[data-project-stage="processing"]').click()
                def choose_method(value):
                    panel = page.locator('.processing-method-panel')
                    if not panel.evaluate('el => el.open'):
                        panel.locator('summary').click()
                    page.locator(f'[data-method-choice="{value}"]').click()
                method = page.locator('.processing-method-panel summary')
                method.wait_for()
                assert page.locator('[data-project-stage="method"]').count() == 0
                method.focus()
                handle = method.element_handle()
                page.evaluate("window.dispatchEvent(new Event('sarvex-jobs-updated'))")
                page.wait_for_timeout(800)
                assert handle.evaluate("el => el.isConnected && document.activeElement === el")
                method.evaluate("el => el.blur()")
                page.get_by_role('button', name='Згорнути вкладку', exact=True).click()
                assert not page.locator('.processing-main').is_visible()
                page.get_by_role('button', name='Відновити вкладку').click()
                page.get_by_role('button', name='Розгорнути вкладку').click()
                assert page.locator('#processing-workbench').evaluate("el => el.classList.contains('processing-maximized')")
                page.keyboard.press('Escape')
                assert not page.locator('#processing-workbench').evaluate("el => el.classList.contains('processing-maximized')")
                first_tab = page.evaluate('window.sarvexDraftTabs.active()')
                page.get_by_role('button', name='Додати чернетку').click()
                assert page.evaluate('window.sarvexDraftTabs.active()') != first_tab
                page.locator('.processing-tab-select').filter(has_text='Чернетка 1').click()
                assert page.evaluate('window.sarvexDraftTabs.active()') == first_tab
                page.on('dialog', lambda dialog: dialog.accept())
                page.get_by_role('button', name='Закрити Чернетка 2').click()
                assert page.evaluate('window.sarvexDraftTabs.list().length') == 1
                assert page.locator('.processing-module').count() == 0
                choose_method('sbas')
                project = page.evaluate("window.sarvexActiveProjectId")
                stack_id = "a" * 32
                stack_job = {"id": stack_id, "project_id": project, "label": "Тестовий набір",
                             "kind": "asf_stack", "state": "COMPLETED"}
                epochs = [{"epoch_index": i, "acquisition_id": f"S1A-{i}",
                           "acquired_at": f"2020-01-{i+1:02d}T00:00:00Z",
                           "safe_path": f"C:/fixture/{i}.SAFE",
                           "validation": {"safe_structure": {"annotation": {"bursts": [{"index": 0}, {"index": 1}]}}}}
                          for i in range(4)]
                page.route("**/api/jobs", lambda route: route.fulfill(json={"jobs": [stack_job],
                    "queue_status": {"state": "RUNNING"}}))
                page.route(f"**/api/asf-stacks/{stack_id}/report", lambda route: route.fulfill(json={
                    "status": "MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED", "epochs": epochs,
                    "subswath": "IW2", "polarization": "VV"}))
                page.route(f"**/api/asf-stacks/{stack_id}/guidance*", lambda route: route.fulfill(json={
                    "recommendations": [{"id": "swath", "parameter": "swath", "value": "IW2", "auto_apply": True},
                                        {"id": "pol", "parameter": "polarization", "value": "VV", "auto_apply": True}]}))
                page.evaluate("window.sarvexRefresh()")
                try:
                    page.wait_for_function("id => document.getElementById('project-asf-source').value === id", arg=stack_id)
                except Exception as exc:
                    raise AssertionError((page.locator('.processing-head').inner_text(),
                        page.locator('.processing-steps').inner_text(), errors)) from exc
                assert page.evaluate("window.sarvexGetAcquisitions().length") == 4
                assert page.locator(".processing-steps [data-field='input']").count() == 0
                assert not page.locator(".processing-steps [data-field='specification']").is_visible()
                page.locator('.processing-module.next').filter(has_text='Робоча область і кореєстрація').click()
                page.locator(".prep-dialog").wait_for()
                page.keyboard.press("Escape")
                assert page.locator('[data-field="reference-date"]').evaluate("el => el.tagName") == "SELECT"
                choose_method('ps')
                page.wait_for_function("() => document.getElementById('kind').value === 'safe_ps'")
                page.locator('.processing-module').filter(has_text='Розгортання фази PS').wait_for()
                assert page.locator('.processing-method-summary').get_attribute('data-chosen') == 'true'
                assert page.locator('.processing-module.next').count() == 1
                assert page.locator('.processing-module.next').get_attribute('data-progress') is not None
                assert page.locator('.processing-module.configured').count() == 0
                assert page.locator('.processing-module-board > :first-child').evaluate("el => el.classList.contains('processing-method-panel')")
                assert page.locator('.processing-module').filter(has_text='Розгортання фази PS').count() == 1
                page.locator('.processing-module').filter(has_text='Відбір і фільтр точок PS').click()
                safe_threshold=page.locator('[data-field="parameter:selection.coherence_min"]')
                safe_threshold.fill('0.75'); safe_threshold.blur()
                assert page.evaluate("Object.values(JSON.parse(document.getElementById('bursts').value)).every(b => b.parameters.selection.coherence_min === 0.75)")
                method.evaluate("el => el.blur()")
                choose_method('sbas')
                page.wait_for_function("() => document.getElementById('kind').value === 'safe_sbas'")
                method.evaluate("el => el.blur()")
                if not page.locator('[data-field="reference-date"]').count():
                    page.locator('.processing-module.next').filter(has_text='Робоча область і кореєстрація').click()
                    page.locator(".prep-dialog").wait_for()
                    page.keyboard.press("Escape")
                page.locator('[data-field="reference-date"]').select_option("20200102")
                assert page.locator('.processing-module').filter(has_text='Інверсія мережі SBAS').count() == 1
                assert page.evaluate("JSON.parse(document.getElementById('bursts').value)['0'].parameters.reference_epoch") == 1
                page.unroute("**/api/jobs")
                assert page.get_by_role("button", name="Розширений", exact=True).count() == 0
                assert page.get_by_role("button", name="Користувацький", exact=True).count() == 0
                choose_method('ps')
                page.locator('.processing-input-options > summary').click()
                page.locator('[data-setup="source"]').select_option("safe")
                page.wait_for_function("() => document.getElementById('kind').value === 'safe_ps'")
                page.locator('[data-setup="source"]').select_option("prepared")
                page.locator('.processing-module.next').filter(has_text='Вхідний стек').click()
                page.locator('[data-field="input"]').wait_for()
                assert page.locator('.processing-module-group').count() == 3
                assert page.locator('.processing-module.waiting').count() >= 5
                assert page.locator('.processing-module.next').count() == 1
                page.get_by_role('button', name='Підтвердити й далі').click()
                page.locator('.processing-module.warning').filter(has_text='Вхідний стек').wait_for()
                page.locator('[data-field="input"]').fill('fixture.npz')
                page.locator('[data-field="input"]').blur()
                page.locator('.processing-module.next').filter(has_text='Вхідний стек').wait_for()
                # Measure one layout frame so a draft refresh cannot detach a tile mid-read.
                boxes = page.evaluate("""() => [
                    document.querySelector('.processing-method-panel'),
                    ...Array.from(document.querySelectorAll('.processing-module')).slice(0, 2)
                ].map(node=>node.getBoundingClientRect().toJSON())""")
                assert len(boxes) == 3 and all(box['height'] > 0 for box in boxes)
                assert len({round(box['y']) for box in boxes}) == 1
                page.locator('.processing-queue-toggle').click()
                page.locator('.processing-queue-popup').wait_for()
                page.locator('.processing-queue-toggle').click()
                page.locator('.processing-module').filter(has_text="Відбір і фільтр точок PS").click()
                page.get_by_role('button', name='До першого непідтвердженого блоку').wait_for()
                page.get_by_role('button', name='До першого непідтвердженого блоку').click()
                page.locator('[data-field="input"]').fill("fixture.npz")
                original = page.evaluate('window.sarvexDraftTabs.active()')
                page.get_by_role('button', name='Додати чернетку').click()
                page.locator('.processing-tab-select').filter(has_text='Чернетка 1').click()
                assert page.evaluate('window.sarvexDraftTabs.active()') == original
                assert page.locator('[data-field="input"]').input_value() == 'fixture.npz'
                page.get_by_role('button', name='Закрити Чернетка 2').click()
                page.get_by_role("button", name="Підтвердити й далі").click()
                assert page.locator('.processing-module.configured').count() == 1
                page.locator('.processing-module').filter(has_text="Вхідний стек").click()
                page.locator('[data-field="input"]').wait_for()
                page.locator('.processing-module').filter(has_text="Опорна точка").click()
                page.locator('[data-field="ref-point"]').fill("42")
                page.get_by_role("button", name="Підтвердити й далі").click()
                threshold=page.locator('[data-field="parameter:selection.coherence_min"]')
                threshold.fill('0.7')
                threshold.blur()
                assert page.evaluate('window.buildSpec().parameters.selection.coherence_min') == 0.7
                page.locator('.setup-step details').filter(has_text='Додаткові параметри').locator('summary').first.click()
                assert page.locator('[data-field="parameter:selection.spatial_sigma_m"]').is_visible()
                page.wait_for_function("""async id => {
                    const p=await (await fetch('/api/projects/'+id)).json();
                    const c=p.project.configuration;
                    return c?.draft_tabs?.items?.some(d => JSON.parse(d.configuration.values['guided-ps-parameters'] || '{}').selection?.coherence_min === 0.7);
                }""", arg=project)
                for _ in range(5):
                    page.get_by_role("button", name="Підтвердити й далі").click()
                assert page.get_by_role("button", name="Запустити обробку").is_enabled()
                page.route("**/api/preflight", lambda route: route.fulfill(json={
                    "ready": False, "blocking_issues": [{"code": "TEST_BLOCKED", "message": "Fixture"},
                        {"code": "PS_TILE_MEMORY_LIMIT", "message": "Fixture memory limit"}],
                    "warnings": []}))
                page.get_by_role("button", name="Запустити обробку").click()
                page.locator(".processing-head .processing-error").filter(has_text="TEST_BLOCKED").wait_for()
                page.locator('.processing-module.failed').filter(has_text='Ресурси й режим PS').wait_for()
                page.unroute("**/api/preflight")
                project = page.evaluate("window.sarvexActiveProjectId")
                tracker = DesktopProgress({"kind": "ps"})
                running = tracker.update({"stage": "selection_start", "fraction": .5})
                job = {"id": "1"*32, "project_id": project, "label": "Тест PS", "kind": "ps",
                       "state": "RUNNING", "started_utc": datetime.now(timezone.utc).isoformat(),
                       "progress": {"workflow": running}}
                page.route("**/api/preflight", lambda route: route.fulfill(json={
                    "ready": True, "normalized_specification": route.request.post_data_json["specification"],
                    "blocking_issues": [], "warnings": []}))
                page.route("**/api/jobs", lambda route: route.fulfill(
                    json={"jobs": [job], "queue_status": {"state": "RUNNING"}} if route.request.method == "GET" else job))
                page.get_by_role("button", name="Запустити обробку").click()
                page.locator(".processing-run-group .processing-step.active").wait_for()
                assert page.locator('.processing-run-group').count() >= 2
                assert page.get_by_role("button", name="Тест PS", exact=True).get_attribute("aria-pressed") == "true"
                assert page.locator(".processing-step.active progress").count() > 0
                assert page.locator('.processing-step.active').get_attribute('data-progress') == '50'
                assert 'linear-gradient' in page.locator('.processing-step.active').evaluate("el => getComputedStyle(el).backgroundImage")
                failed = reconcile_workflow(running, "FAILED", {"code": "TEST", "message": "Тестова помилка"})
                job.update(state="FAILED", error=failed["error"], progress={"workflow": failed})
                page.evaluate("window.sarvexRefresh()")
                page.locator(".processing-step.failed").wait_for()
                assert page.locator(".processing-step.blocked").count() > 0
                page.get_by_role('button', name='Закрити Тест PS').click()
                page.locator('.processing-queue-toggle').click()
                page.locator('.processing-queue-popup').get_by_role('button', name='Тест PS').click()
                page.locator('.processing-step.failed').wait_for()
                page.get_by_role('button', name='Додати чернетку').click()
                page.get_by_role('button', name='Закрити Чернетка 1').click()
                page.get_by_role('button', name='Додати чернетку').click()
                assert [d['name'] for d in page.evaluate('window.sarvexDraftTabs.list()')] == ['Чернетка 2', 'Чернетка 1']
                assert not errors, errors
                page.request.post(info["origin"] + "/api/shutdown", headers={"X-Insar-Request": "1"}, data={})
                browser.close()
            print("Unified workspace: rectangle replacement, focus, guided setup and job states passed")
        finally:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    main()

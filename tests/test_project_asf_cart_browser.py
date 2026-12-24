"""Exercise the cart through the desktop UI without contacting ASF."""
import json
import os
import subprocess
import sys
import time

import pytest


@pytest.mark.skipif(not os.getenv("SARVEX_TEST_BROWSER"), reason="Set SARVEX_TEST_BROWSER")
def test_project_carts_reopen_without_session_storage(tmp_path):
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
            page = browser.new_page(viewport={"width": 1366, "height": 768}, bypass_csp=True)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(info["bootstrap_url"])
            ids = []
            for n in (1, 2):
                page.locator("#create-project-open").click()
                page.locator("#new-project-name").fill(f"Cart {n}")
                page.locator("#new-project-parent").evaluate("(e,p)=>e.value=p", str(tmp_path))
                page.locator("#create-project-submit").click()
                page.wait_for_function("window.sarvexActiveProjectId != null")
                ids.append(page.evaluate("window.sarvexActiveProjectId"))
                page.evaluate("n=>window.sarvexCartAdd('SAFE',[{id:'S1_SAFE_'+n,direction:'ASCENDING',relative_orbit:102,bytes:n*2**30}])", n)
                pw.expect(page.locator("#asf-cart-size")).to_contain_text(f"{n} GiB")
                page.wait_for_function("""async () => {
                    const r=await fetch('/api/projects/'+window.sarvexActiveProjectId);
                    return (await r.json()).project.asf_cart?.entries.length===1;
                }""")
                if n == 1:
                    page.evaluate("window.sarvexCartAdd('SAFE',[{id:'S1_EXTRA',bytes:2**31}])")
                    page.evaluate("window.sarvexCartAdd('PARENT_SAFE',[{id:'S1_BURST',bytes:100}])")
                    pw.expect(page.locator("#asf-cart-size")).to_contain_text("3 GiB")
                    pw.expect(page.locator("#asf-cart-size")).to_contain_text("невідомий розмір: 1")
                    for key in ("SAFE:S1_EXTRA", "PARENT_SAFE:S1_BURST"):
                        page.locator(f'[data-key="{key}"] button[aria-label="Прибрати"]').click()
                    page.locator("#asf-cart-list input[type=checkbox]").uncheck()
                    page.wait_for_function("""async () => {
                        const r=await fetch('/api/projects/'+window.sarvexActiveProjectId);
                        return (await r.json()).project.asf_cart?.selected.length===0;
                    }""")
                page.locator("#asf-cart-close").click()
                page.locator("#project-list-nav").click()
                page.locator("#project-home").wait_for(state="visible")
            page.evaluate("sessionStorage.clear()")
            page.reload()
            for n in (1, 2):
                card = page.locator(".project-card").filter(has_text=f"Cart {n}")
                card.locator(".project-card-open").click()
                page.wait_for_function("id=>window.sarvexActiveProjectId===id", arg=ids[n-1])
                page.locator("#asf-cart-open").click()
                pw.expect(page.locator("#asf-cart-list")).to_contain_text(f"S1_SAFE_{n}")
                pw.expect(page.locator("#asf-cart-list")).not_to_contain_text(f"S1_SAFE_{3-n}")
                if n == 1:
                    pw.expect(page.locator("#asf-cart-list input[type=checkbox]")).not_to_be_checked()
                    pw.expect(page.locator("#asf-cart-size")).to_contain_text("1 GiB")
                    page.locator('#asf-cart-list button[aria-label="Прибрати"]').click()
                    page.wait_for_function("""async () => {
                        const r=await fetch('/api/projects/'+window.sarvexActiveProjectId);
                        return (await r.json()).project.asf_cart?.entries.length===0;
                    }""")
                page.locator("#asf-cart-close").click()
                page.locator("#project-list-nav").click()
                page.locator("#project-home").wait_for(state="visible")
            # Exercise the pending-to-done cart transition without downloading data.
            job_id = "f" * 32
            page.evaluate("""async ({project,job}) => {
                const path='/api/projects/'+project;
                const p=(await (await fetch(path)).json()).project;
                const cart={entries:[{kind:'SAFE',id:'S1_PENDING',job_id:job,job_state:'RUNNING'}],selected:[]};
                const r=await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json','X-Insar-Request':'1'},
                    body:JSON.stringify({revision:p.revision,updates:{asf_cart:cart}})});
                if(!r.ok)throw Error('Project update failed');
            }""", {"project": ids[1], "job": job_id})
            page.reload()
            page.locator(".project-card").filter(has_text="Cart 2").locator(".project-card-open").click()
            page.wait_for_function("id=>window.sarvexActiveProjectId===id", arg=ids[1])
            page.locator("#asf-cart-open").click()
            page.route(f"**/api/jobs/{job_id}/discard-asf", lambda route: route.fulfill(
                json={"id": job_id, "state": "CANCELLING", "discard_state": "PENDING"}))
            page.locator('#asf-cart-list button[aria-label="Видалити незавершене або прибрати готове"]').click()
            pw.expect(page.locator("#asf-cart-list")).to_contain_text("Видаляємо незавершені файли")
            page.evaluate("job=>window.sarvexCartJobsUpdated([{id:job,state:'CANCELLED',discard_state:'DONE'}])", job_id)
            pw.expect(page.locator("#asf-cart-list")).to_contain_text("Кошик порожній")
            # Completed files can be selected and requeued, including missing payloads.
            page.wait_for_function("""async () => {
                const r=await fetch('/api/projects/'+window.sarvexActiveProjectId);
                return (await r.json()).project.asf_cart?.entries.length===0;
            }""")
            page.locator('#asf-cart-close').click()
            page.evaluate('window.sarvexFlushProjectSave?.()')
            page.locator('#project-list-nav').click()
            page.locator('#project-home').wait_for(state='visible')
            completed = 'c' * 32
            missing = 'd' * 32
            page.evaluate("""async ({project,done,missing}) => {
                const path='/api/projects/'+project;
                const p=(await (await fetch(path)).json()).project;
                const cart={entries:[
                    {kind:'SAFE',id:'S1_DONE',job_id:done,job_state:'COMPLETED'},
                    {kind:'SAFE',id:'S1_MISSING',job_id:missing,job_state:'COMPLETED'}],selected:[]};
                const r=await fetch(path,{method:'PUT',headers:{'Content-Type':'application/json','X-Insar-Request':'1'},
                    body:JSON.stringify({revision:p.revision,updates:{asf_cart:cart}})});
                if(!r.ok)throw Error('Project update failed: '+await r.text());
            }""", {"project": ids[1], "done": completed, "missing": missing})
            def jobs_with_completed(route):
                response = route.fetch()
                data = response.json()
                data['jobs'] += [{'id': completed, 'kind': 'asf_safe', 'state': 'COMPLETED', 'download_present': True},
                                 {'id': missing, 'kind': 'asf_safe', 'state': 'COMPLETED', 'download_present': False}]
                route.fulfill(response=response, json=data)
            page.route('**/api/jobs', jobs_with_completed)
            page.reload()
            page.locator('.project-card').filter(has_text='Cart 2').locator('.project-card-open').click()
            page.wait_for_function('id=>window.sarvexActiveProjectId===id', arg=ids[1])
            page.locator('#asf-cart-open').click()
            done_row = page.locator('[data-key="SAFE:S1_DONE"]')
            missing_row = page.locator('[data-key="SAFE:S1_MISSING"]')
            pw.expect(done_row).to_contain_text('✓  Завантажено')
            pw.expect(missing_row).to_contain_text('Файл відсутній')
            page.route('**/api/asf-cart/prepare', lambda route: route.fulfill(json={
                'token': 'test-token', 'items': [{'kind': 'SAFE', 'id': 'S1_DONE',
                    'sources': [{'kind': 'SAFE', 'id': 'S1_DONE'}]}],
                'estimated_archive_bytes': 1024, 'disk': {}}))
            page.route('**/api/asf-cart/submit', lambda route: route.fulfill(json={
                'queued': [{'kind': 'SAFE', 'id': 'S1_DONE', 'job_id': 'e' * 32}],
                'failed': [], 'project_warnings': []}))
            done_row.locator('button[aria-label="Завантажити повторно"]').click()
            pw.expect(page.locator('#asf-cart-submit')).to_be_enabled()
            page.locator('#asf-cart-submit').click()
            pw.expect(done_row).to_contain_text('У черзі')
            missing_row.locator('input[type=checkbox]').check()
            pw.expect(page.locator('#asf-cart-download')).to_be_enabled()
            assert not errors
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=15)

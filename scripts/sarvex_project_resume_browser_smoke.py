import os
import socket
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright
from insar_monitor.desktop import create_desktop_app

with tempfile.TemporaryDirectory(prefix="sarvex-resume-browser-") as temporary:
    root = Path(temporary)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(128)
    origin = "http://127.0.0.1:" + str(sock.getsockname()[1])
    token = "browser-test-bootstrap-123456789"
    app = create_desktop_app(root / "app", bootstrap_token=token, origin=origin)
    server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=os.environ.get("SARVEX_TEST_BROWSER"), headless=True)
            page = browser.new_page(viewport={"width": 1500, "height": 950})
            errors = []
            page.on("pageerror", lambda error: errors.append(error.stack or str(error)))
            page.route("https://**/*", lambda route: route.abort())
            page.goto(origin + "/bootstrap?token=" + token)
            project_id = page.evaluate("""async parent => {
              const headers={'Content-Type':'application/json','X-Insar-Request':'1'};
              const created=await fetch('/api/projects',{method:'POST',headers,
                body:JSON.stringify({name:'Resume test',parent_directory:parent})});
              const p=(await created.json()).project;
              const updated=await fetch('/api/projects/'+p.id,{method:'PUT',headers,
                body:JSON.stringify({revision:p.revision,updates:{method:'ps',active_stage:'data'}})});
              if(!updated.ok)throw Error(await updated.text());
              return p.id;
            }""", str(root))
            page.reload()
            page.locator(".project-card-open").first.click()
            expect(page.locator('[data-project-stage="data"]')).to_have_attribute("aria-current", "step")
            expect(page.locator("#project-list-nav .nav-icon")).to_be_visible()

            def wait_stage(stage):
                for _ in range(100):
                    response = page.request.get(origin + "/api/projects/" + project_id)
                    if response.json()["project"]["active_stage"] == stage:
                        return
                    page.wait_for_timeout(100)
                raise AssertionError("Stage was not saved: " + stage)

            for stage in ("processing", "data", "results", "processing"):
                page.locator(f'[data-project-stage="{stage}"]').click()
                wait_stage(stage)
                page.locator("#project-list-nav").click()
                expect(page.locator(".project-card-open").first).to_be_visible()
                page.locator(".project-card-open").first.click()
                expect(page.locator(f'[data-project-stage="{stage}"]')).to_have_attribute("aria-current", "step")
            page.reload()
            page.locator(".project-card-open").first.click()
            expect(page.locator('[data-project-stage="processing"]')).to_have_attribute("aria-current", "step")
            assert not errors, errors
            browser.close()
            print("Project resume and icon checks passed", flush=True)
    finally:
        server.should_exit = True
        thread.join(timeout=10)

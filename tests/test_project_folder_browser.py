"""Open a local project by its typed path or its folder in the picker."""
import json
import os
import subprocess
import sys
import time

import pytest

from insar_monitor.local_projects import LocalProjectStore


@pytest.mark.skipif(not os.getenv("SARVEX_TEST_BROWSER"), reason="Set SARVEX_TEST_BROWSER")
def test_project_folder_picker(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    store = LocalProjectStore(tmp_path / "other-index")
    project = store.create("Folder picker", tmp_path)
    _, folder = store.get(project["id"])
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
        with pw.sync_playwright() as runtime:
            browser = runtime.chromium.launch(executable_path=os.environ["SARVEX_TEST_BROWSER"], headless=True)
            page = browser.new_page()
            page.goto(info["bootstrap_url"])
            page.locator("#open-project-browse").click()
            page.locator("#directory").fill(str(tmp_path))
            page.locator("#select-directory").click()
            pw.expect(page.locator("#file-browser-status")).to_contain_text("немає sarvex-project.json")
            page.locator("#directory").fill(str(folder))
            page.locator("#select-directory").click()
            page.wait_for_function("id => window.sarvexActiveProjectId === id", arg=project["id"])
            pw.expect(page.locator("#file-dialog")).not_to_be_visible()
            page.locator("#project-list-nav").click()
            page.locator("#open-project-browse").click()
            page.locator("#directory").fill(str(tmp_path))
            page.locator("#open-directory").click()
            row = page.locator("#file-list .file").filter(has_text=folder.name)
            row.get_by_role("button", name="Відкрити проєкт").click()
            page.wait_for_function("id => window.sarvexActiveProjectId === id", arg=project["id"])
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=30)

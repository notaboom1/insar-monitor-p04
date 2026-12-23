from pathlib import Path
import json
import os
import socket
import tempfile
import threading
import time

import numpy as np
import rasterio
from rasterio.transform import from_origin
import uvicorn
from playwright.sync_api import sync_playwright
from insar_monitor.desktop import create_desktop_app

with tempfile.TemporaryDirectory(prefix="sv-browser-") as tmp:
    root = Path(tmp)
    source = root / "source"
    source.mkdir()
    with rasterio.open(source / "layer.tif", "w", driver="GTiff", width=20, height=20,
            count=1, dtype="float32", crs="EPSG:32635",
            transform=from_origin(500000, 5400000, 10, 10)) as ds:
        ds.write(np.ones((20, 20), dtype="float32"), 1)
    manifest = {"stages": [{"job_id": "test", "stage_id": "stage", "title": "Test layer"}],
        "products": [{"job_id": "test", "stage_id": "stage", "product_id": "layer",
            "product_type": "height", "units": "m", "file_path": "layer.tif", "availability": "available",
            "metadata": {"provenance": "test", "parameters": {}, "grid_id": "test"}}]}
    manifest_path = source / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    token = "browser-smoke-bootstrap-token-123456"
    server = uvicorn.Server(uvicorn.Config(create_desktop_app(root / "data", bootstrap_token=token,
        origin=origin), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.1)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ.get("SARVEX_TEST_BROWSER",
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                headless=True)
            context = browser.new_context()
            context.route("https://**/*", lambda route: route.abort())
            context.route("**/api/basemap/tile/**", lambda route: route.abort())
            context.on("page", lambda p: p.on("pageerror", lambda e: print("PAGE ERROR", e, flush=True)))
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin + "/bootstrap?token=" + token)
            page.locator("#create-project-open").click()
            page.locator("#new-project-name").fill("Browser test")
            page.locator("#new-project-parent").evaluate("(el, value) => el.value = value", str(root))
            page.locator("#create-project-submit").click()
            page.locator('[data-project-stage="results"]').click()
            page.locator("#ps-dem-open").click()
            assert page.locator("#ps-dem-dialog").is_visible()
            page.locator("#ps-dem-close").click()
            page.locator("#viewer-import-open").click()
            page.locator("#viewer-import-path").fill(str(manifest_path))
            page.locator("#viewer-import-submit").click()
            page.locator("#viewer-import-link").wait_for(state="visible")
            with context.expect_page() as popup:
                page.locator("#viewer-import-link").click()
            view = popup.value
            view.on("pageerror", lambda error: errors.append(str(error)))
            view.locator("#tiles button").first.click()
            try:
                view.locator("#results").wait_for(state="visible", timeout=10000)
            except Exception:
                print("VIEW URL", view.url, "BODY", view.locator("body").inner_text()[:3000], flush=True)
                raise
            assert view.locator("html").get_attribute("data-theme") == "dark"
            assert not errors, errors
            browser.close()
            print("Browser smoke passed")
    finally:
        server.should_exit = True
        thread.join(timeout=15)

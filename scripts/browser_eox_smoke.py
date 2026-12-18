"""Opt-in live EOX browser smoke test on a temporary desktop session."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True, help="Allow requests to EOX")
    parser.add_argument("--browser", default=os.environ.get("SARVEX_TEST_BROWSER", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sarvex-eox-smoke-") as tmp:
        root = Path(tmp).resolve()
        launch = root / "launch.json"
        proc = subprocess.Popen([sys.executable, "-B", "-m", "insar_monitor.desktop", "--no-browser",
            "--data-directory", str(root / "data"), "--connection-file", str(launch)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(200):
                if launch.exists():
                    break
                if proc.poll() is not None:
                    raise RuntimeError("Desktop server exited before startup")
                time.sleep(0.1)
            else:
                raise TimeoutError("Desktop startup timed out")
            info = json.loads(launch.read_text(encoding="utf-8"))
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=args.browser, headless=True)
                page = browser.new_page(viewport={"width": 1400, "height": 900})
                page.goto(info["bootstrap_url"])
                page.locator("#create-project-open").click()
                page.locator("#new-project-name").fill("EOX smoke")
                page.locator("#new-project-parent").evaluate("(el, value) => { el.value = value; }", str(root))
                page.locator("#create-project-submit").click()
                page.locator("#asf-map").wait_for(state="visible", timeout=30000)
                page.evaluate("window.sarvexMapSetView({center:[30.5234,50.4501],zoom:10,basemap:'satellite'})")
                for _ in range(300):
                    counts = page.locator("#asf-map-tiles img").evaluate_all("imgs => ({loaded:imgs.filter(i=>i.complete&&i.naturalWidth>0).length, total:imgs.length})")
                    if counts["total"] and counts["loaded"] == counts["total"]:
                        break
                    page.wait_for_timeout(100)
                else:
                    raise AssertionError(f"EOX tiles failed to finish: {counts}")
                assert page.evaluate("window.sarvexImagery.getSource()") == "eox-2025"
                assert page.locator("#asf-stack-polarization option").count() == 4
                assert page.locator(".asf-subswath").count() == 3
                assert page.locator(".google-map-link, .mapbox-settings, #imagery-year").count() == 0
                page.request.post(info["origin"] + "/api/shutdown", headers={"X-Insar-Request": "1"}, data={})
                browser.close()
            print(f"EOX 2025 browser tiles loaded: {counts['loaded']}/{counts['total']}")
        finally:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    main()

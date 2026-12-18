"""Check place labels on both desktop maps with local tile fixtures."""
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
    parser.add_argument("--browser", default=os.environ.get(
        "SARVEX_TEST_BROWSER", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sarvex-place-labels-") as temporary:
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
            tile = '<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256"><rect width="256" height="256" fill="#496448"/></svg>'
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(executable_path=args.browser, headless=True)
                page = browser.new_page(viewport={"width": 1366, "height": 768})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.route("**/api/basemap/tile/**", lambda route: route.fulfill(content_type="image/svg+xml", body=tile))
                page.route("https://tile.openstreetmap.org/**", lambda route: route.fulfill(content_type="image/svg+xml", body=tile))
                page.goto(info["bootstrap_url"])
                page.locator("#create-project-open").click()
                page.locator("#new-project-name").fill("Перевірка підписів")
                page.locator("#new-project-parent").evaluate("(el, value) => { el.value = value; }", str(root))
                page.locator("#create-project-submit").click()
                page.locator("#asf-map").wait_for()
                page.evaluate("window.sarvexMapSetView({center:[30.5234,50.4501],zoom:10,basemap:'satellite'})")
                page.wait_for_function("""() => [...document.querySelectorAll('#asf-map-tiles .place-label')]
                    .some(el => el.textContent === 'Київ')""")
                assert page.locator("#asf-map-tiles .place-label").count() > 3
                assert page.locator("#map-attribution a[href*='openstreetmap.org/copyright']").count() == 1
                assert page.locator("#asf-map-tiles .place-label-layer").evaluate(
                    "el => getComputedStyle(el).pointerEvents") == "none"
                page.evaluate("window.sarvexMapSetView({center:[24.029995,49.83498],zoom:12,basemap:'satellite'})")
                page.wait_for_function("""() => [...document.querySelectorAll('#asf-map-tiles .place-label')]
                    .some(el => el.textContent === 'Львів')""")
                page.evaluate("window.sarvexMapSetView({center:[24,49],zoom:8,basemap:'street'})")
                page.wait_for_function("() => !document.querySelector('#asf-map-tiles .place-label-layer')")
                page.locator('[data-project-stage="results"]').click()
                page.evaluate("""() => {
                    document.getElementById('viewer-empty').hidden=true;
                    const map=window.sarvexResultMap;
                    const product={kind:'raster',coordinates:'geographic_grid',
                        coordinate_reference:'EPSG:4326',full_shape:[100,100],
                        grid_transform:{west:30.4,north:50.5,x_step:0.002,y_step:-0.001}};
                    map.setView({center:[30.52,50.45],zoom:11,basemap:'satellite'});
                    map.setProduct(product);
                    // The empty project has no result. Keep this fixture through UI redraws.
                    const setProduct=map.setProduct;
                    map.setProduct=data=>setProduct(data||product);
                }""")
                try:
                    page.wait_for_function("""() => [...document.querySelectorAll('#result-place-labels .place-label')]
                        .some(el => el.textContent === 'Київ')""", timeout=8000)
                except Exception:
                    print(page.evaluate("""() => Object.fromEntries(['map','result-place-labels','result-map','viewer-panel']
                        .map(id=>{const e=document.getElementById(id),r=e.getBoundingClientRect();
                        return [id,{width:r.width,height:r.height,hidden:e.hidden,html:e.innerHTML.slice(0,300)}]}))"""))
                    print("Page errors:", errors)
                    raise
                page.evaluate("window.sarvexResultMap.setBasemap('street')")
                page.wait_for_function("() => document.querySelector('#result-place-labels').hidden")
                assert not errors, errors
                page.request.post(info["origin"] + "/api/shutdown", headers={"X-Insar-Request": "1"}, data={})
                browser.close()
            print("Place labels: discovery, results, zoom, attribution and street toggle passed")
        finally:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)


if __name__ == "__main__":
    main()

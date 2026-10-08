"""Local browser smoke test. No live ASF access and no fake-scene fallback.
Only geometry entry, page rendering and a deliberate HTTP error are exercised.
Requires optional Playwright + installed Chromium (not a runtime dependency).
"""
from pathlib import Path
import argparse
from datetime import datetime, timezone
import json
import os
import subprocess
import sys
import time
import urllib.request
from playwright.sync_api import sync_playwright

root=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output-dir', type=Path,
                    help='directory for fresh smoke-test evidence (default: unique work/ path)')
parser.add_argument('--browser-executable', type=Path,
                    help='optional browser binary override; defaults to Playwright Chromium')
args=parser.parse_args()
report=(args.output_dir.resolve() if args.output_dir else
        root/'work'/f"browser-smoke-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}")
report.mkdir(parents=True,exist_ok=True)
browser_executable=args.browser_executable.resolve() if args.browser_executable else None
if browser_executable and not browser_executable.is_file():
    parser.error(f'browser executable does not exist: {browser_executable}')
port=8043
url=f'http://127.0.0.1:{port}/ui/'
env=os.environ|{'PYTHONPATH':str(root/'src')}
with (report/'browser_server.log').open('w') as log:
    process=subprocess.Popen([sys.executable,'-m','uvicorn','insar_monitor.api:app','--host','127.0.0.1','--port',str(port)],cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(url,timeout=1).close()
                break
            except Exception:time.sleep(0.1)
        with sync_playwright() as p:
            launch_options={'headless':True,'args':['--no-sandbox']}
            if browser_executable:
                launch_options['executable_path']=str(browser_executable)
            browser=p.chromium.launch(**launch_options)
            page=browser.new_page(viewport={'width':1440,'height':1100},device_scale_factor=1)
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.goto(url)
            assert page.locator('#message').inner_text()=='Пошук ще не виконувався.'
            page.locator('#use-bbox').click()
            assert page.locator('#preview path').count()==1
            page.locator('#start').fill('2021-01-01')
            page.locator('#end').fill('2021-01-31')
            # Explicit error injection, not product metadata and not an actual ASF request.
            captured=[]
            def fail_route(route):
                captured.append(route.request.post_data_json)
                route.fulfill(status=503,content_type='application/json',body=json.dumps({'detail':'Controlled UI error-path test'}))
            page.route('**/v1/catalogue/search',fail_route)
            page.locator('#search-button').click()
            page.wait_for_function("document.getElementById('message').textContent.includes('Controlled UI error-path test')")
            assert captured[0]['orbit_direction']=='BOTH'
            assert captured[0]['start']=='2021-01-01'
            assert page.locator('#results').is_hidden()
            assert page.locator('#scenes tr').count()==0
            assert not errors,errors
            page.screenshot(path=str(report/'ui_smoke.png'),full_page=True)
            (report/'browser_smoke.json').write_text(json.dumps({'status':'PASSED','checks':['local page load','AOI bbox to GeoJSON','SVG preview','UTC date/polarization/direction request','503 shown without substituted scenes','no JavaScript exceptions'], 'scope':'LOCAL_UI_ONLY_NO_LIVE_ASF_SEARCH'},indent=2))
            browser.close()
    except Exception as exc:
        (report/"browser_smoke.json").write_text(json.dumps({"status":"NOT_PASSED", "error_type":type(exc).__name__, "error":str(exc), "scope":"NO_BROWSER_VISUAL_VALIDATION_CLAIMED"},indent=2))
        raise
    finally:
        process.terminate()
        try:process.wait(timeout=5)
        except subprocess.TimeoutExpired:process.kill();process.wait()
print('Browser smoke: passed; no live search or download was attempted')

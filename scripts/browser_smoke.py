"""Local browser smoke test for the project-first SARVEX UI.
No ASF access, filesystem selection, credential entry, or project creation occurs.
Requires optional Playwright + installed Chromium (not a runtime dependency).
"""
from pathlib import Path
import argparse
from datetime import datetime, timezone
import json
import os
import subprocess
import sys
import tempfile
import time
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
env=os.environ|{'PYTHONPATH':str(root/'src')}
process=None
try:
    with tempfile.TemporaryDirectory(prefix='sarvex-browser-smoke-') as temporary:
        temporary=Path(temporary)
        try:
            connection_file=temporary/'connection.json'
            command=[sys.executable,'-m','insar_monitor.desktop',
                     '--data-directory',str(temporary/'data'),'--port','0','--no-browser',
                     '--connection-file',str(connection_file)]
            with (report/'browser_server.log').open('w') as log:
                process=subprocess.Popen(command,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT)
                for _ in range(100):
                    if connection_file.is_file():break
                    if process.poll() is not None:raise RuntimeError('SARVEX desktop server exited before bootstrap')
                    time.sleep(0.1)
                if not connection_file.is_file():raise TimeoutError('SARVEX desktop server did not publish its private bootstrap file')
                launch=json.loads(connection_file.read_text(encoding='utf-8'))
                url=launch['bootstrap_url']
                with sync_playwright() as p:
                    launch_options={'headless':True,'args':['--no-sandbox']}
                    if browser_executable:
                        launch_options['executable_path']=str(browser_executable)
                    browser=p.chromium.launch(**launch_options)
                    page=browser.new_page(viewport={'width':1440,'height':1100},device_scale_factor=1)
                    errors=[]
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    page.add_init_script("localStorage.setItem('sarvex-language','en'); localStorage.setItem('sarvex-theme','light');")
                    page.route('**/api/projects',lambda route:route.fulfill(
                        status=200,content_type='application/json',body=json.dumps({'projects':[]})))
                    page.goto(url,wait_until='domcontentloaded')
                    page.locator('#project-home h1').wait_for(state='visible')
                    page.locator('#project-list .project-empty').wait_for(state='visible')
                    assert page.locator('html').get_attribute('lang')=='en'
                    assert page.locator('#project-home h1').inner_text()=='Projects'
                    page.locator('#create-project-open').click()
                    dialog=page.locator('#create-project-dialog')
                    dialog.wait_for(state='visible')
                    assert page.locator('#new-project-name').get_attribute('placeholder')=='e.g., Kyiv · Sentinel-1'
                    assert page.locator('#new-project-parent').get_attribute('placeholder')=='Choose a folder on this computer'
                    page.locator('#create-project-close').click()
                    assert dialog.is_hidden()
                    assert not errors,errors
                    page.screenshot(path=str(report/'ui_smoke.png'),full_page=True)
                    (report/'browser_smoke.json').write_text(json.dumps({'status':'PASSED','checks':['SARVEX desktop bootstrap','project-first home renders','empty project list renders','English preference applies','project dialog opens without filesystem writes','English project placeholders render','no JavaScript exceptions'], 'scope':'LOCAL_UI_ONLY_NO_ASF_OR_PROJECT_CREATION'},indent=2))
                    browser.close()
        finally:
            # Release the queue lock before TemporaryDirectory removes its files;
            # Windows cannot unlink queue.lock while the desktop process owns it.
            if process is not None and process.poll() is None:
                process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill();process.wait()
except Exception as exc:
    (report/"browser_smoke.json").write_text(json.dumps({"status":"NOT_PASSED", "error_type":type(exc).__name__, "error":str(exc), "scope":"NO_BROWSER_VISUAL_VALIDATION_CLAIMED"},indent=2))
    raise
print('Browser smoke: passed; no live search or download was attempted')

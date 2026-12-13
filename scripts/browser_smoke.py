"""Local browser smoke test for project creation, persistence, and safe reopening.
No ASF access, credential entry, catalogue search, or processing occurs.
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
                    requests=[]
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    page.on('request',lambda request:requests.append((request.method,request.url)))
                    page.add_init_script("localStorage.setItem('sarvex-language','en'); localStorage.setItem('sarvex-theme','light');")
                    page.route('**/api/basemap/metadata',lambda route:route.fulfill(
                        status=503,content_type='application/json',body='{}'))
                    page.route('https://tile.openstreetmap.org/**',lambda route:route.abort())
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
                    project_parent=temporary/'user-projects'
                    project_parent.mkdir()
                    page.locator('#new-project-name').fill('Browser smoke project')
                    page.locator('#new-project-parent').evaluate('(el, value) => { el.value = value; }',str(project_parent))
                    page.locator('#create-project-submit').click()
                    page.locator('#asf-stack-panel').wait_for(state='visible')
                    assert dialog.is_hidden()
                    page.locator('#asf-stack-start').fill('2020-01-01')
                    page.locator('#asf-stack-end').fill('2020-01-13')
                    page.locator('#project-list-nav').click()
                    card=page.locator('.project-card').filter(has_text='Browser smoke project')
                    card.wait_for(state='visible')
                    assert card.locator('.project-card-cell').count()>=4
                    before_open=len(requests)
                    card.locator('.project-card-open').click()
                    page.locator('#asf-stack-panel').wait_for(state='visible')
                    assert page.locator('#asf-stack-start').input_value()=='2020-01-01'
                    assert page.locator('#asf-stack-end').input_value()=='2020-01-13'
                    reopened=requests[before_open:]
                    assert not any(method=='POST' and any(path in request for path in (
                        '/api/jobs','/api/asf-stacks','/api/asf-bursts')) for method,request in reopened),reopened
                    assert not errors,errors
                    page.screenshot(path=str(report/'ui_smoke.png'),full_page=True)
                    (report/'browser_smoke.json').write_text(json.dumps({'status':'PASSED','checks':['SARVEX desktop bootstrap','project-first home renders','empty project list renders','English preference applies','project dialog renders English placeholders','project created in temporary folder','project dates persist across home/reopen','reopening submits no search/download/processing jobs','no JavaScript exceptions'], 'scope':'LOCAL_PROJECT_INTEGRATION_NO_ASF_OR_PROCESSING'},indent=2))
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

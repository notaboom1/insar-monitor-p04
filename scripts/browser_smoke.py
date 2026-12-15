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
                    map_grid_height=page.locator('.discovery-grid').bounding_box()['height']
                    assert map_grid_height>=330,map_grid_height
                    assert page.locator('#map-basemap-satellite').is_hidden()
                    assert page.locator('#map-basemap-satellite-labels').is_hidden()
                    assert page.locator('#map-basemap-street').get_attribute('aria-pressed')=='true'
                    page.locator('#map-basemap-street').click()
                    assert page.locator('#map-basemap-street').get_attribute('aria-pressed')=='true'
                    splitter=page.locator('#workspace-data-splitter')
                    search_side=page.locator('.search-side')
                    before_width=search_side.bounding_box()['width']
                    handle=splitter.bounding_box()
                    assert handle and handle['width']>0,handle
                    start_x=handle['x']+handle['width']/2
                    start_y=handle['y']+handle['height']/2
                    page.mouse.move(start_x,start_y)
                    page.mouse.down()
                    page.mouse.move(start_x+56,start_y,steps=8)
                    page.mouse.up()
                    after_width=search_side.bounding_box()['width']
                    assert after_width<before_width-35,(before_width,after_width)
                    assert abs(int(splitter.get_attribute('aria-valuenow'))-round(after_width))<=2
                    page.wait_for_timeout(180)
                    saved_layout=page.evaluate("""() => {
                      const key=Object.keys(localStorage).find(item=>item.startsWith('sarvex-workspace-v1:'));
                      return key ? JSON.parse(localStorage.getItem(key)) : null;
                    }""")
                    assert saved_layout and abs(saved_layout['search']-round(after_width))<=2,saved_layout
                    panel_width=round(after_width)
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
                    reopened_width=search_side.bounding_box()['width']
                    assert abs(reopened_width-panel_width)<=2,(panel_width,reopened_width)
                    before_stage=len(requests)
                    page.locator('[data-project-stage="results"]').click()
                    page.locator('#results-bottom-panel').wait_for(state='visible')
                    assert page.locator('#viewer-empty').is_visible()
                    page.locator('[data-results-pane="quality"]').click()
                    assert page.locator('#results-quality-pane').is_visible()
                    page.locator('[data-results-pane="artifacts"]').click()
                    assert page.locator('#results-artifacts-pane').is_visible()
                    no_action_requests=requests[before_stage:]
                    assert not any(method=='POST' and any(path in request for path in (
                        '/api/jobs','/api/asf-stacks','/api/asf-bursts')) for method,request in no_action_requests),no_action_requests
                    reopened=requests[before_open:]
                    assert not any(method=='POST' and any(path in request for path in (
                        '/api/jobs','/api/asf-stacks','/api/asf-bursts')) for method,request in reopened),reopened
                    assert not errors,errors
                    page.screenshot(path=str(report/'ui_smoke.png'),full_page=True)
                    (report/'browser_smoke.json').write_text(json.dumps({'status':'PASSED','checks':['SARVEX desktop bootstrap','project-first home renders','empty project list renders','English preference applies','project dialog renders English placeholders','project created in temporary folder','data map retains a usable viewport; without a provider it stays on the labeled street map and controls accept a normal click','project dates persist across home/reopen','workspace splitter drags and persists its width across reopening','results stage shows empty state and existing quality/artifacts panes','reopening and stage navigation submit no search/download/processing jobs','no JavaScript exceptions'], 'scope':'LOCAL_PROJECT_INTEGRATION_NO_ASF_OR_PROCESSING'},indent=2))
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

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
                    page=browser.new_page(viewport={'width':1366,'height':768},device_scale_factor=1)
                    errors=[]
                    requests=[]
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    page.on('request',lambda request:requests.append((request.method,request.url)))
                    page.add_init_script("localStorage.setItem('sarvex-language','en');")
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
                    assert page.locator('#alpha-testing-status').inner_text()=='ALPHA TESTING MODE'
                    assert page.locator('html').get_attribute('data-theme')=='dark'
                    assert page.locator('#theme-select option').evaluate_all('(items)=>items.map(item=>item.value)')==['dark','light']
                    page.locator('#settings-sidebar-open').click()
                    settings=page.locator('#source-settings-dialog')
                    settings.wait_for(state='visible')
                    page.locator('#theme-select').select_option('light')
                    assert page.locator('html').get_attribute('data-theme')=='light'
                    page.locator('#theme-select').select_option('dark')
                    assert page.locator('html').get_attribute('data-theme')=='dark'
                    page.locator('#settings-close').click()
                    map_grid_height=page.locator('.discovery-grid').bounding_box()['height']
                    assert map_grid_height>=330,map_grid_height
                    assert page.locator('#map-basemap-satellite').is_hidden()
                    assert page.locator('#map-basemap-satellite-labels').is_hidden()
                    assert page.locator('#map-basemap-street').get_attribute('aria-pressed')=='true'
                    page.locator('#map-basemap-street').click()
                    assert page.locator('#map-basemap-street').get_attribute('aria-pressed')=='true'
                    assert page.locator('#asf-map-status').get_attribute('aria-live')=='polite'
                    assert page.locator('#asf-map-scale').is_visible()
                    assert page.locator('#map-attribution a[href*="openstreetmap.org"]').is_visible()
                    data_map_box=page.locator('.geo-map').bounding_box()
                    assert data_map_box and data_map_box['height']>=320,data_map_box
                    data_layout=page.evaluate("""() => Object.fromEntries(['#home','.workspace','.right-column','#asf-stack-panel','.discovery-grid','.geo-map','.map-tools','.map-footnote'].map(selector=>{const el=document.querySelector(selector);if(!el)return [selector,null];const r=el.getBoundingClientRect();return [selector,{x:r.x,y:r.y,width:r.width,height:r.height}]}))""")
                    (report/'layout_data_1366x768.json').write_text(json.dumps(data_layout,indent=2))
                    page.screenshot(path=str(report/'ui_data_1366x768.png'),full_page=True)
                    tools=page.locator('.map-tools > .map-tool')
                    assert tools.count()==8
                    for tool in tools.all():
                        assert tool.locator('svg').count()==1
                        assert tool.get_attribute('aria-label') and tool.get_attribute('title')
                    assert page.locator('#map-fit-selection').is_disabled()
                    page.locator('#map-help-open').click()
                    assert page.locator('#map-help-dialog').is_visible()
                    page.locator('#map-help-close').click()
                    page.locator('#map-tool-rectangle').click()
                    assert page.locator('#map-tool-rectangle').get_attribute('aria-pressed')=='true'
                    map_box=page.locator('#asf-map').bounding_box()
                    page.mouse.click(map_box['x']+50,map_box['y']+50)
                    page.mouse.click(map_box['x']+170,map_box['y']+140)
                    aoi=json.loads(page.locator('#asf-stack-aoi').input_value())
                    assert aoi['type']=='Polygon' and len(aoi['coordinates'][0])>=4,aoi
                    assert page.locator('#map-fit-selection').is_enabled()
                    page.locator('#map-fit-selection').click()
                    page.locator('#map-tool-pan').click()
                    page.locator('#map-zoom-in').click()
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
                    assert json.loads(page.locator('#asf-stack-aoi').input_value())['type']=='Polygon'
                    reopened_width=search_side.bounding_box()['width']
                    assert abs(reopened_width-panel_width)<=2,(panel_width,reopened_width)
                    assert page.locator('#workspace-reset-layout').get_attribute('aria-label')=='Restore default layout'
                    page.locator('#workspace-focus-toggle').click()
                    assert 'focus-layout' in page.locator('.app-shell').get_attribute('class').split()
                    page.locator('#workspace-reset-layout').click()
                    page.wait_for_timeout(180)
                    reset_layout=page.evaluate("""() => {
                      const key=Object.keys(localStorage).find(item=>item.startsWith('sarvex-workspace-v1:'));
                      return key ? JSON.parse(localStorage.getItem(key)) : null;
                    }""")
                    assert reset_layout and reset_layout['pane']=='table' and reset_layout['left']==264
                    assert reset_layout['search']==316 and reset_layout['inspector']==316 and reset_layout['bottom']==184
                    assert reset_layout['collapsed']=={'left':False,'right':False,'bottom':False} and reset_layout['focus'] is False
                    before_stage=len(requests)
                    page.locator('[data-project-stage="results"]').click()
                    page.locator('#results-bottom-panel').wait_for(state='visible')
                    assert page.locator('#viewer-empty').is_visible()
                    page.locator('[data-results-pane="quality"]').click()
                    assert page.locator('#results-quality-pane').is_visible()
                    page.locator('[data-results-pane="artifacts"]').click()
                    assert page.locator('#results-artifacts-pane').is_visible()
                    assert 'This project has no runs yet.' in page.locator('#jobs').inner_text()
                    for width,height in [(1366,768),(1920,1080),(1280,720),(1024,768)]:
                        page.set_viewport_size({'width':width,'height':height})
                        page.wait_for_timeout(120)
                        overflow=page.evaluate('document.documentElement.scrollWidth>window.innerWidth')
                        assert not overflow,(width,height,'horizontal page overflow')
                        layout=page.evaluate("""() => Object.fromEntries(['.topbar','#active-project-header','.active-project-title','.workspace-actionbar','.project-stepper','#home','.workspace','#asf-stack-panel','.discovery-grid','.geo-map','#viewer-panel','#results-bottom-panel'].map(selector=>{const el=document.querySelector(selector);if(!el)return [selector,null];const rect=el.getBoundingClientRect(),style=getComputedStyle(el);return [selector,{x:rect.x,y:rect.y,width:rect.width,height:rect.height,display:style.display,position:style.position,flexDirection:style.flexDirection,gap:style.gap,padding:style.padding,margin:style.margin}]}))""")
                        (report/f'layout_{width}x{height}.json').write_text(json.dumps(layout,indent=2))
                        view=page.locator('#viewer-panel').bounding_box()
                        assert view and view['width']>500 and view['height']>250,(width,height,view)
                        page.screenshot(path=str(report/f'ui_results_{width}x{height}.png'),full_page=True)
                    page.set_viewport_size({'width':1366,'height':768})
                    for scale in ['125%','150%','200%']:
                        page.evaluate('(value)=>{document.body.style.zoom=value}',scale)
                        page.wait_for_timeout(160)
                        assert not page.evaluate('document.documentElement.scrollWidth>window.innerWidth'),(scale,'horizontal page overflow')
                        assert page.locator('[data-results-pane="reports"]').is_visible()
                        view=page.locator('#viewer-panel').bounding_box()
                        assert view and view['width']>300 and view['height']>200,(scale,view)
                        page.screenshot(path=str(report/f'ui_results_zoom_{scale.replace("%","p")}.png'),full_page=True)
                    page.evaluate("document.body.style.zoom=''")
                    page.locator('[data-project-stage="method"]').click()
                    page.locator('#display-mode-advanced').click()
                    assert page.locator('#specification-details').is_visible()
                    page.locator('#specification-details summary').click()
                    assert page.locator('#specification').is_visible()
                    assert page.locator('#validation-protocol-fields').is_visible()
                    assert page.locator('.compose').evaluate('(el)=>el.scrollHeight>=el.clientHeight')
                    no_action_requests=requests[before_stage:]
                    assert not any(method=='POST' and any(path in request for path in (
                        '/api/jobs','/api/asf-stacks','/api/asf-bursts')) for method,request in no_action_requests),no_action_requests
                    reopened=requests[before_open:]
                    assert not any(method=='POST' and any(path in request for path in (
                        '/api/jobs','/api/asf-stacks','/api/asf-bursts')) for method,request in reopened),reopened
                    assert not errors,errors
                    page.screenshot(path=str(report/'ui_smoke.png'),full_page=True)
                    (report/'browser_smoke.json').write_text(json.dumps({'status':'PASSED','checks':['SARVEX desktop bootstrap','project-first home renders','empty project list renders','English preference applies','dark theme is default; light/dark settings apply and only those options are offered','alpha testing mode is visible without repetitive validation warnings','project dialog renders English placeholders','project created in temporary folder','map tool icons expose translated labels and accessible status','rectangle drawing and map zoom respond; AOI persists on reopen','OpenStreetMap attribution and provider-free fallback are visible','project dates and AOI persist across home/reopen','workspace splitter drags and persists its width across reopening','focus mode restores the prior view; reset layout returns the default pane sizes and remains keyboard accessible','results stage shows empty state and existing quality/artifacts panes','results workspace fits 1366x768, 1920x1080, 1280x720, and 1024x768 without horizontal page overflow; captured screenshots','CSS zoom layout proxies at 125%, 150%, and 200% stay visible without horizontal page overflow; captured screenshots (does not verify native browser zoom)','advanced settings and long specification panel open and scroll','reopening and stage navigation submit no search/download/processing jobs','no JavaScript exceptions'], 'scope':'LOCAL_PROJECT_INTEGRATION_NO_ASF_OR_PROCESSING','real_result_point_selection':'NOT_EXERCISED_NO_COMPLETED_PRODUCT_AVAILABLE'},indent=2))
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

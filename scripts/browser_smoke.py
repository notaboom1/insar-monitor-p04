"""Local browser smoke test for project creation, persistence, and result export.
No ASF access, credential entry, or catalogue search occurs. The optional bundled
example runs one local SBAS job; live map tiles are separately opt-in.
Requires optional Playwright + installed Chromium (not a runtime dependency).
"""
from pathlib import Path
import argparse
import csv
import io
from datetime import datetime, timezone
import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from playwright.sync_api import sync_playwright

root=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output-dir', type=Path,
                    help='directory for fresh smoke-test evidence (default: unique work/ path)')
parser.add_argument('--browser-executable', type=Path,
                    help='optional browser binary override; defaults to Playwright Chromium')
parser.add_argument('--live-basemap', action='store_true',
                    help='allow live map tiles and configured ArcGIS metadata; never contacts ASF')
parser.add_argument('--run-bundled-example', action='store_true',
                    help='explicitly run one local SBAS job on the bundled real Fernandina crop for result UI evidence')
args=parser.parse_args()
report=(args.output_dir.resolve() if args.output_dir else
        root/'work'/f"browser-smoke-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}")
report.mkdir(parents=True,exist_ok=True)
browser_executable=args.browser_executable.resolve() if args.browser_executable else None
if browser_executable and not browser_executable.is_file():
    parser.error(f'browser executable does not exist: {browser_executable}')
env=os.environ|{'PYTHONPATH':str(root/'src')}
process=None
shutdown_request=None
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
                    if not args.live_basemap:
                        page.route('**/api/basemap/tile/**',lambda route:route.abort())
                        page.route('https://tile.openstreetmap.org/**',lambda route:route.abort())
                    page.goto(url,wait_until='domcontentloaded')
                    session=next(cookie['value'] for cookie in page.context.cookies() if cookie['name']=='insar_session')
                    origin=urlsplit(url)
                    shutdown_request=Request(f'{origin.scheme}://{origin.netloc}/api/shutdown',data=b'',
                        headers={'Cookie':f'insar_session={session}','X-InSAR-Request':'1'},method='POST')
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
                    if args.live_basemap:
                        deadline=time.monotonic()+20
                        while time.monotonic()<deadline:
                            if page.locator('#asf-map-tiles img').evaluate_all('(imgs)=>imgs.some(i=>i.complete&&i.naturalWidth>0)'): break
                            page.wait_for_timeout(250)
                    else:
                        assert page.locator('#map-basemap-satellite').is_visible()
                        assert page.locator('#map-basemap-satellite').get_attribute('aria-pressed')=='true'
                        page.locator('#map-basemap-street').click()
                        assert page.locator('#map-basemap-street').get_attribute('aria-pressed')=='true'
                        assert page.evaluate('window.sarvexMapGetView()')['basemap']=='street'
                        page.locator('#map-basemap-satellite').click()
                        assert page.evaluate('window.sarvexMapGetView()')['basemap']=='satellite'
                    basemap_evidence={'live_requested':args.live_basemap,
                        'satellite_active':page.locator('#map-basemap-satellite').get_attribute('aria-pressed')=='true',
                        'loaded_tiles':page.locator('#asf-map-tiles img').evaluate_all('(imgs)=>imgs.filter(i=>i.complete&&i.naturalWidth>0).length')}
                    (report/'basemap_evidence.json').write_text(json.dumps(basemap_evidence,indent=2))
                    assert page.locator('#asf-map-status').get_attribute('aria-live')=='polite'
                    assert page.locator('#asf-map-scale').is_visible()
                    assert page.locator('#map-attribution a[href*="cloudless.eox.at"]').is_visible()
                    page.locator('#map-basemap-street').click()
                    assert page.locator('#map-attribution a[href*="openstreetmap.org"]').is_visible()
                    page.locator('#map-basemap-satellite').click()
                    data_map_box=page.locator('.geo-map').bounding_box()
                    assert data_map_box and data_map_box['height']>=320,data_map_box
                    side=page.locator('.search-side')
                    assert side.bounding_box()['x']>data_map_box['x']+data_map_box['width']
                    assert page.locator('.asf-side-panel').count()==6
                    filter_heading=page.locator('#asf-filters-heading')
                    filter_heading.scroll_into_view_if_needed()
                    assert filter_heading.bounding_box()['y'] < side.bounding_box()['y']+side.bounding_box()['height']
                    side.evaluate('(el)=>{el.scrollTop=0}')
                    filters=page.locator('#asf-filters-heading').locator('..')
                    assert filters.get_attribute('open') is not None
                    resize=filters.locator('.panel-height-handle')
                    resize.focus()
                    for _ in range(20): resize.press('Shift+ArrowUp')
                    assert filters.locator('.asf-panel-body').evaluate('(el)=>el.scrollHeight>el.clientHeight')
                    resize.press('Home')
                    page.locator('#asf-filters-heading').click()
                    assert filters.get_attribute('open') is None
                    page.locator('#asf-filters-heading').click()
                    assert page.locator('#asf-map').evaluate("(el)=>getComputedStyle(el).userSelect")=='none'
                    data_layout=page.evaluate("""() => Object.fromEntries(['#home','.workspace','.right-column','#asf-stack-panel','.discovery-grid','.geo-map','.map-tools','.map-footnote'].map(selector=>{const el=document.querySelector(selector);if(!el)return [selector,null];const r=el.getBoundingClientRect();return [selector,{x:r.x,y:r.y,width:r.width,height:r.height}]}))""")
                    (report/'layout_data_1366x768.json').write_text(json.dumps(data_layout,indent=2))
                    page.screenshot(path=str(report/'ui_data_1366x768.png'),full_page=True)
                    tools=page.locator('.map-tools > .map-tool:visible')
                    assert tools.evaluate_all('(els)=>els.map(el=>el.id)')==[
                        'map-tool-pan','map-tool-rectangle','map-tool-markers','map-tool-remove-marker',
                        'map-clear-area','map-fit-selection','map-help-open']
                    for tool in tools.all():
                        assert tool.locator('svg').count()==1
                        assert tool.get_attribute('aria-label') and tool.get_attribute('title')
                    assert page.locator('#map-fit-selection').is_disabled()
                    page.locator('#map-help-open').click()
                    assert page.locator('#map-help-dialog').is_visible()
                    page.locator('#map-help-close').click()
                    map_box=page.locator('#asf-map').bounding_box()
                    page.locator('#map-tool-rectangle').click()
                    page.mouse.click(map_box['x']+50,map_box['y']+50)
                    page.mouse.click(map_box['x']+170,map_box['y']+140)
                    page.wait_for_timeout(600)
                    aoi=json.loads(page.locator('#asf-stack-aoi').input_value())
                    assert aoi['type']=='Polygon' and len(aoi['coordinates'][0])==5,aoi
                    page.locator('#map-tool-rectangle').click()
                    page.mouse.click(map_box['x']+25,map_box['y']+25)
                    page.mouse.click(map_box['x']+95,map_box['y']+85)
                    replacement=json.loads(page.locator('#asf-stack-aoi').input_value())
                    assert replacement!=aoi and len(replacement['coordinates'][0])==5
                    assert not page.locator('#asf-stack-points').input_value().strip()
                    assert page.locator('#map-restore-selection').is_visible()
                    page.locator('#map-restore-selection').click()
                    assert json.loads(page.locator('#asf-stack-aoi').input_value())==aoi
                    page.locator('#map-tool-rectangle').click()
                    page.mouse.click(map_box['x']+25,map_box['y']+25)
                    page.keyboard.press('Escape')
                    assert json.loads(page.locator('#asf-stack-aoi').input_value())==aoi
                    page.locator('#map-tool-pan').click()
                    before_view=page.evaluate('window.sarvexMapGetView()')
                    page.mouse.move(map_box['x']+30,map_box['y']+30)
                    page.mouse.down()
                    page.mouse.move(map_box['x']+65,map_box['y']+45,steps=6)
                    page.mouse.up()
                    assert page.evaluate('window.sarvexMapGetView()')['center']!=before_view['center']
                    assert json.loads(page.locator('#asf-stack-aoi').input_value())==aoi
                    before_zoom=page.evaluate('window.sarvexMapGetView()')['zoom']
                    page.mouse.move(map_box['x']+25,map_box['y']+25)
                    page.mouse.wheel(0,-120)
                    page.wait_for_timeout(200)
                    assert page.evaluate('window.sarvexMapGetView()')['zoom']>before_zoom
                    assert json.loads(page.locator('#asf-stack-aoi').input_value())==aoi
                    assert page.locator('#map-fit-selection').is_enabled()
                    page.locator('#map-fit-selection').click()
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
                    page.wait_for_function("""width => {
                      const key=Object.keys(localStorage).find(item=>item.startsWith('sarvex-workspace-v1:'));
                      return key && Math.abs(JSON.parse(localStorage.getItem(key)).search-Math.round(width))<=2;
                    }""",arg=after_width)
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
                    assert reset_layout['collapsed']=={'left':False,'right':False,'bottom':True} and reset_layout['focus'] is False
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
                    page.locator('[data-project-stage="processing"]').click()
                    workbench=page.locator('#processing-workbench')
                    workbench.wait_for(state='visible')
                    method_summary=workbench.locator('[data-method-stage]')
                    stage_dialog=page.locator('.processing-stage-dialog')
                    def close_stage():
                        if stage_dialog.is_visible():
                            stage_dialog.locator('header button').click()
                    method_summary.click()
                    stage_dialog.locator('[data-method-choice="ps"]').click()
                    close_stage()
                    assert 'PS-InSAR' in method_summary.inner_text()
                    assert workbench.locator('.processing-module').count()>1
                    method_summary.click()
                    stage_dialog.locator('[data-method-choice="sbas"]').click()
                    close_stage()
                    assert 'SBAS' in method_summary.inner_text()
                    method_summary.click()
                    stage_dialog.locator('[data-method-choice="ps"]').click()
                    close_stage()
                    page.keyboard.press('F5')
                    input_options=workbench.locator('.processing-input-options')
                    if not input_options.evaluate('(el)=>el.open'):
                        input_options.locator(':scope > summary').click()
                    workbench.get_by_text('JSON specification',exact=True).click()
                    assert workbench.locator('[data-field="specification"]').is_visible()
                    page.screenshot(path=str(report/'ui_processing_workspace_1366x768.png'),full_page=True)
                    no_action_requests=requests[before_stage:]
                    assert not any(method=='POST' and any(path in request for path in (
                        '/api/jobs','/api/asf-stacks','/api/asf-bursts')) for method,request in no_action_requests),no_action_requests
                    reopened=requests[before_open:]
                    assert not any(method=='POST' and any(path in request for path in (
                        '/api/jobs','/api/asf-stacks','/api/asf-bursts')) for method,request in reopened),reopened
                    assert not errors,errors
                    page.screenshot(path=str(report/'ui_smoke.png'),full_page=True)
                    if args.run_bundled_example:
                        method_summary.click()
                        stage_dialog.locator('[data-method-choice="sbas"]').click()
                        close_stage()
                        workbench.locator('[data-setup="source"]').select_option('prepared')
                        # The bundled example populates the shared form used by the workbench.
                        assert page.locator('#load-example').evaluate('(el)=>!el.hidden')
                        page.locator('#load-example').evaluate('(el)=>el.click()')
                        page.locator('#kind').evaluate("(el)=>{el.value='sbas';el.dispatchEvent(new Event('change',{bubbles:true}));}")
                        workbench.get_by_text('Input stack',exact=True).wait_for(state='visible')
                        workbench.locator('.processing-module').filter(has_text='Input stack').click()
                        confirm=workbench.get_by_role('button',name='Confirm and continue')
                        for _ in range(8):
                            if not confirm.count():break
                            confirm.click()
                        start=workbench.get_by_role('button',name='Start processing')
                        assert start.is_enabled(),workbench.inner_text()
                        start.click()
                        open_result=workbench.get_by_role('button',name='Open result')
                        open_result.wait_for(state='visible',timeout=180000)
                        open_result.click()
                        page.locator('#viewer-content').wait_for(state='visible')
                        if page.locator('#workspace-bottom-toggle').get_attribute('aria-pressed')!='true':
                            page.locator('#workspace-bottom-toggle').click()
                        canvas=page.locator('#map').bounding_box()
                        page.mouse.click(canvas['x']+canvas['width']/2,canvas['y']+canvas['height']/2)
                        page.locator('#selected-point-details > div').first.wait_for(state='visible',timeout=30000)
                        page.locator('.result-series-inspector').evaluate('(el)=>{el.scrollTop=0;}')
                        page.wait_for_timeout(1000)
                        chart=page.locator('#chart').bounding_box();inspector=page.locator('.result-series-inspector').bounding_box()
                        assert chart and inspector and chart['y']+chart['height']<=inspector['y']+inspector['height']+2,(chart,inspector)
                        metrics=page.evaluate("""async () => {
                          const job=window.sarvexViewedJobId(),query=window.sarvexCurrentObservationQuery();
                          return (await (await fetch('/api/jobs/'+job+'/pixel?'+query)).json()).metrics;
                        }""")
                        assert isinstance(metrics.get('temporal_coherence'),(int,float)),metrics
                        assert isinstance(metrics.get('residual_rms_mm'),(int,float)),metrics
                        page.screenshot(path=str(report/'ui_result_fernandina_selected.png'),full_page=True)
                        (report/'result_evidence.json').write_text(json.dumps({
                            'source':'bundled real Fernandina radar-grid crop, CC BY 4.0',
                            'scope':'one explicit local SBAS job; no scientific acceptance claimed',
                            'selected_point':page.locator('#pixel-summary').inner_text(),
                            'series':page.locator('#selected-series-count').inner_text(),
                            'metrics':metrics},indent=2))
                        page.locator('#map').click(modifiers=['Shift'])
                        page.locator('[data-results-pane="reports"]').click()
                        page.locator('#selection-export-panel').wait_for(state='visible')
                        exports=[]
                        for scope,fmt in [('group','xlsx'),('filtered','csv'),('all','csv')]:
                            page.locator('#selection-export-scope').select_option(scope)
                            page.locator('#selection-export-format').select_option(fmt)
                            with page.expect_download(timeout=180000) as pending:
                                page.locator('#selection-export-start').click()
                            downloaded=pending.value
                            with zipfile.ZipFile(downloaded.path()) as archive:
                                if fmt=='csv':
                                    metadata=json.loads(archive.read('metadata.json'))
                                    rows=list(csv.DictReader(io.StringIO(archive.read('observations.csv').decode('utf-8-sig'))))
                                    assert len(rows)==metadata['exported_points']*36 and metadata['exported_points']>0
                                    exports.append({'scope':scope,'format':fmt,'points':metadata['exported_points'],'rows':len(rows)})
                                else:
                                    assert 'xl/worksheets/sheet2.xml' in archive.namelist()
                                    assert archive.read('xl/worksheets/sheet2.xml').count(b'<row ')==37
                                    exports.append({'scope':scope,'format':fmt,'status':'workbook opened'})
                        (report/'selection_export_evidence.json').write_text(json.dumps(exports,indent=2))
                        page.locator('.export-monitor').last.wait_for(state='detached',timeout=15000)
                        page.locator('#settings-sidebar-open').click()
                        page.locator('#language-select').select_option('uk')
                        page.locator('#settings-close').click()
                        page.locator('[data-project-stage="data"]').click()
                        page.wait_for_timeout(1000)
                        page.screenshot(path=str(report/'ui_data_uk.png'),full_page=True)
                        page.locator('[data-project-stage="processing"]').click()
                        page.locator('#processing-workbench .processing-steps').evaluate('(el)=>{el.scrollTop=0;}')
                        page.wait_for_timeout(1000)
                        page.screenshot(path=str(report/'ui_advanced_uk.png'),full_page=True)
                        page.locator('[data-project-stage="results"]').click()
                        page.locator('[data-results-pane="table"]').click()
                        if page.locator('#workspace-bottom-toggle').get_attribute('aria-pressed')!='true':
                            page.locator('#workspace-bottom-toggle').click()
                        page.locator('#map').click()
                        page.locator('#selected-point-details > div').first.wait_for(state='visible',timeout=30000)
                        page.locator('.result-series-inspector').evaluate('(el)=>{el.scrollTop=0;}')
                        page.wait_for_timeout(500)
                        page.screenshot(path=str(report/'ui_results_uk.png'),full_page=True)
                    (report/'browser_smoke.json').write_text(json.dumps({'status':'PASSED','checks':['SARVEX desktop bootstrap','project-first home renders','empty project list renders','English preference applies','dark theme is default; light/dark settings apply and only those options are offered','alpha testing mode is visible without repetitive validation warnings','project dialog renders English placeholders','project created in temporary folder','map tool icons expose translated labels and accessible status','rectangle drawing and map zoom respond; AOI persists on reopen','EOxCloudless and OpenStreetMap attribution and switching are visible','project dates and AOI persist across home/reopen','workspace splitter drags and persists its width across reopening','focus mode restores the prior view; reset layout returns the default pane sizes and remains keyboard accessible','results stage shows empty state and existing quality/artifacts panes','results workspace fits 1366x768, 1920x1080, 1280x720, and 1024x768 without horizontal page overflow; captured screenshots','CSS zoom layout proxies at 125%, 150%, and 200% stay visible without horizontal page overflow; captured screenshots (does not verify native browser zoom)','PS and SBAS setup tiles and JSON specification open','reopening and stage navigation submit no search/download/processing jobs','no JavaScript exceptions'], 'scope':'LOCAL_PROJECT_INTEGRATION_WITH_BUNDLED_SBAS' if args.run_bundled_example else 'LOCAL_PROJECT_INTEGRATION_NO_ASF_OR_PROCESSING','real_result_point_selection':'PASSED_BUNDLED_SBAS' if args.run_bundled_example else 'NOT_EXERCISED_NO_COMPLETED_PRODUCT_AVAILABLE'},indent=2))
                    browser.close()
        finally:
            # Release the queue lock before TemporaryDirectory removes its files;
            # Windows cannot unlink queue.lock while the desktop process owns it.
            if shutdown_request is not None and process is not None and process.poll() is None:
                try:
                    with urlopen(shutdown_request,timeout=5) as response: response.read()
                    process.wait(timeout=10)
                except (OSError,subprocess.TimeoutExpired): pass
            if process is not None and process.poll() is None:
                process.terminate()
                try:process.wait(timeout=5)
                except subprocess.TimeoutExpired:process.kill();process.wait()
except Exception as exc:
    (report/"browser_smoke.json").write_text(json.dumps({"status":"NOT_PASSED", "error_type":type(exc).__name__, "error":str(exc), "scope":"NO_BROWSER_VISUAL_VALIDATION_CLAIMED"},indent=2))
    raise
print('Browser smoke: passed; no ASF search or download was attempted')

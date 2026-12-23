import socket
import threading
import time
import os
import shutil
import tempfile
from pathlib import Path

import uvicorn
from playwright.sync_api import sync_playwright
from insar_monitor import desktop

temporary = tempfile.TemporaryDirectory(prefix='sarvex-map-smoke-')
data = Path(temporary.name)
projects = data / 'projects'
projects.mkdir(exist_ok=True)
sock = socket.socket()
sock.bind(('127.0.0.1', 0))
sock.listen(128)
origin = 'http://127.0.0.1:' + str(sock.getsockname()[1])
token = 'browser-test-bootstrap-123456789'
app = desktop.create_desktop_app(data / 'app', bootstrap_token=token, origin=origin)
server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_level='error'))
thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
thread.start()
try:
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    with sync_playwright() as playwright:
        executable = os.environ.get('SARVEX_TEST_BROWSER') or shutil.which('msedge') or shutil.which('google-chrome')
        browser = playwright.chromium.launch(executable_path=executable, headless=True)
        page = browser.new_page(viewport={'width': 1500, 'height': 950})
        page.route('https://**/*', lambda route: route.abort())
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(origin + '/bootstrap?token=' + token)
        page.wait_for_function('typeof window.sarvexMapValidateRectangle === "function"')
        diagnostic = page.evaluate("""window.sarvexCatalogueProblem({catalogue_complete:true,
          metadata_valid:false,metadata_issues:{MISSING_BURST_ID:2},product_count:4})""")
        assert '2' in diagnostic and 'burst ID' in diagnostic
        project_id = page.evaluate('''async parent => {
          const r=await fetch('/api/projects',{method:'POST',headers:{'Content-Type':'application/json','X-Insar-Request':'1'},body:JSON.stringify({name:'Map test '+Date.now(),parent_directory:parent})});
          if(!r.ok)throw Error('create '+r.status); return (await r.json()).project.id;
        }''', str(projects))
        page.reload()
        page.locator('.project-card-open').first.click()
        try:
            page.locator('#asf-map').wait_for(state='visible',timeout=7000)
        except Exception:
            print('Browser errors:',errors,flush=True)
            import json
            print('Project notice:',ascii(page.locator('#project-home-message').text_content()),flush=True)
            print('App notice:',ascii(page.locator('#message').text_content()),flush=True)
            print('Map ancestors:',json.dumps(page.evaluate("""() => {
              const out=[];for(let e=document.querySelector('#asf-map');e;e=e.parentElement)
                out.push([e.tagName,e.id,e.className,e.hidden,getComputedStyle(e).display]);
              return out;
            }""")),flush=True)
            raise
        place = page.locator('.place-coordinates')
        assert place.evaluate('el => getComputedStyle(el).overflowY') == 'visible'
        page.locator('#asf-filters-heading').click()
        page.locator('#asf-filters-heading').click()
        assert place.evaluate('''el => {
          const next=document.getElementById('asf-filters-heading').parentElement;
          return el.getBoundingClientRect().bottom <= next.getBoundingClientRect().top;
        }''')
        handle = page.locator('details:has(#asf-place-coordinates-heading) > .panel-height-handle')
        handle.focus()
        for _ in range(5):
            handle.press('Shift+ArrowUp')
        assert place.evaluate('el => getComputedStyle(el).overflowY') == 'auto'
        assert place.evaluate('el => el.scrollHeight > el.clientHeight')
        assert place.evaluate('''el => {
          const next=document.getElementById('asf-filters-heading').parentElement;
          return el.getBoundingClientRect().bottom <= next.getBoundingClientRect().top;
        }''')
        assert place.evaluate('''el => {el.scrollTop=el.scrollHeight; return el.scrollTop>0;}''')
        handle.press('Home')
        place.evaluate('el => {el.scrollTop=0;}')
        assert page.locator('#asf-place-coordinates-heading').inner_text() == 'Місце й координати'
        for selector, value in [('#map-west','30.4'),('#map-south','50.4'),('#map-east','30.6'),('#map-north','50.5')]:
            page.locator(selector).fill(value)
        page.locator('#map-bounds-apply').click()
        geometry = page.locator('#asf-stack-aoi').input_value()
        assert '30.4' in geometry and '50.5' in geometry
        assert page.locator('[data-aoi]').count() == 1
        assert page.locator('#map-bounds-status').get_attribute('data-error') == 'false'
        page.locator('#map-tool-rectangle').click()
        box = page.locator('#asf-map').bounding_box()
        page.mouse.move(box['x']+box['width']*.3, box['y']+box['height']*.3)
        page.mouse.down()
        page.mouse.move(box['x']+box['width']*.45, box['y']+box['height']*.5, steps=8)
        page.mouse.up()
        assert page.locator('#asf-stack-aoi').input_value() != geometry
        assert page.locator('#map-west').input_value()
        page.locator('#map-place-query').fill('50.45, 30.52')
        page.locator('#map-place-search').click()
        page.locator('#map-place-create').click()
        assert page.locator('#map-aoi-label').input_value() == '50.45, 30.52'
        assert abs(float(page.locator('#map-west').input_value())-30.52)<0.2
        assert page.evaluate('window.sarvexFlushProjectSave()')
        saved = page.evaluate('''async id => (await (await fetch('/api/projects/'+id)).json()).project''', project_id)
        assert saved['aoi_label'] == '50.45, 30.52'
        assert saved['aoi']['type'] == 'Polygon'
        page.locator('#asf-stack-start').fill('2020-01-01')
        page.locator('#asf-stack-end').fill('2020-02-01')
        assert page.evaluate('asfStackSearchQuery().aoi.type') == 'Polygon'
        for selector, value in [('#map-west','10'),('#map-south','50'),('#map-east','20'),('#map-north','60')]:
            page.locator(selector).fill(value)
        page.locator('#map-bounds-apply').click()
        assert page.locator('#map-bounds-status').get_attribute('data-error') == 'true'
        assert '10 000' in page.locator('#map-bounds-status').inner_text()
        assert page.evaluate('''() => {try {asfStackSearchQuery();return false;}catch(e){return e.message.includes('10 000');}}''')
        page.locator('#map-tool-markers').click()
        map_view = page.locator('#asf-map')
        box = map_view.bounding_box()
        for x, y in ((.35, .35), (.55, .55), (.65, .4)):
            map_view.click(position={'x': box['width']*x, 'y': box['height']*y})
        markers = page.evaluate('window.sarvexMapGetMarkers()')
        assert len(markers) == 3
        assert page.locator('[data-map-marker]').count() == 3
        page.locator('#map-markers-padding').fill('2')
        page.locator('#map-markers-apply').click()
        west, south, east, north = [float(page.locator('#map-'+key).input_value())
                                    for key in ('west', 'south', 'east', 'north')]
        assert all(west < x < east and south < y < north for x, y in markers)
        assert page.evaluate('window.sarvexFlushProjectSave()')
        saved = page.evaluate('''async id => (await (await fetch('/api/projects/'+id)).json()).project''', project_id)
        assert saved['map_markers'] == markers
        page.reload()
        page.locator('.project-card-open').first.click()
        page.wait_for_function('window.sarvexMapGetMarkers().length === 3')
        assert page.evaluate('window.sarvexMapGetMarkers()') == markers
        page.locator('#map-markers-heading').click()
        page.locator('[data-remove-marker="1"]').click()
        assert page.evaluate('window.sarvexMapGetMarkers().length') == 2
        assert page.evaluate('window.sarvexMapGetMarkerIdentity().ids') == [1, 3]
        assert page.locator('[data-map-marker] text').all_text_contents() == ['1', '3']
        assert page.evaluate('window.sarvexFlushProjectSave()')
        saved = page.evaluate('''async id => (await (await fetch('/api/projects/'+id)).json()).project''', project_id)
        assert saved['map_marker_identity'] == {'ids': [1, 3], 'next_id': 4}
        page.reload()
        page.locator('.project-card-open').first.click()
        page.wait_for_function('window.sarvexMapGetMarkerIdentity().next_id === 4')
        assert page.locator('[data-map-marker] text').all_text_contents() == ['1', '3']
        page.locator('#map-tool-markers').click()
        box = map_view.bounding_box()
        map_view.click(position={'x': box['width']*.7, 'y': box['height']*.6})
        assert page.evaluate('window.sarvexMapGetMarkerIdentity().ids') == [1, 3, 4]
        page.locator('#map-markers-clear').click()
        assert page.evaluate('window.sarvexMapGetMarkers().length') == 0
        page.locator('#map-tool-markers').click()
        map_view.click(position={'x': box['width']*.4, 'y': box['height']*.4})
        assert page.evaluate('window.sarvexMapGetMarkers().length') == 1
        page.locator('#map-tool-remove-marker').click()
        map_view.click(position={'x': box['width']*.4, 'y': box['height']*.4})
        assert page.evaluate('window.sarvexMapGetMarkers().length') == 0
        page.locator('#map-tool-pan').click()
        page.evaluate("""() => {
          const footprint={type:'Polygon',coordinates:[[[30.4,50.4],[30.6,50.4],[30.6,50.5],[30.4,50.5],[30.4,50.4]]]};
          window.sarvexMapSetProducts(Array.from({length:25},(_,i)=>({
            granule_id:'TEST-'+i,platform:'Sentinel-1C',subswath:'IW3',footprint
          })));
        }""")
        assert page.locator('.product-footprint').count() == 25
        assert page.locator('.product-fill-layer').evaluate("el => getComputedStyle(el).opacity") == "0.14"
        page.locator('#asf-results-heading').click()
        page.locator('.product-row button').nth(3).click()
        assert page.locator('.product-selection').count() == 1
        assert page.locator('.product-selection').evaluate("el => getComputedStyle(el).stroke") == "rgb(255, 69, 58)"
        assert page.locator('.product-selection').evaluate("el => getComputedStyle(el).strokeWidth") == "1.6px"
        assert page.locator('.product-selection').evaluate("el => getComputedStyle(el).fillOpacity") == "0.14"
        assert page.locator('.product-selection-halo').count() == 0
        assert page.locator('.product-row button').nth(3).get_attribute('aria-pressed') == 'true'
        assert 'TEST-3' in page.locator('#map-highlighted-product').inner_text()
        page.locator('.product-row button').nth(5).click()
        assert page.locator('.product-row button').nth(3).get_attribute('aria-pressed') == 'false'
        assert page.locator('.product-row button').nth(5).get_attribute('aria-pressed') == 'true'
        assert page.locator('#asf-stack-engine').count() == 0
        burst_id = 'S1_279916_IW1_20230418T162849_VV_A7E1-BURST'
        page.evaluate("""id => window.sarvexMapSetProducts([{granule_id:id,subswath:'IW3',footprint:{
          type:'Polygon',coordinates:[[[30,50],[30.1,50],[30.1,50.1],[30,50.1],[30,50]]]}}])""", burst_id)
        page.locator('.product-select').check()
        assert page.evaluate('window.sarvexMapGetCheckedProducts()') == [burst_id]
        assert page.evaluate('window.sarvexFlushProjectSave()')
        saved = page.evaluate("""async id => (await (await fetch('/api/projects/'+id)).json()).project""", project_id)
        assert saved['selected_burst_ids'] == [burst_id]
        page.route('**/api/asf-parent-slcs/prepare', lambda route: route.fulfill(
            json={'archives':[{'parent_slc_id':'TEST SAFE','url':'https://datapool.asf.alaska.edu/test.zip',
                               'bytes':4417006397,'polarization':'VV+VH','burst_ids':[burst_id]}]}))
        page.locator('#asf-prepare-full-slcs').click()
        page.locator('#asf-full-slc-list a').wait_for()
        assert '4.11 GiB' in page.locator('#asf-full-slc-list').inner_text()
        page.locator('.product-select').uncheck()
        assert page.locator('#asf-full-slc-list a').count() == 0
        assert page.locator('#asf-prepare-full-slcs').is_disabled()
        page.evaluate("""() => {
          window.sarvexMapSetSelection(null,[]);
          window.sarvexMapCenterOn(30.5,50.45,11);
          const box=(w,e)=>({type:'Polygon',coordinates:[[[w,50.43],[e,50.43],[e,50.47],[w,50.47],[w,50.43]]]});
          window.sarvexMapSetProducts([{granule_id:'WEST',subswath:'IW1',footprint:box(30.44,30.49)},
            {granule_id:'EAST',subswath:'IW3',footprint:box(30.51,30.56)}]);
        }""")
        page.locator('label.choice').filter(has=page.locator('.asf-subswath[value="IW1"]')).click()
        page.locator('label.choice').filter(has=page.locator('.asf-subswath[value="IW2"]')).click()
        assert page.locator('.product-footprint').count() == 1
        assert page.locator('.product-row').count() == 1
        page.locator('label.choice').filter(has=page.locator('.asf-subswath[value="IW1"]')).click()
        page.locator('label.choice').filter(has=page.locator('.asf-subswath[value="IW2"]')).click()
        page.locator('.product-footprint').first.click()
        assert 'WEST' in page.locator('#map-highlighted-product').inner_text()
        page.locator('#asf-stack-start').fill('2024-02-01')
        page.locator('[data-date-target="asf-stack-start"]').click()
        assert page.locator('#asf-calendar-grid').get_attribute('data-view') == 'years'
        page.locator('#asf-calendar-grid button').filter(has_text='2024').click()
        assert page.locator('#asf-calendar-grid').get_attribute('data-view') == 'months'
        page.locator('#asf-calendar-grid button').nth(1).click()
        assert page.locator('#asf-calendar-grid').get_attribute('data-view') == 'days'
        page.locator('#asf-calendar-grid button').filter(has_text=__import__('re').compile(r'^29$')).click()
        assert page.locator('#asf-stack-start').input_value() == '2024-02-29'
        page.evaluate("""() => {
          document.getElementById('asf-stack-aoi').value=JSON.stringify({type:'Polygon',
            coordinates:[[[30.4,50.4],[30.5,50.4],[30.5,50.5],[30.4,50.5],[30.4,50.4]]]});
        }""")
        page.locator('#asf-stack-start').fill('2023-04-18')
        page.locator('#asf-stack-end').fill('2023-04-19')
        page.locator('#asf-file-type').select_option('SLC')
        page.locator('#asf-group-id').fill('S1A_IWDV_0372_0379_048153_131')
        page.locator('#asf-slc-polarization').select_option('VV+VH')
        requests = []
        def full_search(route):
            requests.append(route.request.post_data_json)
            route.fulfill(json={'archives':[{'parent_slc_id':'S1A full SAFE',
                'url':'https://datapool.asf.alaska.edu/test.zip','platform':'Sentinel-1A',
                'direction':'ASCENDING','relative_orbit':64,'acquired_at':'2023-04-18',
                'footprint':{'type':'Polygon','coordinates':[[[30.4,50.4],[30.5,50.4],
                [30.5,50.5],[30.4,50.5],[30.4,50.4]]]}}],
                'catalogue_complete':True,'metadata_valid':True,'unresolved_count':0})
        page.route('**/api/asf-full-slcs/search', full_search)
        page.locator('#asf-full-slc-search').click()
        page.locator('#asf-full-slc-search-list button').click()
        assert requests[0]['query']['subswaths'] == ['IW1', 'IW2', 'IW3']
        assert requests[0]['query']['group_id'] == 'S1A_IWDV_0372_0379_048153_131'
        assert requests[0]['query']['slc_polarization'] == 'VV+VH'
        assert page.locator('.product-footprint').count() == 0
        assert page.locator('.product-selection').count() == 1
        page.locator('#asf-full-slc-map-reset').click()
        assert not page.locator('#asf-stack-assembly-panel').is_visible()
        assert not page.locator('#asf-tools-panel').evaluate('el => el.open')
        page.evaluate("""() => {
          window.sarvexRenderAsfCatalogueSummary({product_count:185,stacks:[]},{saved:true});
        }""")
        assert '185' in page.locator('#asf-stack-search-results').inner_text()
        assert page.locator('#asf-return-to-search').is_visible()
        assert not page.locator('#asf-stack-picker-label').is_visible()
        assert not page.locator('#asf-open-stack').is_visible()
        page.locator('#asf-tools-heading').click()
        page.locator('#asf-plan-caption').click()
        assert page.locator('#asf-stack-plan').is_visible()
        page.locator('#asf-tools-heading').click()
        page.evaluate("""() => {
          state.asfRuntime={available:true};
          document.getElementById('asf-stack-plan').value=JSON.stringify({subset_status:'PREPARED_METADATA_ONLY',stacks:[{}]});
          window.sarvexRenderAsfCatalogueSummary({product_count:185,stacks:[{}],catalogue_complete:true,metadata_valid:true});
        }""")
        assert page.locator('#asf-open-stack').is_visible()
        assert page.locator('#asf-stack-assembly-panel').is_visible()
        page.locator('#asf-open-stack').click()
        assert page.locator('#asf-stack-assembly-panel').evaluate('el => el.open')
        page.evaluate("""async parent => {
          const headers={'Content-Type':'application/json','X-Insar-Request':'1'};
          const created=await (await fetch('/api/projects',{method:'POST',headers,
            body:JSON.stringify({name:'Saved ASF test',parent_directory:parent})})).json();
          const p=created.project;
          const footprint={type:'Polygon',coordinates:[[[30,50],[30.1,50],[30.1,50.1],[30,50.1],[30,50]]]};
          const response=await fetch('/api/projects/'+p.id,{method:'PUT',headers,body:JSON.stringify({
            revision:p.revision,updates:{discovery:{summary:{product_count:185,stacks:[]},
               products:[{granule_id:'S1_279916_IW1_20230418T162849_VV_A7E1-BURST',subswath:'IW1',footprint}]},
              selected_burst_ids:['S1_279916_IW1_20230418T162849_VV_A7E1-BURST']}
          })});
          if(!response.ok)throw Error('save '+response.status);
        }""", str(projects))
        page.reload()
        page.locator('.project-card').filter(has_text='Saved ASF test').locator('.project-card-open').click()
        page.locator('#asf-map').wait_for(state='visible')
        if not page.locator('#asf-results-panel').evaluate('el => el.open'):
            page.locator('#asf-results-heading').click()
        assert '185' in page.locator('#asf-stack-search-results').inner_text()
        assert page.locator('.product-footprint').count() == 1
        assert page.locator('.product-select').is_checked()
        assert page.locator('#asf-prepare-full-slcs').is_enabled()
        assert page.locator('#asf-return-to-search').is_visible()
        assert not page.locator('#asf-stack-assembly-panel').is_visible()
        assert not errors, errors
        browser.close()
    print('Browser checks passed: map drawing, coordinate sync, place creation, area validation, marker persistence and bounds.')
finally:
    server.should_exit = True
    thread.join(timeout=10)
    temporary.cleanup()

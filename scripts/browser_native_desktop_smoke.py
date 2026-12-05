#!/usr/bin/env python3
"""Opt-in real local browser/worker smoke; uses an explicitly selected real fixture.

Synthetic route fixtures are never represented as independent products. No external
page requests are permitted, and this driver alone makes no Windows claim.
Outputs are written to a NEW evidence directory, separate from historical QA.
"""
from __future__ import annotations
import argparse,hashlib,json,math,os,re,shutil,subprocess,sys,time
from pathlib import Path



def candidate_diagnostics(page, origin, label):
    message = ""
    preflight = ""
    try:
        node = page.locator("#message")
        if node.is_visible():
            message = node.inner_text()
    except Exception:
        pass
    try:
        node = page.locator("#preflight-summary")
        if node.is_visible():
            preflight = node.inner_text()
    except Exception:
        pass
    queue = {}
    try:
        response = page.request.get(origin + "/api/jobs", timeout=5000)
        if response.ok:
            payload = response.json()
            queue = {
                "queue_status": payload.get("queue_status"),
                "matching_jobs": [
                    {"id": job.get("id"), "state": job.get("state"), "label": job.get("label")}
                    for job in payload.get("jobs", []) if job.get("label") == label
                ],
            }
        else:
            queue = {"http_status": response.status, "body": response.text()[:2000]}
    except Exception as exc:
        queue = {"diagnostic_error": str(exc)}
    card = page.locator(".job").filter(has=page.locator(".job-name").get_by_text(label, exact=True))
    state = ""
    try:
        if card.count():
            state = card.locator(".job-state").get_attribute("class") or ""
    except Exception:
        pass
    return {"label": label, "message": message, "preflight_summary": preflight,
        "ui_state_class": state, **queue}


def wait_for_candidate(page, origin, label, report, timeout=120000):
    try:
        page.wait_for_function(
            """label => {
                const card = [...document.querySelectorAll('.job')]
                    .find(item => item.querySelector('.job-name')?.textContent.trim() === label);
                if (card) {
                    const state = card.querySelector('.job-state');
                    return state && ['COMPLETED', 'FAILED', 'CANCELLED']
                        .some(name => state.classList.contains(name));
                }
                const message = document.querySelector('#message');
                return message?.classList.contains('error') && Boolean(message.textContent.trim());
            }""",
            arg=label,
            timeout=timeout,
        )
    except Exception as exc:
        diagnostic = candidate_diagnostics(page, origin, label)
        report["candidate_submission_diagnostic"] = diagnostic
        raise RuntimeError(
            f"Browser candidate {label} did not reach a terminal state: "
            f"{json.dumps(diagnostic, ensure_ascii=False)}"
        ) from exc
    diagnostic = candidate_diagnostics(page, origin, label)
    card = page.locator(".job").filter(has=page.locator(".job-name").get_by_text(label, exact=True))
    if not card.count() or not card.locator(".job-state.COMPLETED").count():
        report["candidate_submission_diagnostic"] = diagnostic
        raise RuntimeError(
            f"Browser candidate {label} was rejected or failed: "
            f"{json.dumps(diagnostic, ensure_ascii=False)}"
        )
    return card


def finite_raster_cell(map_data):
    """Pick a visible data cell for a browser click, preferring the map centre."""
    if map_data.get('kind') != 'raster':
        raise ValueError('The browser pixel-selection smoke requires a raster product')
    values = map_data.get('values_mm_year')
    if not isinstance(values, list) or not values or not isinstance(values[0], list):
        raise ValueError('The browser map has no raster preview values')
    centre_y = (len(values) - 1) / 2
    centre_x = (len(values[0]) - 1) / 2
    candidates = []
    for row, values_row in enumerate(values):
        for column, value in enumerate(values_row):
            if isinstance(value, (int, float)) and math.isfinite(float(value)):
                candidates.append(((row - centre_y) ** 2 + (column - centre_x) ** 2,
                    row, column, float(value)))
    if not candidates:
        raise ValueError('The browser map contains no finite raster pixel to select')
    _, row, column, value = min(candidates)
    return row, column, value


def click_raster_cell(page, job_id, map_data, row, column):
    """Click a preview cell and require the visible job's pixel request to finish."""
    canvas = page.locator('#map')
    box = canvas.bounding_box()
    dimensions = canvas.evaluate('(element) => ({width: element.width, height: element.height})')
    preview = map_data['values_mm_year']
    height, width = len(preview), len(preview[0])
    if not (0 <= row < height and 0 <= column < width):
        raise ValueError('The chosen raster cell is outside the displayed map')
    scale = min((dimensions['width'] - 30) / width, (dimensions['height'] - 30) / height)
    offset_x = (dimensions['width'] - width * scale) / 2
    offset_y = (dimensions['height'] - height * scale) / 2
    position = {
        'x': (offset_x + (column + 0.5) * scale) * box['width'] / dimensions['width'],
        'y': (offset_y + (row + 0.5) * scale) * box['height'] / dimensions['height'],
    }
    with page.expect_response(
            lambda response: f'/api/jobs/{job_id}/pixel?' in response.url,
            timeout=15000) as response_info:
        canvas.click(position=position, timeout=10000)
    response = response_info.value
    if not response.ok:
        raise RuntimeError(
            f"Pixel endpoint returned HTTP {response.status}: {response.text()[:2000]}"
        )
    pixel = response.json()
    step = int(map_data.get('step', 1))
    expected_row, expected_column = row * step, column * step
    if pixel.get('row') != expected_row or pixel.get('column') != expected_column:
        raise AssertionError(
            f"Pixel endpoint selected ({pixel.get('row')}, {pixel.get('column')}); "
            f"expected ({expected_row}, {expected_column})"
        )
    return {'preview_row': row, 'preview_column': column,
        'row': expected_row, 'column': expected_column,
        'velocity_mm_year': pixel.get('velocity_mm_year'), 'preview_step': step,
        'pixel_request_http_status': response.status}


def run_default_example_route(page, details, output, report, protocol_bind_requests,
                              candidate_submissions):
    """Run the untouched bundled Fernandina example through the exploratory UI route."""
    capabilities_response = page.request.get(details['origin'] + '/api/capabilities')
    if not capabilities_response.ok:
        raise RuntimeError('The local desktop did not expose its bundled example.')
    capabilities = capabilities_response.json()
    example = next((item for item in capabilities.get('examples', [])
                    if item.get('id') == 'fernandina'), None)
    if not isinstance(example, dict):
        raise RuntimeError('The bundled Fernandina example is missing from local capabilities.')
    source = Path(example['input']).resolve(strict=True)
    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    checkbox = page.locator('#preregister-validation')
    if checkbox.is_checked():
        raise AssertionError('A fresh desktop form must default to exploratory mode.')
    if page.locator('#use-json').is_checked():
        raise AssertionError('A fresh desktop form must use the bundled example request controls.')
    if page.locator('#validation-protocol-fields').evaluate('(node) => node.open'):
        raise AssertionError('The advanced protocol fields must remain closed in the default route.')

    page.locator('#load-example').click()
    loaded_source = Path(page.locator('#input').input_value()).resolve(strict=True)
    if loaded_source != source:
        raise AssertionError('Load Fernandina did not select the bundled example unchanged.')
    if checkbox.is_checked() or page.locator('#use-json').is_checked():
        raise AssertionError('Loading the example must preserve the unchecked exploratory/default route.')
    if page.locator('#validation-protocol-id').input_value().strip():
        raise AssertionError('Loading the example must not populate a validation protocol ID.')
    label = page.locator('#label').input_value()
    row = int(page.locator('#ref-y').input_value())
    column = int(page.locator('#ref-x').input_value())
    page.locator('#submit').click()
    card = wait_for_candidate(page, details['origin'], label, report, timeout=300000)
    jobs_response = page.request.get(details['origin'] + '/api/jobs')
    if not jobs_response.ok:
        raise RuntimeError('The desktop queue could not be read after the Fernandina run.')
    matching = [item for item in jobs_response.json().get('jobs', []) if item.get('label') == label]
    if len(matching) != 1:
        raise AssertionError('Expected one completed bundled Fernandina candidate.')
    job = matching[0]
    if job.get('state') != 'COMPLETED' or job.get('validation_protocol') is not None:
        raise AssertionError('The default exploratory candidate did not complete without a bound protocol.')
    if protocol_bind_requests:
        raise AssertionError('The default exploratory route must not call the protocol bind endpoint.')
    matching_submissions = [item for item in candidate_submissions if item.get('label') == label]
    if len(matching_submissions) != 1:
        raise AssertionError('Expected one native job submission from the default form.')
    submitted_specification = matching_submissions[0].get('specification', {})
    if (Path(submitted_specification.get('input', '')).resolve(strict=True) != source
            or submitted_specification.get('validation_protocol') is not None):
        raise AssertionError('The default UI changed the example input or attached hidden protocol state.')

    product = (job.get('result') or {}).get('products', [None])[0]
    if not isinstance(product, dict) or product.get('kind') != 'sbas':
        raise AssertionError('The default Fernandina route produced no SBAS product identity.')
    product_directory = Path(job['output_directory']).resolve(strict=True) / product['directory']
    native_product = product_directory / 'native_sbas.h5'
    product_receipt = product_directory / 'run.json'
    if not native_product.is_file() or not product_receipt.is_file():
        raise AssertionError('The completed SBAS product or its run receipt is missing.')
    product_report = json.loads(product_receipt.read_text(encoding='utf-8'))
    if product_report.get('scientific_acceptance') is not False:
        raise AssertionError('The bundled fixture must not claim scientific acceptance.')
    source_digest_after = hashlib.sha256(source.read_bytes()).hexdigest()
    if source_digest_after != source_digest:
        raise AssertionError('The bundled Fernandina source changed during the exploratory run.')

    export_reports = {}
    base = f"{details['origin']}/api/jobs/{job['id']}/observations"
    for label_name, suffix in (
            ('json', f'.bundle.json?row={row}&column={column}'),
            ('hdf5', f'.bundle.h5?row={row}&column={column}'),
            ('csv', f'.csv?row={row}&column={column}')):
        response = page.request.get(base + suffix)
        if not response.ok:
            raise RuntimeError(f"Fernandina observation {label_name} export returned HTTP {response.status}.")
        body = response.body()
        if not body:
            raise AssertionError(f'Fernandina observation {label_name} export was empty.')
        entry = {'http_status': response.status, 'content_type': response.headers.get('content-type'),
            'bytes': len(body), 'sha256': hashlib.sha256(body).hexdigest()}
        if label_name == 'json':
            bundle = json.loads(body.decode('utf-8'))
            if (bundle.get('schema_version') != 'insar-observation-bundle/1'
                    or not isinstance(bundle.get('bundle_sha256'), str)
                    or len(bundle.get('epochs', [])) != 36):
                raise AssertionError('Fernandina JSON export does not match the 36-epoch observation contract.')
            entry.update(schema_version=bundle['schema_version'], epochs=len(bundle['epochs']),
                bundle_sha256=bundle['bundle_sha256'])
        elif label_name == 'hdf5' and not body.startswith(b'\x89HDF\r\n\x1a\n'):
            raise AssertionError('Fernandina HDF5 export has no HDF5 signature.')
        elif label_name == 'csv' and len(body.splitlines()) != 37:
            raise AssertionError('Fernandina CSV export does not contain a header plus 36 epochs.')
        export_reports[label_name] = entry

    map_response = page.request.get(f"{details['origin']}/api/jobs/{job['id']}/map")
    if not map_response.ok:
        raise RuntimeError('The completed default Fernandina result map is unavailable.')
    map_data = map_response.json()
    pixel_row, pixel_column, _ = finite_raster_cell(map_data)
    card.get_by_role('button', name='Відкрити результат', exact=True).click()
    page.locator('#viewer-content').wait_for(state='visible')
    page.locator('#result-subtitle').wait_for(state='visible', timeout=15000)
    selected_pixel = click_raster_cell(page, job['id'], map_data, pixel_row, pixel_column)
    page.locator('#pixel-summary').filter(has_text='мм/рік').wait_for(timeout=15000)
    report['default_example_route'] = {
        'status': 'PASSED', 'ui_sequence': 'fresh form -> Load Fernandina -> Add to queue -> open result',
        'protocol_checkbox_default': False, 'advanced_protocol_fields_open': False,
        'protocol_bind_calls': len(protocol_bind_requests), 'candidate_job_id': job['id'],
        'candidate_state': job['state'], 'validation_protocol': None,
        'input': {'path': str(source), 'bytes': source.stat().st_size, 'sha256': source_digest,
            'sha256_after_run': source_digest_after},
        'product': {'kind': product['kind'], 'directory': product['directory'],
            'native_sbas_sha256': hashlib.sha256(native_product.read_bytes()).hexdigest(),
            'run_receipt_sha256': hashlib.sha256(product_receipt.read_bytes()).hexdigest(),
            'shape': [len(map_data['values_mm_year']), len(map_data['values_mm_year'][0])],
            'scientific_readiness': job['result'].get('scientific_readiness'),
            'scientific_acceptance': job['result'].get('scientific_acceptance')},
        'observation_exports': export_reports,
        'selected_pixel': selected_pixel,
        'pixel_summary': page.locator('#pixel-summary').inner_text(),
        'map_summary': page.locator('#result-subtitle').inner_text(),
        'scientific_acceptance': False,
    }
    page.screenshot(path=str(output / 'desktop-default-example-result.png'), full_page=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--chromium',type=Path)
    parser.add_argument('--external-connection-file',type=Path,
        help='Exercise an already running local desktop; the caller owns its lifecycle.')
    parser.add_argument('--external-session-file',type=Path,
        help='Use an already bootstrapped local desktop session; the caller owns its lifecycle.')
    parser.add_argument('--bundle-dir',type=Path,
        help='Exact installed Windows bundle used to prepare a private-runtime comparison fixture.')
    parser.add_argument('--acceptance-driver',type=Path,
        help='Windows bundle acceptance driver containing the private MintPy fixture writer.')
    parser.add_argument('--comparison-input',type=Path,
        help='Explicit synthetic exact-time stack used only by the installed comparison UI route smoke.')
    parser.add_argument('--default-example',action='store_true',
        help='Exercise fresh UI -> untouched bundled Fernandina example -> exploratory result and observation exports.')
    args=parser.parse_args()
    if args.external_connection_file is not None and args.external_session_file is not None:
        parser.error('Choose one external connection or session file.')
    route_arguments=(args.bundle_dir,args.acceptance_driver,args.comparison_input)
    if any(value is not None for value in route_arguments) and not all(value is not None for value in route_arguments):
        parser.error('--bundle-dir, --acceptance-driver, and --comparison-input must be supplied together.')
    if args.default_example and any(value is not None for value in route_arguments):
        parser.error('--default-example is a separate route from the preregistered comparison smoke.')
    output=args.output.absolute();output.mkdir(parents=True,exist_ok=False)
    external_server=args.external_connection_file is not None or args.external_session_file is not None
    session_cookie=None
    if args.external_connection_file is not None:
        connection=args.external_connection_file.resolve(strict=True)
        log=None;process=None
    elif args.external_session_file is not None:
        connection=args.external_session_file.resolve(strict=True)
        log=None;process=None
    else:
        connection=output/'private-connection.json'
        log=(output/'server.log').open('x',encoding='utf-8')
        environment=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
        process=subprocess.Popen([sys.executable,'-m','insar_monitor.desktop','--data-directory',str(output/'desktop'),
            '--no-browser','--connection-file',str(connection)],stdout=log,stderr=subprocess.STDOUT,env=environment)
    report={'scope':'installed_bundle_local_browser_worker' if external_server else 'real_fixture_local_browser_worker','host_platform':sys.platform,
        'windows_execution':'RUNNING' if sys.platform=='win32' else 'NOT_RUN',
        'scientific_acceptance':False}
    errors=[];external=[]
    try:
        if not external_server:
            deadline=time.monotonic()+30
            while not connection.exists() and time.monotonic()<deadline:
                if process.poll() is not None:raise RuntimeError('Local server exited; see server.log')
                time.sleep(.05)
        details=json.loads(connection.read_text())
        if not re.fullmatch(r'http://127\.0\.0\.1:\d+',str(details.get('origin',''))):
            raise ValueError('The desktop connection must use a loopback origin')
        if args.external_session_file is not None:
            session_cookie=details.get('session_cookie')
            if (not isinstance(session_cookie,str) or not session_cookie.isascii()
                    or len(session_cookie)<24 or not re.fullmatch(r'[A-Za-z0-9_-]+',session_cookie)):
                raise ValueError('The external browser session cookie is missing or invalid')
        elif not str(details.get('bootstrap_url','')).startswith(details['origin']+'/bootstrap?token='):
            raise ValueError('The desktop connection must contain its tokenized bootstrap URL')
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            executable=str(args.chromium) if args.chromium else shutil.which('chromium')
            browser=playwright.chromium.launch(headless=True,executable_path=executable,args=['--no-sandbox'])
            page=browser.new_page(viewport={'width':1450,'height':1150},device_scale_factor=1)
            if session_cookie is not None:
                page.context.add_cookies([{'name':'insar_session','value':session_cookie,
                    'url':details['origin'],'httpOnly':True,'sameSite':'Strict'}])
            page.on('pageerror',lambda error:errors.append(str(error)))
            api_job_requests=[]
            page.on('request',lambda request:api_job_requests.append(request.url)
                if '/api/jobs/' in request.url and ('/map?' in request.url or '/pixel?' in request.url) else None)
            protocol_bind_requests=[]
            candidate_submissions=[]
            def observe_request(request):
                path=request.url.split('?',1)[0]
                if request.method=='POST' and path.endswith('/api/validation-protocol/bind'):
                    protocol_bind_requests.append(request.url)
                if request.method=='POST' and path.endswith('/api/jobs'):
                    try:candidate_submissions.append(json.loads(request.post_data or '{}'))
                    except (TypeError,ValueError):candidate_submissions.append({})
            page.on('request',observe_request)
            def route(request):
                if request.request.url.startswith(details['origin']+'/'):
                    request.continue_()
                else:
                    external.append(request.request.url.split('?',1)[0]);request.abort()
            page.route('**/*',route)
            page.goto(details['origin']+'/' if session_cookie is not None else details['bootstrap_url'],
                wait_until='networkidle')
            page.locator('#engine-state').filter(has_text='Рушії готові').wait_for(timeout=15000)
            report['js_exact_point_id_contract']=page.evaluate("""() => {
                let unsafeRejected=false;try{exactPointId(9007199254740992)}catch{unsafeRejected=true}
                return {minimum:exactPointId('-9223372036854775808'),
                    aboveSafeInteger:exactPointId('9007199254740993'),
                    maximum:exactPointId('9223372036854775807'),unsafeNumberRejected:unsafeRejected}
            }""")
            if report['js_exact_point_id_contract'] != {'minimum':'-9223372036854775808',
                    'aboveSafeInteger':'9007199254740993','maximum':'9223372036854775807',
                    'unsafeNumberRejected':True}:
                raise AssertionError('Browser point ID conversion lost signed int64 precision')
            if args.default_example:
                run_default_example_route(page,details,output,report,protocol_bind_requests,candidate_submissions)
                report['browser_version']=browser.version
                report['console_page_errors']=errors
                report['unexpected_external_requests']=external
                if errors or external:
                    raise AssertionError('Default example browser route produced page errors or external requests')
                if not external_server:
                    with page.expect_response(
                            lambda response: response.url.endswith('/api/shutdown')
                            and response.request.method == 'POST', timeout=15000) as shutdown_info:
                        page.locator('#shutdown').click()
                    shutdown_response=shutdown_info.value
                    if not shutdown_response.ok:
                        raise RuntimeError(f'Desktop shutdown returned HTTP {shutdown_response.status}')
                    page.locator('#engine-state').filter(has_text='Застосунок завершено').wait_for(
                        state='attached',timeout=15000)
                    report['server_shutdown']={'http_status':shutdown_response.status,'ui_acknowledged':True}
                browser.close()
                if process is not None:
                    try:process.wait(timeout=45)
                    except subprocess.TimeoutExpired as exc:
                        server_log=(output/'server.log').read_text(encoding='utf-8',errors='replace')
                        raise RuntimeError('Desktop server did not stop after default example acceptance; '
                            f'server.log tail: {server_log[-4000:]}') from exc
                    if process.returncode:
                        raise RuntimeError(f'Desktop shutdown exited with status {process.returncode}')
                report['status']='PASS'
                if sys.platform=='win32':
                    report['windows_execution']='INSTALLED_BUNDLE_DEFAULT_EXAMPLE_BROWSER_PASS' if external_server else 'SOURCE_DEFAULT_EXAMPLE_BROWSER_PASS'
                (output/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                print(json.dumps({'status':report['status'],'default_example_route':report['default_example_route'],
                    'browser_version':report['browser_version'],'mobile_horizontal_overflow':False}))
                return
            page.locator('#load-example').click()
            comparison_input=args.comparison_input
            if comparison_input is None:
                source_input=Path(page.locator('#input').input_value()).resolve(strict=True)
                synthetic_path=output/'synthetic-exact-time-input'/'contracted-crop.h5'
                from check_native_desktop_windows import prepare_synthetic_exact_time_input
                fixture=prepare_synthetic_exact_time_input(source_input,synthetic_path)
                comparison_input=Path(fixture['path'])
                report['synthetic_preregistration_fixture']={
                    'input_sha256':fixture['input_sha256'],'source_sha256':fixture['source_sha256'],
                    'grid_id':fixture['grid_id'],'acquisition_time_basis':fixture['acquisition_time_basis'],
                    'independent_reference':False,'scientific_acceptance':False}
            page.locator('#input').fill(str(comparison_input.resolve(strict=True)))
            page.locator('#format').select_option('native')
            page.locator('#inspect').click()
            page.locator('#input-summary').filter(has_text='36 епох').wait_for(timeout=15000)
            inspected=page.evaluate("""async () => {
                const input=document.querySelector('#input').value;
                const response=await fetch('/api/inspect',{method:'POST',credentials:'same-origin',
                    headers:{'Content-Type':'application/json','X-Insar-Request':'1'},
                    body:JSON.stringify({input,input_format:document.querySelector('#format').value})});
                if(!response.ok)throw new Error('Exact product inspection failed in browser preregistration.');
                return await response.json();
            }""")
            geometry_contract=inspected.get('metadata',{}).get('geometry_time_contract')
            if not isinstance(geometry_contract,dict) or not isinstance(geometry_contract.get('grid_id'),str):
                raise ValueError('The exact browser fixture has no grid identity for preregistration.')
            raw_date=str(inspected['dates'][0])
            reference_date=(f'{raw_date[:4]}-{raw_date[4:6]}-{raw_date[6:8]}'
                if len(raw_date)==8 and raw_date.isdigit() else raw_date[:10])
            if len(reference_date)!=10 or reference_date[4:5]!='-' or reference_date[7:8]!='-':
                raise ValueError('The browser fixture has no canonical product date for preregistration.')
            page.locator('#validation-protocol-fields').evaluate(
                "details => { details.open = true; details.querySelectorAll('details').forEach(child => child.open = true); }")
            page.locator('#validation-protocol-id').fill('')
            page.locator('#validation-plan-input').fill('')
            page.locator('#preregister-validation').check()
            page.locator('#submit').click()
            page.locator('#message').filter(has_text='Protocol ID').wait_for(timeout=15000)
            incomplete_message=page.locator('#message').inner_text()
            report['incomplete_preregistration_attempt']={
                'message':incomplete_message,
                'invalid_form_controls':page.locator('#job-form').evaluate(
                    "form => [...form.querySelectorAll(':invalid')].map(control => ({id:control.id, name:control.name, value:control.value}))")}
            if 'Protocol ID' not in incomplete_message or 'observation plan' not in incomplete_message:
                raise AssertionError('Explicit incomplete preregistration did not explain the missing fields.')
            if protocol_bind_requests or candidate_submissions:
                raise AssertionError('Incomplete preregistration must be rejected before bind or queue submission.')

            policy={'schema_version':'insar-numerical-policy/1','velocity_tolerance_mm_year':.5,
                'displacement_tolerance_mm':1.,'min_common_points':4,
                'frozen_at_utc':page.evaluate("new Date(Date.now()-60000).toISOString()")}
            validation_plan={'schema_version':'insar-sbas-observation-plan/1',
                'plan_id':'installed-browser-prepared-sbas','grid_id':geometry_contract['grid_id'],
                'pixels':[[15,15],[15,16],[16,15],[16,16]],'reference_pixel':[16,16],
                'reference_date':reference_date}
            page.locator('#validation-protocol-id').fill('installed-browser-prepared-sbas-v1')
            page.locator('#validation-policy-input').fill(json.dumps(policy,ensure_ascii=False))
            page.locator('#validation-plan-input').fill(json.dumps(validation_plan,ensure_ascii=False))
            page.locator('#preregister-validation').check()
            label_a='AUDIT-A'
            label_b='AUDIT-B'
            page.locator('#label').fill(label_a)
            page.locator('#ref-y').fill('16');page.locator('#ref-x').fill('16');page.locator('#coherence').fill('0.3')
            page.locator('#submit').click()
            card_a=wait_for_candidate(page,details['origin'],label_a,report)
            jobs=page.request.get(details['origin']+'/api/jobs').json()['jobs']
            job_a=next(job for job in jobs if job['label']==label_a)
            job_a_id=job_a['id']
            map_a_response=page.request.get(f"{details['origin']}/api/jobs/{job_a_id}/map")
            if map_a_response.status!=200:
                raise AssertionError('The browser candidate map is unavailable for pixel selection')
            map_a=map_a_response.json()
            pixel_row,pixel_column,_=finite_raster_cell(map_a)
            card_a.get_by_role('button',name='Відкрити результат',exact=True).click()
            page.locator('#viewer-content').wait_for(state='visible')
            page.locator('#result-subtitle').filter(has_text='32 × 32').wait_for(timeout=15000)
            report['selected_pixel']=click_raster_cell(page,job_a_id,map_a,pixel_row,pixel_column)
            page.locator('#pixel-summary').filter(has_text='мм/рік').wait_for(timeout=15000)
            pixel_summary_a=page.locator('#pixel-summary').inner_text()
            map_summary_a=page.locator('#result-subtitle').inner_text()
            metadata_summary_a=page.locator('#result-metadata').inner_text()
            report['header_summary']=page.locator('#input-summary').inner_text()

            saved_bound_spec=json.loads(page.locator('#specification').input_value())
            if (not page.locator('#use-json').is_checked() or page.locator('#preregister-validation').is_checked()
                    or not saved_bound_spec.get('validation_protocol')):
                raise AssertionError('A successful bind must save the exact bound JSON and turn off the bind checkbox.')
            bound_hash=saved_bound_spec['validation_protocol']['protocol_sha256']
            page.locator('#label').fill('AUDIT-BOUND-JSON')
            page.locator('#submit').click()
            card_bound=wait_for_candidate(page,details['origin'],'AUDIT-BOUND-JSON',report)
            jobs=page.request.get(details['origin']+'/api/jobs').json()['jobs']
            job_bound=next(job for job in jobs if job['label']=='AUDIT-BOUND-JSON')
            if (job_bound.get('validation_protocol_sha256')!=bound_hash
                    or job_bound.get('validation_protocol',{}).get('protocol_sha256')!=bound_hash
                    or len(protocol_bind_requests)!=1):
                raise AssertionError('Submitting already-bound JSON must retain its protocol without rebinding.')
            report['already_bound_json_route']={'status':'PASSED','job_id':job_bound['id'],
                'protocol_sha256':bound_hash,'protocol_bind_calls_after_resubmit':len(protocol_bind_requests)}

            page.locator('#specification-details > summary').click()
            page.locator('#use-json').uncheck()
            page.locator('#label').fill(label_b)
            page.locator('#ref-y').fill('15');page.locator('#ref-x').fill('15')
            page.locator('#submit').click()
            card_b=wait_for_candidate(page,details['origin'],label_b,report)
            jobs=page.request.get(details['origin']+'/api/jobs').json()['jobs']
            job_b=next(job for job in jobs if job['label']==label_b)
            job_b_id=job_b['id']
            if (job_a.get('validation_protocol_sha256') is None
                    or job_a.get('validation_protocol',{}).get('protocol_sha256')!=job_a['validation_protocol_sha256']):
                raise AssertionError('The UI candidate did not retain its immutable preregistration protocol.')
            map_b_response=page.request.get(f"{details['origin']}/api/jobs/{job_b_id}/map")
            if map_b_response.status!=200:
                raise AssertionError('Both independent job maps must be available')
            values_a=map_a['values_mm_year']
            values_b=map_b_response.json()['values_mm_year']
            differences=[abs(float(a)-float(b)) for row_a,row_b in zip(values_a,values_b)
                for a,b in zip(row_a,row_b) if isinstance(a,(int,float)) and isinstance(b,(int,float))]
            max_difference=max(differences,default=0.0)
            if max_difference<=1e-9:raise AssertionError('The two distinct references produced identical maps')

            card_b.get_by_role('button',name='Журнал').click()
            page.locator('#log').wait_for(state='visible')
            page.wait_for_timeout(250)
            if page.locator('#result-subtitle').inner_text()!=map_summary_a:
                raise AssertionError('Opening job B log changed the visible map identity')
            if page.locator('#result-metadata').inner_text()!=metadata_summary_a:
                raise AssertionError('Opening job B log changed the visible map metadata')
            report['selected_pixel_after_log']=click_raster_cell(
                page,job_a_id,map_a,pixel_row,pixel_column)
            page.locator('#pixel-summary').filter(has_text='мм/рік').wait_for(timeout=15000)
            report['pixel_summary']=page.locator('#pixel-summary').inner_text()
            report['map_summary']=page.locator('#result-subtitle').inner_text()
            if report['pixel_summary']!=pixel_summary_a:
                raise AssertionError('Pixel request after opening job B log did not remain on job A')
            page.wait_for_timeout(250)
            if not any(f'/api/jobs/{job_a_id}/map?' in url for url in api_job_requests):
                raise AssertionError('The browser did not request the displayed map from job A')
            if any(f'/api/jobs/{job_b_id}/map?' in url or f'/api/jobs/{job_b_id}/pixel?' in url
                    for url in api_job_requests):
                raise AssertionError('The visible job A map or pixel request was redirected to job B')
            if not any(f'/api/jobs/{job_a_id}/pixel?' in url for url in api_job_requests):
                raise AssertionError('The pixel request was not bound to the visible job A map')
            report['independent_viewer_check']={'status':'PASSED','displayed_job_id':job_a_id,
                'log_job_id':job_b_id,'distinct_reference_map_max_difference_mm_year':max_difference}
            if args.bundle_dir is not None:
                fixture_directory=output/'synthetic-mintpy-reference'
                fixture_directory.parent.mkdir(parents=True,exist_ok=True)
                private_python=args.bundle_dir.resolve(strict=True)/'python'/'python.exe'
                fixture_command=[str(private_python),'-I','-B','-u','-X','utf8',
                    str(args.acceptance_driver.resolve(strict=True)),'--internal-mintpy-fixture',
                    '--bundle-dir',str(args.bundle_dir.resolve(strict=True)),'--queue-root',
                    str(Path(job_a['output_directory']).resolve(strict=True).parent.parent),
                    '--job-id',job_a_id,'--output-dir',str(fixture_directory),
                    '--reference-row','16','--reference-column','16','--reference-date',reference_date]
                fixture_environment=dict(os.environ)
                for key in list(fixture_environment):
                    if key.startswith(('PYTHON','CONDA')) or key in ('VIRTUAL_ENV','PSINSAR_NATIVE_LIBRARY'):
                        fixture_environment.pop(key,None)
                fixture_environment.update(PSINSAR_NATIVE='require',OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
                fixture_process=subprocess.run(fixture_command,cwd=output,env=fixture_environment,
                    stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                    text=True,encoding='utf-8',timeout=180,shell=False,check=False)
                if fixture_process.returncode:
                    raise RuntimeError('Private installed runtime could not prepare the explicit synthetic adapter fixture: '
                        +fixture_process.stderr[-4000:])
                fixture_report=json.loads(fixture_process.stdout.splitlines()[-1])
                reference=json.loads((fixture_directory/'reference.json').read_text(encoding='utf-8'))
                if fixture_report.get('independent_reference') is not False:
                    raise AssertionError('The adapter route fixture must be explicitly marked non-independent.')
                page.wait_for_function(
                    """value => [...document.querySelector('#comparison-candidate').options]
                    .some(option => option.value === value)""",
                    arg=f'{job_a_id}:0',
                    timeout=15000,
                )
                page.locator('#comparison-candidate').select_option(value=f'{job_a_id}:0')
                page.locator('#comparison-reference').select_option(value='external_sbas_reference')
                page.locator('#comparison-sbas-reference-descriptor').fill(json.dumps(reference,ensure_ascii=False))
                page.locator('#submit-comparison').wait_for(state='visible',timeout=10000)
                page.wait_for_function("!document.querySelector('#submit-comparison').disabled",timeout=10000)
                page.locator('#submit-comparison').click()
                comparison_job=None;comparison_deadline=time.monotonic()+120
                while time.monotonic()<comparison_deadline:
                    comparison_jobs=[item for item in page.request.get(details['origin']+'/api/jobs').json()['jobs']
                        if item.get('kind')=='comparison']
                    if comparison_jobs and comparison_jobs[-1].get('state') in ('COMPLETED','FAILED','CANCELLED','INTERRUPTED'):
                        comparison_job=comparison_jobs[-1];break
                    time.sleep(.2)
                if comparison_job is None or comparison_job.get('state')!='COMPLETED':
                    raise RuntimeError('The installed UI comparison did not complete; inspect the retained queue receipt.')
                comparison_card=page.locator('.job').filter(has_text='SBAS_PRODUCT_NUMERICAL/1')
                comparison_card.get_by_role('button',name='Відкрити звіт',exact=True).click()
                page.locator('#comparison-report').filter(has_text='NUMERICAL_PASS').wait_for(timeout=15000)
                comparison_report=json.loads(page.locator('#comparison-report').inner_text())
                if (comparison_report.get('validation_protocol',{}).get('protocol_sha256')
                        !=job_a['validation_protocol_sha256']):
                    raise AssertionError('The installed comparison UI report changed the candidate protocol identity.')
                report['installed_comparison_ui']={'status':'PASSED','candidate_job_id':job_a_id,
                    'comparison_job_id':comparison_job['id'],'decision':comparison_report['decision'],
                    'report_sha256':comparison_report['report_sha256'],
                    'validation_protocol_sha256':comparison_report['validation_protocol']['protocol_sha256'],
                    'fixture_source':'candidate-derived; adapter and UI route smoke only',
                    'independent_reference':False,'scientific_acceptance':False,
                    'private_fixture_sha256':fixture_report['descriptor_sha256']}
            page.screenshot(path=str(output/'desktop-real-result.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            report['mobile_horizontal_overflow']=page.evaluate('document.documentElement.scrollWidth > innerWidth')
            if report['mobile_horizontal_overflow']:raise AssertionError('Mobile layout overflows')
            page.screenshot(path=str(output/'desktop-mobile.png'),full_page=True)
            report['job_state']=job_a['state'];report['job_states']={job['label']:job['state'] for job in jobs}
            report['pipeline_result']=job_a['result']
            report['browser_version']=browser.version
            report['console_page_errors']=errors;report['unexpected_external_requests']=external
            if errors or external:raise AssertionError('Unexpected browser errors or external requests')
            if not external_server:
                with page.expect_response(
                        lambda response: response.url.endswith('/api/shutdown')
                        and response.request.method == 'POST',
                        timeout=15000) as shutdown_info:
                    page.locator('#shutdown').click()
                shutdown_response = shutdown_info.value
                if not shutdown_response.ok:
                    raise RuntimeError(
                        f'Desktop shutdown returned HTTP {shutdown_response.status}'
                    )
                page.locator('#engine-state').filter(
                    has_text='Застосунок завершено'
                ).wait_for(state='attached', timeout=15000)
                report['server_shutdown'] = {
                    'http_status': shutdown_response.status,
                    'ui_acknowledged': True,
                }
            browser.close()
        if process is not None:
            try:
                process.wait(timeout=45)
            except subprocess.TimeoutExpired as exc:
                server_log = (output / 'server.log').read_text(encoding='utf-8', errors='replace')
                raise RuntimeError(
                    'Desktop server did not stop within 45 seconds after acknowledging shutdown; '
                    f'server.log tail: {server_log[-4000:]}'
                ) from exc
            if process.returncode:
                raise RuntimeError(f'Desktop shutdown exited with status {process.returncode}')
        report['status']='PASS'
        if sys.platform=='win32':report['windows_execution']='INSTALLED_BUNDLE_BROWSER_WORKER_PASS' if external_server else 'SOURCE_BROWSER_WORKER_PASS'
        (output/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps({key:report[key] for key in ('status','job_state','job_states','independent_viewer_check','map_summary','pixel_summary','browser_version','mobile_horizontal_overflow')}))
    except BaseException as exc:
        report.update(status='FAILED',error_type=type(exc).__name__,error=str(exc),
            console_page_errors=errors,unexpected_external_requests=external)
        if sys.platform=='win32':report['windows_execution']='FAILED'
        (output/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        raise
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:process.wait(timeout=15)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
        if log is not None:log.close()
        if not external_server:connection.unlink(missing_ok=True)


if __name__=='__main__':main()

#!/usr/bin/env python3
"""Opt-in real local browser/worker smoke; uses an explicitly selected real fixture.

No synthetic production data, no external page requests, no Windows claim.
Outputs are written to a NEW evidence directory, separate from historical QA.
"""
from __future__ import annotations
import argparse,json,os,re,shutil,subprocess,sys,time
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--chromium',type=Path)
    parser.add_argument('--external-connection-file',type=Path,
        help='Exercise an already running local desktop; the caller owns its lifecycle.')
    parser.add_argument('--external-session-file',type=Path,
        help='Use an already bootstrapped local desktop session; the caller owns its lifecycle.')
    args=parser.parse_args()
    if args.external_connection_file is not None and args.external_session_file is not None:
        parser.error('Choose one external connection or session file.')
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
            page.locator('#load-example').click()
            page.locator('#inspect').click()
            page.locator('#input-summary').filter(has_text='36 епох').wait_for(timeout=15000)
            label_a='Fernandina · аудит A'
            label_b='Fernandina · аудит B'
            page.locator('#label').fill(label_a)
            page.locator('#ref-y').fill('16');page.locator('#ref-x').fill('16');page.locator('#coherence').fill('0.3')
            page.locator('#submit').click()
            card_a=page.locator('.job').filter(has_text=label_a)
            card_a.locator('.job-state.COMPLETED').wait_for(timeout=120000)
            card_a.get_by_role('button',name='Відкрити результат',exact=True).click()
            page.locator('#viewer-content').wait_for(state='visible')
            page.locator('#result-subtitle').filter(has_text='32 × 32').wait_for(timeout=15000)
            box=page.locator('#map').bounding_box()
            page.mouse.click(box['x']+box['width']*.62,box['y']+box['height']*.5)
            page.locator('#pixel-summary').filter(has_text='мм/рік').wait_for()
            pixel_summary_a=page.locator('#pixel-summary').inner_text()
            map_summary_a=page.locator('#result-subtitle').inner_text()
            metadata_summary_a=page.locator('#result-metadata').inner_text()
            report['header_summary']=page.locator('#input-summary').inner_text()

            page.locator('#label').fill(label_b)
            page.locator('#ref-y').fill('15');page.locator('#ref-x').fill('15')
            page.locator('#submit').click()
            card_b=page.locator('.job').filter(has_text=label_b)
            card_b.locator('.job-state.COMPLETED').wait_for(timeout=120000)
            jobs=page.request.get(details['origin']+'/api/jobs').json()['jobs']
            job_a=next(job for job in jobs if job['label']==label_a)
            job_b=next(job for job in jobs if job['label']==label_b)
            job_a_id,job_b_id=job_a['id'],job_b['id']
            map_a_response=page.request.get(f"{details['origin']}/api/jobs/{job_a_id}/map")
            map_b_response=page.request.get(f"{details['origin']}/api/jobs/{job_b_id}/map")
            if map_a_response.status!=200 or map_b_response.status!=200:
                raise AssertionError('Both independent job maps must be available')
            values_a=map_a_response.json()['values_mm_year']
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
            box=page.locator('#map').bounding_box()
            page.mouse.click(box['x']+box['width']*.62,box['y']+box['height']*.5)
            page.locator('#pixel-summary').filter(has_text='мм/рік').wait_for()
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
            if not external_server:page.locator('#shutdown').click()
            browser.close()
        if process is not None:
            process.wait(timeout=20)
            if process.returncode:raise RuntimeError('Desktop shutdown was not clean')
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

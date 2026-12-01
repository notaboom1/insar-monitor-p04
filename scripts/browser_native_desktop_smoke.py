#!/usr/bin/env python3
"""Opt-in real local browser/worker smoke; uses an explicitly selected real fixture.

No synthetic production data, no external page requests, no Windows claim.
Outputs are written to a NEW evidence directory, separate from historical QA.
"""
from __future__ import annotations
import argparse,json,os,shutil,subprocess,sys,time
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--chromium',type=Path)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    output=args.output.absolute();output.mkdir(parents=True,exist_ok=False)
    connection=output/'private-connection.json'
    log=(output/'server.log').open('x',encoding='utf-8')
    environment=dict(os.environ,OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1')
    process=subprocess.Popen([sys.executable,'-m','insar_monitor.desktop','--data-directory',str(output/'desktop'),
        '--no-browser','--connection-file',str(connection)],stdout=log,stderr=subprocess.STDOUT,env=environment)
    report={'scope':'real_fixture_local_browser_worker','host_platform':sys.platform,
        'windows_execution':'RUNNING' if sys.platform=='win32' else 'NOT_RUN',
        'scientific_acceptance':False}
    errors=[];external=[]
    try:
        deadline=time.monotonic()+30
        while not connection.exists() and time.monotonic()<deadline:
            if process.poll() is not None:raise RuntimeError('Local server exited; see server.log')
            time.sleep(.05)
        details=json.loads(connection.read_text())
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            executable=str(args.chromium) if args.chromium else shutil.which('chromium')
            browser=playwright.chromium.launch(headless=True,executable_path=executable,args=['--no-sandbox'])
            page=browser.new_page(viewport={'width':1450,'height':1150},device_scale_factor=1)
            page.on('pageerror',lambda error:errors.append(str(error)))
            def route(request):
                if request.request.url.startswith(details['origin']+'/'):
                    request.continue_()
                else:
                    external.append(request.request.url.split('?',1)[0]);request.abort()
            page.route('**/*',route)
            page.goto(details['bootstrap_url'],wait_until='networkidle')
            page.locator('#engine-state').filter(has_text='Рушії готові').wait_for(timeout=15000)
            page.locator('#choose-input').click()
            page.locator('#directory').fill(str(root/'tests/data/native_sbas_fernandina'))
            page.locator('#open-directory').click()
            page.get_by_role('button',name='·  crop.h5',exact=True).click()
            page.locator('#inspect').click()
            page.locator('#input-summary').filter(has_text='36 епох').wait_for(timeout=15000)
            page.locator('#label').fill('Fernandina · фактичні інтерферограми')
            page.locator('#ref-y').fill('16');page.locator('#ref-x').fill('16');page.locator('#coherence').fill('0.3')
            page.locator('#submit').click()
            page.locator('.job-state.COMPLETED').wait_for(timeout=120000)
            page.get_by_role('button',name='Відкрити результат',exact=True).first.click()
            page.locator('#viewer-content').wait_for(state='visible')
            page.wait_for_function("document.getElementById('result-subtitle').textContent.includes('32 × 32')")
            box=page.locator('#map').bounding_box()
            page.mouse.click(box['x']+box['width']*.62,box['y']+box['height']*.5)
            page.locator('#pixel-summary').filter(has_text='мм/рік').wait_for()
            report['pixel_summary']=page.locator('#pixel-summary').inner_text()
            report['map_summary']=page.locator('#result-subtitle').inner_text()
            report['header_summary']=page.locator('#input-summary').inner_text()
            page.screenshot(path=str(output/'desktop-real-result.png'),full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            report['mobile_horizontal_overflow']=page.evaluate('document.documentElement.scrollWidth > innerWidth')
            if report['mobile_horizontal_overflow']:raise AssertionError('Mobile layout overflows')
            page.screenshot(path=str(output/'desktop-mobile.png'),full_page=True)
            response=page.request.get(details['origin']+'/api/jobs')
            jobs=response.json()['jobs'];report['job_state']=jobs[0]['state']
            report['pipeline_result']=jobs[0]['result']
            report['browser_version']=browser.version
            report['console_page_errors']=errors;report['unexpected_external_requests']=external
            if errors or external:raise AssertionError('Unexpected browser errors or external requests')
            page.locator('#shutdown').click()
            browser.close()
        process.wait(timeout=20)
        if process.returncode:raise RuntimeError('Desktop shutdown was not clean')
        report['status']='PASS'
        if sys.platform=='win32':report['windows_execution']='SOURCE_BROWSER_WORKER_PASS'
        (output/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps({key:report[key] for key in ('status','job_state','map_summary','pixel_summary','browser_version','mobile_horizontal_overflow')}))
    except BaseException as exc:
        report.update(status='FAILED',error_type=type(exc).__name__,error=str(exc),
            console_page_errors=errors,unexpected_external_requests=external)
        if sys.platform=='win32':report['windows_execution']='FAILED'
        (output/'browser-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        raise
    finally:
        if process.poll() is None:
            process.terminate()
            try:process.wait(timeout=15)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
        log.close();connection.unlink(missing_ok=True)


if __name__=='__main__':main()

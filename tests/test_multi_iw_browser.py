"""Offline Chromium component tests with real map scripts and Desktop AOI endpoints."""

import json
from pathlib import Path
import os

import pytest

from test_multi_iw import inputs
from test_native_desktop import authenticate, client_for

WEB = Path(__file__).resolve().parents[1] / "src" / "insar_monitor" / "desktop_web"


@pytest.mark.parametrize("lang", ["en", "uk"])
@pytest.mark.parametrize("method", ["sbas", "ps"])
def test_aoi_modal(tmp_path, lang, method):
    playwright = pytest.importorskip("playwright.sync_api")
    data = inputs(tmp_path, method=method)
    spec, area = data["specification"], data["area"]
    errors, submitted = [], []
    simulate_exclusion = [False]
    submission_results = {}
    pending_once = [True]
    fields = {
        "kind": "safe_" + method,
        "swath": "IW1",
        "safe-polarization": "VV",
        "coreg-stage": "",
        "bursts": json.dumps(data["settings"]["IW1"]["bursts"]),
        "pixel-roi": "",
        "dem": "",
        "coregistration": "",
        "esd-residual-tolerance": "",
        "esd-prior": "",
        "qualification-policy": "",
        "auto-precise-orbits": "",
        "asf-stack-aoi": "",
        "guided-pair-parameters": json.dumps(spec["pair_config"]),
        "safe-map-swaths": "[]",
        "timeout": "60",
        "reference-date": "20240101",
        "sbas-connections": "",
        "ps-mode": "standard",
    }
    with client_for(tmp_path) as client, playwright.sync_playwright() as p:
        headers = authenticate(client)
        executable = os.getenv("SARVEX_TEST_CHROMIUM") or p.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("Install Playwright Chromium")
        browser = p.chromium.launch(executable_path=executable, headless=True)
        page = browser.new_page(viewport={"width": 1430, "height": 920})
        page.set_default_timeout(9000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.set_content(
            "<style>[hidden]{display:none!important}*{box-sizing:border-box}</style>"
            + "".join(f'<input id="{name}">' for name in fields)
        )
        page.add_style_tag(path=WEB / "preparation.css")
        page.evaluate(
            """([values,items,lang])=>{
          for (const [id,text] of Object.entries(values))document.getElementById(id).value=text;
          window.sarvexGetAcquisitions=()=>items;
          window.sarvexT=(uk,en)=>lang==='uk'?uk:en;
          window.sarvexProcessingTechnical=true;
        }""",
            [fields, area["acquisitions"], lang],
        )

        def request(path, payload=None):
            if path.startswith('/api/processing/iw-submissions/'):
                if payload is not None:
                    result = request('/api/processing/iw-runs', payload)
                    submission_results['/api/processing/iw-runs/' + result['id']] = result
                    if pending_once[0]:
                        pending_once[0] = False
                        return dict(state='VALIDATING', stage='coverage')
                    return dict(state='COMPLETED', stage='done', batch_id=result['id'])
                return dict(state='COMPLETED', stage='done', batch_id='blocked')
            if payload is None and path in submission_results:
                return submission_results.pop(path)
            if simulate_exclusion[0]:
                if path == '/api/processing/iw-runs' and payload:
                    return dict(id='auto-root', state='ACTIVE', blocked={}, children={},
                        auto_esd={'state': 'WAITING'}, bbox=area['bbox'], created_utc='2024-01-01', merge='INCOMPLETE_IW')
                if path == '/api/processing/iw-runs/auto-root' and payload is None:
                    return dict(id='auto-child', state='COMPLETED', blocked={}, children={}, auto_esd={'state': 'DONE'},
                        esd_exclusions={'reference_date': '20240101', 'dates': ['20240113'],
                                        'reasons': {'20240113': {'IW1': 'ESD_BOUND'}}}, bbox=area['bbox'],
                        created_utc='2024-01-01', merge='SINGLE_IW')
            if path == "/api/processing/initial-dem":
                # Deliberate network failure exercises manual fallback.
                return {"state": "FAILED", "error": {"message": "DEM_NETWORK"}}
            if path == "/api/processing/iw-runs/blocked/esd-check":
                submitted.append(payload)
                return dict(
                    id="blocked",
                    state="BLOCKED",
                    blocked={"AOI": "RECHECKED"},
                    children={},
                    bbox=area["bbox"],
                    created_utc="2024-01-01",
                    merge="JOINT_BLOCKED",
                    joint=True,
                )
            if path == "/api/processing/iw-runs/blocked" and payload is None:
                return dict(id="blocked", state="BLOCKED", blocked={"IW1": "TEST_ONLY"},
                            children={}, bbox=area["bbox"], created_utc="2024-01-01", merge="INCOMPLETE_IW")
            if path == "/api/processing/iw-runs" and payload:
                submitted.append(payload)
                if method == "ps":
                    return dict(id="blocked", state="ACTIVE", blocked={},
                        children={"IW1": {"state": "RUNNING", "progress": {"workflow": {
                            "overall_fraction": 0.5, "overall_exact": True, "total_steps": 4,
                            "completed_steps": 1, "current_step": "coreg",
                            "steps": [{"id": "coreg", "fraction": 0.5}],
                            "operation": "resampling", "operation_fraction": 0.5}}}},
                        bbox=area["bbox"], created_utc="2024-01-01", merge="JOINT_PENDING")
                return {
                    "state": "BLOCKED",
                    "blocked": {"IW1": "TEST_ONLY"},
                    "children": {"AOI": {"state": "FAILED", "needs_esd_check": True}}
                    if payload.get("joint")
                    else {},
                    "id": "blocked",
                    "joint": bool(payload.get("joint")),
                    "scene": "previous",
                    "bbox": payload["area"]["bbox"],
                    "created_utc": "2024-01-01",
                    "merge": "INCOMPLETE_IW",
                }
            response = (
                client.get(path, headers=headers)
                if payload is None
                else client.post(path, headers=headers, json=payload)
            )
            return response.json() if response.status_code == 200 else {"failure": response.text}

        page.expose_function("bridge", request)
        page.evaluate("""()=>{window.api=async (path,body)=>{
          const response=await bridge(path,body??null);
          if(response.failure)throw Error(response.failure);
          if(path.startsWith('/api/processing/iw-submissions/') && body)window.testSubmissions=(window.testSubmissions||0)+1;
          return response;
        }}""")
        app = (WEB / "app.js").read_text(encoding="utf-8")
        helpers = app[app.index("function exactPointId"):app.index("function buildSpec")]
        page.add_script_tag(content="window.$=id=>document.getElementById(id);\n" + helpers)
        for name in ("preparation-map", "multi-iw", "preparation"):
            page.add_script_tag(path=WEB / (name + ".js"))
        page.evaluate("sarvexPreparation.open()")
        assert page.locator("#prep-coregistration").input_value() == "esd"
        page.wait_for_function("document.querySelector('#prep-master').value==='20240101'")
        map_box = page.locator(".prep-view").bounding_box()
        page.get_by_label("Set square centre and size" if lang == "en" else "Задати центр і розмір квадрата").hover()
        page.locator(".prep-coords input").wait_for(state="visible")
        assert page.locator(".prep-view").bounding_box() == map_box
        page.locator(".prep-coords input").fill("6000")
        page.locator(".prep-coords input").press("Enter")
        assert page.locator(".prep-coords button").count() == 0
        page.get_by_label("Add shared map marker" if lang == "en" else "Додати спільну точку карти").hover()
        page.locator(".prep-marker-list").wait_for(state="visible")
        assert page.locator(".prep-view").bounding_box() == map_box
        page.evaluate("""()=>{
          let points=[[18,60]];
          window.sarvexMapGetMarkers=()=>points;
          window.sarvexMapGetMarkerIdentity=()=>({ids:[1]});
          window.sarvexMapRemoveMarker=()=>{points=[];window.dispatchEvent(new Event('sarvex-map-markers-changed'));};
          window.dispatchEvent(new Event('sarvex-map-markers-changed'));
        }""")
        page.locator(".prep-marker-list button").click()
        assert ("No points" if lang == "en" else "Точок немає") in page.locator(".prep-marker-list").inner_text()
        page.get_by_label("Set square centre and size" if lang == "en" else "Задати центр і розмір квадрата").click()
        assert page.locator(".prep-coords").is_visible()
        page.locator(".iw-status").filter(has_text="DEM_NETWORK").wait_for()
        page.locator("[data-action=run-all-iw]").click()
        page.locator(".aoi-progress-dialog[open]").wait_for()
        assert page.locator(".aoi-progress-dialog button").filter(
            has_text="Close" if lang == "en" else "Закрити").count() == 1
        assert ("initial DEM" if lang == "en" else "початковий DEM") in page.locator(".aoi-progress-dialog").inner_text()
        assert not submitted
        page.locator(".aoi-progress-dialog button").first.click()
        text = page.locator(".iw-coverage").inner_text()
        assert "IW1" in text and "IW2" in text and "IW3" in text and "%" in text
        assert page.get_by_label("Processing" if lang == "en" else "Обробка", exact=True).count() == 0
        assert ("Overlap" if lang == "en" else "Перекриття") in text
        page.locator("#prep-dem").fill(spec["dem"])
        page.locator("#prep-dem").blur()
        page.locator(".iw-fields details > summary").filter(has_text="IW2 · VV").wait_for(state="attached")
        # Returning from technical settings restores the automatic workflow.
        page.evaluate("""()=>{
          document.querySelector('#prep-coregistration').value='geometry';
          document.querySelector('#prep-esd-residual-tolerance').value='0';
          document.querySelector('[data-action=joint-iw]').checked=false;
          window.sarvexProcessingTechnical=false;
          document.dispatchEvent(new Event('sarvex-processing-technical'));
        }""")
        assert page.locator("#prep-coregistration").input_value() == "esd"
        assert page.locator("#prep-esd-residual-tolerance").input_value() == "0.01"
        assert page.locator("#prep-coregistration").is_hidden()
        assert page.locator("#prep-esd-residual-tolerance").is_hidden()
        assert page.locator("[data-action=joint-iw]").is_checked()
        assert page.locator("[data-action=joint-iw]").is_hidden()
        assert page.locator(".iw-esd-prior:visible").count() == 0
        page.locator("[data-action=run-all-iw]").click()
        page.locator(".aoi-progress-dialog[open]").wait_for()
        page.locator(".aoi-progress-dialog").filter(has_text=("Checking SAFE outlines" if lang == "en" else "Перевірка контурів SAFE")).wait_for()
        page.locator(".aoi-progress-dialog button").first.click()
        page.locator(".iw-history").filter(has_text="TEST_ONLY").wait_for()
        assert submitted[0]["specification"]["pair_config"]["coregistration"] == "esd"
        assert submitted[0]["specification"]["pair_config"]["esd_prior_mode"] == "auto"
        assert submitted[0]["specification"]["pair_config"]["esd_residual_tolerance_pixels"] == 0.01
        assert submitted[0]["joint"]["reference"] == "auto"
        assert submitted[0]["joint"]["fallback"] is True
        if method == "ps":
            assert submitted[0]["specification"]["ps_execution"]["mode"] == "tiled"
        assert all("esd_prior" not in v for v in submitted[0]["settings"].values())
        submitted.clear()
        page.evaluate("""()=>{window.sarvexProcessingTechnical=true;
          document.dispatchEvent(new Event('sarvex-processing-technical'));}""")
        page.locator("[data-action=joint-iw]").uncheck()
        page.locator("#prep-coregistration").evaluate("""el=>{el.value='geometry';
          el.dispatchEvent(new Event('input',{bubbles:true}));}""")
        if method == "ps":
            page.locator("#prep-coregistration").evaluate("""el=>{el.value='esd';
                el.dispatchEvent(new Event('input',{bubbles:true}));}""")
            # Normal operation uses the automatic estimator without prior entry.
            assert page.locator(".iw-esd-prior:visible").count() == 0
            page.locator("[data-action=run-all-iw]").click()
            page.locator(".aoi-progress-dialog").filter(has_text="Coregistration" if lang == "en" else "Кореєстрація").wait_for()
            assert submitted[0]["specification"]["pair_config"]["esd_prior_mode"] == "auto"
            assert all("esd_prior" not in v for v in submitted[0]["settings"].values())
            page.locator(".aoi-progress-dialog button").first.click()
            page.locator(".iw-history").filter(has_text="TEST_ONLY").wait_for()
            submitted.clear()
            # Explicit priors remain available in the technical panel.
            page.get_by_label("ESD prior estimation" if lang == "en" else "Оцінка ESD prior").select_option("explicit")
            panels = page.locator(".iw-esd-prior")
            assert panels.count() == 2
            page.locator("[data-action=run-all-iw]").click()
            assert ("each selected IW" if lang == "en" else "кожної вибраної IW") in page.locator(".aoi-progress-dialog").inner_text()
            page.locator(".aoi-progress-dialog button").first.click()
            prior = {"schema_version": "isce2-s1-esd-prior/1",
                     "axis": "secondary_azimuth_sampling_row",
                     "source": {"kind": "external_estimator", "method": "synthetic test",
                                "reference": "test fixture", "created_utc": "2024-01-01T00:00:00Z"},
                     "pairs": [{"reference_acquisition_id": "20240101T010101",
                                "secondary_acquisition_id": "20240201T010101",
                                "center_pixels": 0.1, "half_width_pixels": 0.2}]}
            for i in range(2):
                panels.nth(i).locator("summary").click()
                panels.nth(i).locator("textarea").fill(json.dumps(prior))
                panels.nth(i).get_by_role("button", name="Apply prior" if lang == "en" else "Застосувати prior").click()
            panels.first.locator("textarea").fill("{invalid")
            page.locator("[data-action=run-all-iw]").click()
            assert ("each selected IW" if lang == "en" else "кожної вибраної IW") in page.locator(".aoi-progress-dialog").inner_text()
            page.locator(".aoi-progress-dialog button").first.click()
            panels.first.locator("textarea").fill(json.dumps(prior))
            panels.first.get_by_role("button", name="Apply prior" if lang == "en" else "Застосувати prior").click()
            page.get_by_label("ESD residual tolerance, pixels" if lang == "en" else "Допуск залишку ESD, пікселі").fill("0.05")
            assert all(("Prior supplied" if lang == "en" else "Prior додано") in panels.nth(i).inner_text() for i in range(2))
            page.locator("[data-action=run-all-iw]").click()
            page.locator(".aoi-progress-dialog").filter(has_text="Coregistration" if lang == "en" else "Кореєстрація").wait_for()
            assert submitted[0]["specification"]["pair_config"]["coregistration"] == "esd"
            assert submitted[0]["specification"]["pair_config"]["esd_residual_tolerance_pixels"] == 0.05
            assert all(v["esd_prior"] == prior for v in submitted[0]["settings"].values())
            page.locator(".aoi-progress-dialog button").first.click()
            page.locator(".iw-history").filter(has_text="TEST_ONLY").wait_for()
            submitted.clear()
            page.locator("#prep-coregistration").evaluate("""el=>{el.value='geometry';
                el.dispatchEvent(new Event('input',{bubbles:true}));}""")
            page.evaluate("""()=>{window.sarvexProcessingTechnical=false;
              document.dispatchEvent(new Event('sarvex-processing-technical'));}""")
            assert page.locator(".iw-fields [data-iw-technical]").first.is_hidden()
            assert page.locator(".iw-fields").is_hidden()
            assert page.locator("[data-action=joint-iw]").is_checked()
            page.evaluate("""()=>{window.sarvexProcessingTechnical=true;
              document.dispatchEvent(new Event('sarvex-processing-technical'));}""")
            page.locator("[data-action=joint-iw]").uncheck()
            assert page.locator(".iw-fields .iw-reference").first.is_visible()
            assert page.locator(".iw-fields [data-iw-technical] details").first.is_visible()
            page.evaluate("""()=>{window.sarvexProcessingTechnical=false;
              document.dispatchEvent(new Event('sarvex-processing-technical'));}""")
            page.locator("[data-action=run-all-iw]").click()
            page.locator(".aoi-progress-dialog[open]").wait_for()
            page.locator(".aoi-progress-dialog").filter(has_text="Coregistration" if lang == "en" else "Кореєстрація").wait_for()
            progress_text = page.locator(".aoi-progress-dialog").inner_text()
            assert ("Overall progress" if lang == "en" else "Загальний прогрес") in progress_text
            assert ("Coregistration" if lang == "en" else "Кореєстрація") in progress_text
            assert page.locator(".aoi-progress-dialog progress").nth(1).evaluate("(el)=>el.value") == 0.5
            page.locator(".aoi-progress-dialog button").first.click()
            page.locator(".iw-history").filter(has_text="TEST_ONLY").wait_for()
            assert set(submitted[0]["settings"]) == {"IW1", "IW2"}
            assert submitted[0]["settings"] == {"IW1": {}, "IW2": {}}
            assert submitted[0]["specification"]["ps_execution"]["mode"] == "tiled"
            simulate_exclusion[0] = True
            page.locator("#prep-coregistration").evaluate("""el=>{el.value='esd';
                el.dispatchEvent(new Event('input',{bubbles:true}));}""")
            page.locator("[data-action=run-all-iw]").click()
            page.locator(".aoi-progress-dialog button").first.click()
            page.locator('.iw-history').filter(has_text='20240113').wait_for()
            assert 'ESD_BOUND' in page.locator('.iw-history').inner_text()
            browser.close()
            return
        for reference in page.locator(".iw-fields .iw-reference").all():
            for j, value in enumerate(["20", "20", "0"]):
                reference.locator("input").nth(j).fill(value)
            reference.locator("select").select_option("none")
        page.evaluate("window.testSubmissions=0")
        page.locator("[data-action=run-all-iw]").click()
        page.locator(".aoi-progress-dialog[open]").wait_for()
        page.wait_for_function("window.testSubmissions===1")
        page.locator(".aoi-progress-dialog button").first.click()
        page.locator(".iw-history").filter(has_text="TEST_ONLY").wait_for()
        assert set(submitted[0]["settings"]) == {"IW1", "IW2"}
        assert submitted[0]["specification"]["dem"] == spec["dem"]
        assert page.locator("#bursts").input_value() == fields["bursts"]
        page.locator("[data-action=joint-iw]").check()
        assert page.locator(".iw-fields").is_hidden()
        page.locator("[data-action=run-all-iw]").click()
        page.locator(".aoi-progress-dialog[open]").wait_for()
        page.wait_for_function("window.testSubmissions===2")
        page.locator(".aoi-progress-dialog button").first.click()
        page.wait_for_function("document.querySelector('[data-action=run-all-iw]').disabled === false")
        assert submitted[1]["joint"]["reference"] == "auto" and submitted[1]["joint"]["fallback"]
        assert submitted[1]["settings"] == {"IW1": {}, "IW2": {}}
        assert not submitted[1].get("tie_grid_arcsec")
        page.locator(".iw-history [data-action=esd-control]").set_input_files(
            {"name": "вимір.json", "mimeType": "application/json", "buffer": b'{"test":true}'}
        )
        page.locator("[data-action=recheck-esd]").click()
        page.locator(".iw-history").filter(has_text="RECHECKED").wait_for()
        assert submitted[2] == {"scene": "previous", "esd_control": '{"test":true}'}
        page.locator(".iw-shared select").select_option("cell")
        assert page.locator(".iw-shared .iw-reference").is_visible()
        page.locator("[data-action=joint-iw]").uncheck()
        assert page.locator(".iw-fields .iw-reference").nth(1).locator("input").first.input_value() == "20"
        assert page.get_by_label("Processing" if lang == "en" else "Обробка", exact=True).count() == 0
        assert page.locator("[data-action=run-all-iw]").is_visible()
        assert not errors
        browser.close()

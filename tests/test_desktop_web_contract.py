from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_project_creation_placeholders_follow_selected_language():
    workflow = (ROOT / "src" / "insar_monitor" / "desktop_web" / "project-workflow.js").read_text(encoding="utf-8")
    expected_placeholders = {
        "#new-project-name": ("Наприклад, Київ · Sentinel-1", "e.g., Kyiv · Sentinel-1"),
        "#new-project-parent": ("Виберіть папку на цьому комп’ютері", "Choose a folder on this computer"),
        "#map-place-query": ("Місто, адреса або широта,довгота", "Place, address or latitude,longitude"),
        "#asf-stack-relative-orbit": ("Усі", "Any"),
        "#asf-stack-aoi": ("GeoJSON Polygon", "GeoJSON Polygon"),
        "#asf-stack-points": ("24.0312,49.8421", "24.0312,49.8421"),
        "#asf-stack-plan": ("Вставте повний PREPARED_METADATA_ONLY plan JSON", "Paste the complete PREPARED_METADATA_ONLY plan JSON"),
        "#label": ("Назва ділянки або серії", "Area or series name"),
        "#input": ("Виберіть локальний HDF5 / NPZ", "Choose a local HDF5 / NPZ file"),
        "#ref-y": ("Оберіть піксель", "Select a pixel"),
        "#ref-x": ("Оберіть піксель", "Select a pixel"),
        "#coherence": ("Без порога", "No threshold"),
        "#corrections": ("Атмосфера, іоносфера, DEM, припливи або орбіта", "Atmosphere, ionosphere, DEM, tides, or orbit"),
        "#ref-point": ("Оберіть точку за незалежними даними", "Choose a point using independent data"),
        "#dem": ("NPZ або GeoTIFF з datum", "NPZ or GeoTIFF with a datum"),
        "#reference-date": ("Дата з вашого стеку", "Date from your stack"),
    }
    for selector, values in expected_placeholders.items():
        assert f"'{selector}':['{values[0]}','{values[1]}']" in workflow
    assert "for(const [selector,values] of Object.entries(placeholders))document.querySelector(selector).placeholder=values[language==='en'?1:0]" in workflow


def test_desktop_asf_handoff_and_esd_form_contracts():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is required for the offline desktop form contract harness")
    result = subprocess.run(
        [node, str(ROOT / "tests" / "desktop_form_contract.js"),
         str(ROOT / "src" / "insar_monitor" / "desktop_web" / "app.js")],
        cwd=ROOT, capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "desktop form contracts passed" in result.stdout
    html = (ROOT / "src" / "insar_monitor" / "desktop_web" / "index.html").read_text(encoding="utf-8")
    assert 'id="safe-polarization"' in html
    assert 'id="esd-residual-tolerance"' in html
    assert 'id="asf-single-burst-panel"' in html
    assert 'id="asf-burst-preflight"' in html
    assert 'id="asf-burst-confirm"' in html
    assert 'id="inspect-ps"' in html
    assert 'id="ps-guidance"' in html
    assert 'id="safe-guidance"' in html
    assert 'id="sbas-connections"' in html
    app = (ROOT / "src" / "insar_monitor" / "desktop_web" / "app.js").read_text(encoding="utf-8")
    assert "'/api/asf-bursts/preflight'" in app
    assert "'/api/asf-bursts'" in app
    assert "не є повною епохою або стеком" in app
    assert "'/api/asf-stacks/'+jobId+'/guidance?method='" in app
    assert "sarvex-parameter-decisions/2" in app
    assert "sarvex-user-guidance/1.0.0" in app


def test_sarvex_project_workspace_contract():
    web = ROOT / "src" / "insar_monitor" / "desktop_web"
    index = (web / "index.html").read_text(encoding="utf-8")
    workflow = (web / "project-workflow.js").read_text(encoding="utf-8")
    workspace = (web / "workspace.js").read_text(encoding="utf-8")

    for text in ("Проєкти", "Створити проєкт", "Відкрити проєкт"):
        assert text in index
    assert "Проєкт відкрито." in workflow
    assert '/assets/workspace.css' in index
    assert '/assets/workspace.js' in index
    layout_css = (web / "workspace.css").read_text(encoding="utf-8")
    assert "overflow: auto;" in layout_css
    assert "flex: 1 0 clamp(330px" in layout_css
    assert ".asf-stack-panel > :not(.discovery-grid) { flex-shrink: 0; }" in layout_css
    for stage in ("data", "method", "processing", "results"):
        assert f'data-project-stage="{stage}"' in index
    for splitter in ("workspace-stage-splitter", "workspace-data-splitter",
                     "workspace-right-splitter", "workspace-bottom-splitter"):
        assert f'id="{splitter}"' in index
    assert 'id="results-bottom-panel"' in index
    for pane in ("table", "quality", "log", "artifacts", "reports", "fusion"):
        assert f'data-results-pane="{pane}"' in index
        assert f'data-results-pane-body="{pane}"' in index
    assert 'storageKey = id => `sarvex-workspace-v1:' in workspace
    assert 'window.addEventListener(\'sarvex-stage-change\'' in workspace
    for splitter, kind in (("workspace-stage-splitter", "stage"),
                           ("workspace-data-splitter", "data"),
                           ("workspace-right-splitter", "inspector"),
                           ("workspace-bottom-splitter", "bottom")):
        tag = index[index.index(f'id="{splitter}"'):].split(">", 1)[0]
        assert f'data-resize="{kind}"' in tag
    assert 'moveResultsPanels();' in workspace

"""Repository-handoff checks; no live ASF calls and no radar simulation."""
from __future__ import annotations

import ast
import importlib
import json
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def placeholder_paths() -> list[Path]:
    # Match the actual module marker, not e.g. FULL_PIPELINE_IMPLEMENTED=False.
    # Keep this definition aligned with scripts/check_project.py.
    result = []
    for path in (ROOT / 'src' / 'insar_monitor').rglob('*.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        if any(isinstance(node, ast.Assign)
               and any(isinstance(target, ast.Name) and target.id == 'IMPLEMENTED'
                       for target in node.targets)
               and isinstance(node.value, ast.Constant) and node.value.value is False
               for node in tree.body):
            result.append(path)
    return sorted(result)


@pytest.mark.parametrize('path', placeholder_paths(), ids=lambda p: str(p.relative_to(ROOT / 'src')))
def test_todo_modules_are_honest_importable_placeholders(path: Path):
    tree = ast.parse(path.read_text(encoding='utf-8'))
    assert 'TODO' in (ast.get_docstring(tree) or '')
    # No import, function, class, hidden worker startup, or network operation in a placeholder.
    assert all(isinstance(n, (ast.Expr, ast.Assign)) for n in tree.body)
    parts = list(path.relative_to(ROOT / 'src').with_suffix('').parts)
    if parts[-1] == '__init__':
        parts.pop()
    module = importlib.import_module('.'.join(parts))
    assert module.IMPLEMENTED is False
    if path.name != '__init__.py':
        assert module.TODO_ID in (ROOT / 'TODO.md').read_text(encoding='utf-8')


def test_dependencies_and_versions_preserve_application_contract():
    from insar_monitor import __version__
    from insar_monitor.api import app
    doc = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
    assert doc['project']['version'] == __version__ == app.version
    assert doc['project']['scripts']['insar-monitor'] == 'insar_monitor.cli:main'
    dev = (ROOT / 'requirements-dev.txt').read_text(encoding='utf-8')
    assert '-e .[test,geodesy,io,browser,diagnostics,embedded]' in dev
    assert set(doc['project']['optional-dependencies']['diagnostics']) == {
        'requests==2.32.5', 'asf-search==10.2.0',
        'tifffile==2026.5.15', 'defusedxml==0.7.1'}
    assert doc['project']['optional-dependencies']['browser'] == ['playwright==1.63.0']
    assert (ROOT / 'requirements-runtime.lock').is_file()
    assert (ROOT / 'requirements-io.lock').is_file()


def test_ui_and_processing_boundary_unchanged():
    from insar_monitor.api import app
    with TestClient(app) as client:
        assert client.get('/health').json()['end_to_end_insar_available'] is False
        assert client.get('/ui/').status_code == 200
        assert client.get('/ui/app.js').status_code == 200
        assert client.get('/ui/style.css').status_code == 200
        assert client.post('/v1/processing/runs', json={}).status_code == 422  # route is active; missing stack_path is a schema error
        assert client.get('/v1/projects').status_code == 404  # Not fake registered infrastructure.


def test_frontend_scaffold_has_no_ready_looking_runtime():
    package = json.loads((ROOT / 'frontend/package.json').read_text(encoding='utf-8'))
    assert package['private'] is True
    assert not package.get('dependencies')
    assert 'process.exit(1)' in package['scripts']['dev']
    for path in (ROOT / 'frontend/src').rglob('*.ts*'):
        text = path.read_text(encoding='utf-8')
        assert 'NOT IMPLEMENTED' in text
        assert 'export {};' in text


def test_import_entry_points_outside_cwd_without_network(tmp_path: Path):
    code = (
        'import sys; '
        f'sys.path.insert(0, {str(ROOT / "src")!r}); '
        'import insar_monitor.api; '
        'import insar_monitor.cli; '
        'import insar_monitor.processing.isce2 as p; '
        'assert p.IMPLEMENTED is True; '
        'assert p.TODO_ID == "P1.3"; '
        'assert insar_monitor.api.app.version == "0.3.0"'
    )
    process = subprocess.run([sys.executable, '-c', code], cwd=tmp_path,
                             capture_output=True, text=True, timeout=30)
    assert process.returncode == 0, process.stderr


def test_first_prompt_limits_scope_to_metadata_without_credentials():
    text = (ROOT / 'CODEX_START_PROMPT.txt').read_text(encoding='utf-8')
    assert 'P0.1' in text and 'P0.2' in text
    assert 'Не завантажуй SLC/burst' in text
    assert 'AGENTS.md' in text


def test_artifact_helpers_do_not_claim_completed_registry():
    from insar_monitor import artifact_helpers, artifacts
    assert artifacts.IMPLEMENTED is False
    assert artifacts.TODO_ID == "P2.1"
    assert artifact_helpers.IMPLEMENTED is True
    assert all(callable(getattr(artifact_helpers, name)) for name in
               ("protect_output", "new_json", "validate_dimap", "stage_key"))


def test_quality_ledger_does_not_claim_complete_geodetic_quality_product():
    from insar_monitor import quality, quality_ledger
    assert quality.IMPLEMENTED is True
    assert quality.FULL_PIPELINE_IMPLEMENTED is False
    assert callable(quality.load_and_assess_quality)
    assert quality.TODO_ID == "P2.2"
    assert quality_ledger.IMPLEMENTED is True
    assert callable(quality_ledger.assess_ledger)

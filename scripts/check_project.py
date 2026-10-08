"""Offline repository consistency check. No external catalogue or payload requests.

Run from any directory with the development extras installed. The report is written
only to an explicit --report path; source files and historical evidence are not changed.
"""
from __future__ import annotations

import argparse
import ast
import importlib
import importlib.metadata
import json
import re
import sys
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
IGNORED_PARTS = {'__pycache__', '.venv', 'build', '.git', '.pytest_cache'}
REQUIRED_DOCUMENTS = (
    'README.md', 'AGENTS.md', 'TODO.md', 'CODEX_START_PROMPT.txt',
    'FILES.md', 'PROJECT_TREE.txt', 'HANDOFF_MANIFEST.json',
    'docs/ARCHITECTURE_APPROVED_UK.md', 'docs/ARCHITECTURE_UK.md',
    'docs/IMPLEMENTATION_STATUS.md', 'docs/CODEX_HANDOFF_UK.md',
    'docs/HANDOFF_VALIDATION_UK.md', 'docs/ADR_0002_SINGLE_BURST_ZIP.md',
)


def module_name(path: Path, root: Path) -> str:
    parts = list(path.relative_to(root / 'src').with_suffix('').parts)
    if parts[-1] == '__init__':
        parts.pop()
    return '.'.join(parts)


def run_checks(root: Path = ROOT) -> dict[str, Any]:
    root = root.resolve()
    errors: list[str] = []
    checks: dict[str, Any] = {}
    for relative in REQUIRED_DOCUMENTS:
        if not (root / relative).is_file():
            errors.append(f'Missing handoff document: {relative}')
    checks['documents_checked'] = len(REQUIRED_DOCUMENTS)

    pyproject = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    project = pyproject['project']
    pins = list(project['dependencies'])
    for extra in ('test', 'io', 'geodesy'):
        pins.extend(project['optional-dependencies'][extra])
    dependency_versions: dict[str, str] = {}
    for requirement in sorted(set(pins)):
        match = re.fullmatch(r'([A-Za-z0-9_-]+)==([^;\s]+)', requirement)
        if not match:
            errors.append(f'Checker needs an explicit review of non-exact requirement: {requirement}')
            continue
        name, expected = match.groups()
        try:
            actual = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            actual = 'MISSING'
        dependency_versions[name] = actual
        if actual != expected:
            errors.append(f'Dependency {name}: installed {actual}, expected {expected}')
    checks['declared_dependency_versions'] = dependency_versions

    source_files = sorted((root / 'src' / 'insar_monitor').rglob('*.py'))
    auxiliary_files = sorted((root / 'tests').rglob('*.py')) + sorted((root / 'scripts').glob('*.py'))
    compiled = 0
    placeholder_modules: set[str] = set()
    source_trees: dict[Path, ast.Module] = {}
    for path in source_files + auxiliary_files:
        if any(part in IGNORED_PARTS for part in path.parts):
            continue
        try:
            text = path.read_text(encoding='utf-8')
            compile(text, str(path), 'exec', dont_inherit=True)
            tree = ast.parse(text, filename=str(path))
            if path in source_files:
                source_trees[path] = tree
                if any(isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == 'IMPLEMENTED' for t in node.targets)
                       and isinstance(node.value, ast.Constant) and node.value.value is False
                       for node in tree.body):
                    placeholder_modules.add(module_name(path, root))
                    if not ast.get_docstring(tree) or 'TODO' not in ast.get_docstring(tree):
                        errors.append(f'TODO module has no clear TODO docstring: {path.relative_to(root)}')
                    if any(not isinstance(n, (ast.Expr, ast.Assign)) for n in tree.body):
                        errors.append(f'TODO-only module contains executable definitions/imports: {path.relative_to(root)}')
            compiled += 1
        except (SyntaxError, UnicodeError, OSError) as exc:
            errors.append(f'Python syntax/read error in {path.relative_to(root)}: {exc}')
    checks['python_files_compiled'] = compiled
    checks['todo_python_modules'] = sorted(placeholder_modules)

    # Resolve every relative import against a real source module or package.
    for path, tree in source_trees.items():
        name = module_name(path, root)
        package = name if path.name == '__init__.py' else name.rpartition('.')[0]
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or not node.level:
                continue
            relative_name = '.' * node.level + (node.module or '')
            try:
                target_name = importlib.util.resolve_name(relative_name, package)
            except (ValueError, ImportError) as exc:
                errors.append(f'Invalid relative import in {name}: {exc}')
                continue
            target = root / 'src' / Path(*target_name.split('.'))
            if not target.with_suffix('.py').is_file() and not (target / '__init__.py').is_file():
                errors.append(f'Missing relative module: {name} -> {target_name}')
            if name not in placeholder_modules and target_name in placeholder_modules:
                errors.append(f'Runtime unexpectedly imports TODO module: {name} -> {target_name}')

    sys.path.insert(0, str(root / 'src'))
    imported: list[str] = []
    try:
        for path in source_files:
            name = module_name(path, root)
            try:
                module = importlib.import_module(name)
                origin = Path(module.__file__).resolve()
                if not origin.is_relative_to(root / 'src'):
                    errors.append(f'Import shadowed by another installation: {name}: {origin}')
                imported.append(name)
            except Exception as exc:
                errors.append(f'Import failed: {name}: {type(exc).__name__}: {exc}')
        if 'insar_monitor' in imported:
            from insar_monitor import __version__
            if __version__ != project['version']:
                errors.append('Package __version__ and pyproject version do not agree')
        if 'insar_monitor.config' in imported and 'insar_monitor.download_config' in imported:
            from insar_monitor.config import load_settings
            from insar_monitor.download_config import load_download_settings
            config = root / 'config.example.toml'
            checks['example_config_valid'] = bool(load_settings(config) and load_download_settings(config))
        if 'insar_monitor.api' in imported:
            from insar_monitor.api import app
            checks['api_schema_version'] = app.version
            checks['api_routes'] = sorted(r.path for r in app.routes)
            if app.version != project['version']:
                errors.append('API version and pyproject version do not agree')
        entry = project['scripts']['insar-monitor']
        entry_module, entry_name = entry.split(':', 1)
        if not callable(getattr(importlib.import_module(entry_module), entry_name)):
            errors.append('CLI entry point is not callable')
    except Exception as exc:
        errors.append(f'Configuration/entry point check failed: {type(exc).__name__}: {exc}')
    finally:
        sys.path.pop(0)
    checks['runtime_modules_imported'] = imported

    web_root = root / 'src' / 'insar_monitor' / 'web'
    html = (web_root / 'index.html').read_text(encoding='utf-8')
    for asset in re.findall(r'(?:src|href)=[\"\']([^\"\']+)[\"\']', html):
        if asset.startswith('/ui/'):
            if not (web_root / asset.removeprefix('/ui/')).is_file():
                errors.append(f'Missing UI asset: {asset}')
    checks['web_assets_present'] = all((web_root / name).is_file()
                                      for name in ('index.html', 'app.js', 'style.css'))
    try:
        from insar_monitor.models import SearchRequest
        for path in sorted((root / 'examples').glob('*.json')):
            SearchRequest.model_validate_json(path.read_text(encoding='utf-8'))
        checks['example_requests_valid'] = True
    except Exception as exc:
        errors.append(f'Invalid example request: {exc}')

    manifest_file = root / 'HANDOFF_MANIFEST.json'
    if manifest_file.exists():
        try:
            manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
            for entry in manifest['files']:
                path = Path(entry['path'])
                if path.is_absolute() or '..' in path.parts or not (root / path).is_file():
                    errors.append(f'Missing/invalid manifest path: {path}')
            checks['manifest_paths_checked'] = len(manifest['files'])
        except (KeyError, ValueError, TypeError) as exc:
            errors.append(f'Invalid handoff manifest: {exc}')
    return {
        'status': 'PASSED' if not errors else 'FAILED',
        'scope': 'OFFLINE_REPOSITORY_CONSISTENCY_NOT_LIVE_OR_SCIENTIFIC_VALIDATION',
        'python': sys.version.split()[0],
        'checks': checks,
        'errors': errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, help='Optional JSON output, e.g. work/project-check.json')
    args = parser.parse_args()
    result = run_checks()
    encoded = json.dumps(result, indent=2, ensure_ascii=False) + '\n'
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(encoded, encoding='utf-8')
    print(encoded, end='')
    raise SystemExit(0 if result['status'] == 'PASSED' else 1)


if __name__ == '__main__':
    main()

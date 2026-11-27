# Покриття рев’ю: усі 328 файлів архіву

Кожний original file має SHA256 у evidence/source_inventory.json і метод перевірки нижче. «Inventory» не означає повний ручний аналіз семантики. AST не запускає code і не доводить коректність імпортів dynamic helpers. «Suite execution» не означає, що всі branches файла виконані; див. coverage/JUnit. Native engines, відсутні external work files і Windows live paths не вважати перевіреними.

Python: 185 файлів, 20793 file lines. Поглиблений ручний аналіз позначений окремо для критичних runtime/script files. No formal verification claim. Докладні висновки й exact excerpts у AUDIT_UK.md/SOURCE_EXCERPTS.md.

| Файл | Lines | Метод | Findings |
|---|---:|---|---|
| `.dockerignore` | 25 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `.editorconfig` | 11 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `.gitattributes` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `.github/workflows/p04-validation.yml` | 62 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний config/path/dependency review | D23 |
| `.gitignore` | 39 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний config/path/dependency review | D10 |
| `AGENTS.md` | 115 | Inventory, bytes/SHA256; перевірка ролі в пакеті; прочитаний контекст/межі/архітектура | - |
| `CHANGELOG.md` | 25 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `CODEX_START_PROMPT.txt` | 17 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `FILES.md` | 207 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `HANDOFF_CHECKSUMS.sha256` | 195 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `HANDOFF_MANIFEST.json` | 1210 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `IMPLEMENTATION_STATUS.md` | 161 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `PROJECT_TREE.txt` | 229 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `README.md` | 323 | Inventory, bytes/SHA256; перевірка ролі в пакеті; прочитаний контекст/межі/архітектура | D09 |
| `START_WINDOWS_UK.md` | 59 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `TODO.md` | 1800 | Inventory, bytes/SHA256; перевірка ролі в пакеті; прочитаний контекст/межі/архітектура | - |
| `browser_smoke.py` | 77 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `config.example.toml` | 30 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `deploy/Dockerfile` | 12 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний config/path/dependency review | - |
| `deploy/README.md` | 20 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `dist/insar_monitor-0.3.0-py3-none-any.whl` | - | Inventory, bytes/SHA256; перевірка ролі в пакеті; ZIP/package manifest і побайтове source comparison | - |
| `docs/ADR_0002_SINGLE_BURST_ZIP.md` | 36 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/ARCHITECTURE_APPROVED_UK.md` | 461 | Inventory, bytes/SHA256; перевірка ролі в пакеті; прочитаний контекст/межі/архітектура | - |
| `docs/ARCHITECTURE_UK.md` | 386 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/AUDIT_M0_1_UK.md` | 58 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/CDSE_ORBIT_PAIR_VALIDATION_20261008_UK.md` | 27 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/CODEX_HANDOFF_UK.md` | 50 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/CURRENT_CAPABILITIES_UK.md` | 126 | Inventory, bytes/SHA256; перевірка ролі в пакеті; прочитаний контекст/межі/архітектура | - |
| `docs/DATA_PIPELINE.md` | 63 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/GPT_PRO_REVIEW_SCOPE_UK.md` | 17 | Inventory, bytes/SHA256; перевірка ролі в пакеті; прочитаний контекст/межі/архітектура | - |
| `docs/HANDOFF_VALIDATION_UK.md` | 71 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/IMPLEMENTATION_STATUS.md` | 2186 | Inventory, bytes/SHA256; перевірка ролі в пакеті; прочитаний контекст/межі/архітектура | - |
| `docs/ORIGINAL_REQUIREMENTS_UK.txt` | 530 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/P0_VALIDATION_20261007_UK.md` | 140 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/P0_VALIDATION_20261008_UK.md` | 60 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/P1.2_PREPROCESSING_CONTRACT_UK.md` | 124 | Inventory, bytes/SHA256; перевірка ролі в пакеті; прочитаний контекст/межі/архітектура | - |
| `docs/P11_ENGINEERING_CLOSEOUT_20261013.md` | 55 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/P11_EXTERNAL_CASE_STUDIES_20261014.md` | 132 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/P11_SAME_PLATFORM_CONTROL_20261011.md` | 415 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/P11_SCIENTIFIC_DECISION_20261013.md` | 128 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/POLISH_GEODETIC_VALIDATION_PLAN_UK.md` | 52 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/QUICKSTART_UK.md` | 121 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/README_M01.md` | 99 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/README_M02.md` | 153 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/RUNBOOK_UK.md` | 392 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/SOURCES.md` | 40 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/VALIDATION.md` | 246 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/VALIDATION_M01.md` | 102 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `docs/WINDOWS_ISCE2_SETUP_UK.md` | 56 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `examples/fairbanks_request.json` | 35 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `examples/search_request.json` | 12 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `frontend/README.md` | 15 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `frontend/package.json` | 10 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `frontend/src/App.tsx` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `frontend/src/api.ts` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `frontend/src/components/AoiEditor.tsx` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `frontend/src/components/CatalogueView.tsx` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `frontend/src/components/ResultsMap.tsx` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `frontend/src/components/RunReview.tsx` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `frontend/src/components/TimeSeriesView.tsx` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті; межі TODO frontend, не запущений React app | - |
| `migrations/README.md` | 10 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `pyproject.toml` | 36 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний config/path/dependency review | D09, D23 |
| `reports/README.md` | 9 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/environment.json` | 33 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/baseline_pytest.txt` | 5 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/baseline_pytest.xml` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/frontend_placeholder.txt` | 7 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/installed_cli_help.txt` | 33 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/installed_smoke.json` | 71 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/installed_smoke_stderr.txt` | 6 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/javascript_syntax.txt` | 3 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/preservation.json` | 134 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/project_check.json` | 135 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/pytest.txt` | 6 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/pytest.xml` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/source_inventory.json` | 126 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/wheel_build.txt` | 9 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/handoff/wheel_install.txt` | 4 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m01_package_manifest_sha256.json` | 79 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/after_wiring.txt` | 4 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/baseline.txt` | 4 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/changes_from_m01.json` | 137 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/changes_from_m01.patch` | 3149 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/coverage.json` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/installed_cli_help.txt` | 33 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/installed_wheel_smoke.json` | 8 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/integration_first.txt` | 2 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/live_01/catalogue_runs/6077ffc53a0c4d7497be68155db2582c/manifest.json` | 31 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/live_01/catalogue_runs/6077ffc53a0c4d7497be68155db2582c/request.json` | 49 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/live_01/doctor.json` | 33 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/live_01/validation.json` | 25 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/live_check_exit_code.txt` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/live_check_stderr.txt` | 3 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/live_check_stdout.txt` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/new_tests_first.txt` | 2 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/pytest.txt` | 36 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/pytest.xml` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/summary.json` | 83 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/unchanged_modules.json` | 17 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/wheel_build.txt` | 110 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m02/wheel_install.txt` | 4 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m0_baseline/environment.json` | 24 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m0_baseline/package_manifest_sha256.json` | 32 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m0_baseline/pytest.txt` | 2 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/m0_baseline/pytest.xml` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/package_manifest_sha256.json` | 474 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/pytest.txt` | 30 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/pytest.xml` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/archived_metadata_validation.json` | 63 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/browser_server.log` | 10 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/browser_smoke.json` | 9 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/coverage.json` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/javascript_syntax.txt` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/live_exit_code.txt` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/live_pytest.txt` | 144 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/live_pytest.xml` | 131 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/live_runs/3226623ed7d34e5d834c7326bf13c870/manifest.json` | 31 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/live_runs/3226623ed7d34e5d834c7326bf13c870/request.json` | 49 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/live_runs/732fa5a7dbee492886678aeffb526d72/manifest.json` | 31 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/live_runs/732fa5a7dbee492886678aeffb526d72/request.json` | 49 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/pytest.txt` | 30 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/pytest.xml` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/wheel_build.txt` | 10 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/wheel_install.txt` | 4 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/wheel_installed_smoke.json` | 13 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `reports/qa/wheel_manifest.json` | 5 | Inventory, bytes/SHA256; перевірка ролі в пакеті; історичний evidence, не нове виконання | - |
| `requirements-dev.txt` | 6 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний config/path/dependency review | - |
| `requirements-io.lock` | 4 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний config/path/dependency review | - |
| `requirements-runtime.lock` | 21 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний config/path/dependency review | - |
| `scripts/Enable-IsceWsl1.ps1` | 29 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `scripts/Enable-IsceWslPrerequisites.ps1` | 26 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `scripts/acquire_authorized_layout_bursts.py` | 282 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/acquire_p11_xml_and_orbits_20261012.py` | 311 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/acquire_remaining_p11_burst_xml_20261012.py` | 98 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/assemble_calern_three_burst_control.py` | 51 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/assemble_p11_all_january_epochs_20261012.py` | 191 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/audit_calern_direct_esd_blocks.py` | 68 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/audit_calern_metadata_impact.py` | 61 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/audit_calern_phase_residual_closeout.py` | 68 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/audit_calern_three_burst_esd.py` | 86 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/audit_direct_snap_esd_blocks.py` | 67 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/audit_parent_burst_metadata.py` | 81 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/audit_phase_orbit_interpolation.py` | 96 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/audit_same_platform_esd_control.py` | 71 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/audit_same_platform_geometric_phase.py` | 90 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/audit_same_platform_overlap_phase.py` | 47 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/browser_smoke.py` | 77 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/check_bounded_third_epoch.py` | 107 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/check_bounded_xml_resume.py` | 102 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D03 |
| `scripts/check_calern_canonical_provider_phase.py` | 61 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/check_calern_complex_phase.py` | 62 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/check_calern_gnss_reference.py` | 33 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D21 |
| `scripts/check_calern_height_geometry.py` | 61 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D20 |
| `scripts/check_calern_matched_residual_registration.py` | 133 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/check_calern_phase_reference_budget.py` | 64 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D20, D21 |
| `scripts/check_calern_provider_deramp.py` | 51 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | D10 |
| `scripts/check_calern_residual_registration.py` | 125 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/check_calern_three_burst_amplitude.py` | 44 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/check_calern_troposphere.py` | 51 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D21 |
| `scripts/check_common_ground_radar_mapping.py` | 74 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D10 |
| `scripts/check_isce2_runtime.py` | 68 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/check_observed_amplitude_correspondence.py` | 186 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/check_p11_closeout.py` | 306 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | G02 |
| `scripts/check_pilot_aoi_ground_mapping.py` | 89 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/check_project.py` | 203 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/check_within_epoch_common_ground.py` | 63 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/compare_calern_provider_phase.py` | 72 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/compare_fm_alignment_control.py` | 83 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/compare_fm_control_interferogram_overlap.py` | 59 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/compare_parent_slc_bursts.py` | 1052 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D03, D22 |
| `scripts/compare_phase_orbit_controls.py` | 58 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/compare_same_platform_esd_estimators.py` | 48 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/continue_same_platform_snap_control.py` | 44 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D02 |
| `scripts/diagnose_p11_within_epoch_burst_overlap.py` | 215 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/estimate_p11_january_aoi_support.py` | 74 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/fetch_ign_paris_controls.py` | 70 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/fetch_ign_paris_selected_fiches.py` | 48 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/fetch_selected_precise_orbits.py` | 143 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/fetch_snap_bridge.py` | 54 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/fetch_third_epoch_orbit.py` | 65 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/inspect_cdse_paris_pair_metadata.py` | 50 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/isolate_calern_phase_metadata.py` | 83 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/p11_metadata_preflight_20261012.py` | 207 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | D03 |
| `scripts/prepare_same_platform_geometry.py` | 43 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/probe_parent_slc_archives.py` | 278 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/probe_parent_slc_ranges_windows.ps1` | 26 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `scripts/read_p11_january_safe_valid_windows_isce2.py` | 139 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/read_p11_january_safes_isce2.py` | 102 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/reconcile_p11_burst_xml_inputs_20261012.py` | 101 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/run_calern_direct_esd_blocks.py` | 182 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/run_calern_matched_geometry_control.py` | 50 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/run_calern_three_burst_esd_blocks.py` | 182 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/run_calern_three_burst_esd_control.py` | 82 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D02, D11, D12 |
| `scripts/run_direct_snap_esd_blocks.py` | 181 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/run_local2safe_offline.py` | 59 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/run_official_orbit_geometry_diagnostic.py` | 44 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D10 |
| `scripts/run_same_platform_esd_control.py` | 53 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/run_same_platform_geometric_phase.py` | 76 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D02 |
| `scripts/run_same_platform_snap_control.py` | 183 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/run_workspace_pytest.py` | 52 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/safe_manifest_paths.py` | 52 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/start_windows.cmd` | 3 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `scripts/start_windows.ps1` | 50 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `scripts/summarize_amplitude_correspondence.py` | 37 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D27 |
| `scripts/summarize_same_platform_snap_control.py` | 51 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/validate_archived_metadata.py` | 66 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `scripts/validate_multiburst_pair_windows.ps1` | 69 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний config/path/dependency review | D26 |
| `scripts/verify_controlled_pair_offline.py` | 54 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D10 |
| `scripts/verify_controlled_pair_samples.py` | 36 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `scripts/verify_local_pair_cache.py` | 82 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `src/insar_monitor/__init__.py` | 2 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `src/insar_monitor/acquire.py` | 33 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/amplitude_diagnostics.py` | 64 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D25 |
| `src/insar_monitor/aoi.py` | 134 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/api.py` | 84 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/artifacts.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G01 |
| `src/insar_monitor/burst_assets.py` | 144 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D13 |
| `src/insar_monitor/catalogue.py` | 227 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/cli.py` | 404 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D01 |
| `src/insar_monitor/config.py` | 47 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/controlled_pair.py` | 108 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D09 |
| `src/insar_monitor/controls.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G04 |
| `src/insar_monitor/deburst_diagnostics.py` | 154 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D19 |
| `src/insar_monitor/diagnostics.py` | 125 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/download_config.py` | 40 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/esd_block_diagnostics.py` | 70 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/execution.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G01 |
| `src/insar_monitor/forecasting/__init__.py` | 6 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | - |
| `src/insar_monitor/forecasting/evaluation.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G06 |
| `src/insar_monitor/forecasting/models.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів; TODO boundary перевірено, не runtime capability | G06 |
| `src/insar_monitor/geodesy/__init__.py` | 6 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | - |
| `src/insar_monitor/geodesy/collocation.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G04 |
| `src/insar_monitor/geodesy/datum.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G04 |
| `src/insar_monitor/geodesy/hotspots.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | - |
| `src/insar_monitor/geodesy/reference_validation.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G04 |
| `src/insar_monitor/geometry.py` | 108 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/http_source.py` | 130 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D17 |
| `src/insar_monitor/ingestion.py` | 170 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/logging_setup.py` | 26 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/models.py` | 157 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/multiburst.py` | 345 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D07 |
| `src/insar_monitor/multiburst_runner.py` | 363 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D11, D12 |
| `src/insar_monitor/network.py` | 43 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/pair_review.py` | 174 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D24 |
| `src/insar_monitor/phase_diagnostics.py` | 74 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D18 |
| `src/insar_monitor/planning.py` | 82 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D04 |
| `src/insar_monitor/processing/__init__.py` | 6 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | - |
| `src/insar_monitor/processing/auto.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G06 |
| `src/insar_monitor/processing/isce2.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G03 |
| `src/insar_monitor/processing/mintpy.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G03 |
| `src/insar_monitor/processing/preprocessing.py` | 434 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D05, D06, D24 |
| `src/insar_monitor/processing/ps.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G03 |
| `src/insar_monitor/processing/sbas.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G03 |
| `src/insar_monitor/processing/stamps.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G03 |
| `src/insar_monitor/projects.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G05 |
| `src/insar_monitor/provenance.py` | 94 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D01, D08 |
| `src/insar_monitor/providers/__init__.py` | 10 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects | - |
| `src/insar_monitor/providers/cdse.py` | 567 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D14, D15, D16 |
| `src/insar_monitor/publication.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G05 |
| `src/insar_monitor/quality.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G02 |
| `src/insar_monitor/raster_diagnostics.py` | 227 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/raster_support.py` | 53 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D06 |
| `src/insar_monitor/reference.py` | 213 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/replay.py` | 49 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/safe_support.py` | 190 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/safe_validation.py` | 607 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/sample_equality.py` | 312 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/snap_diagnostics.py` | 121 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/stacks.py` | 117 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/storage/__init__.py` | 6 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | - |
| `src/insar_monitor/storage/object_store.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G05 |
| `src/insar_monitor/storage/postgres.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G05 |
| `src/insar_monitor/storage/timeseries.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G05 |
| `src/insar_monitor/subset.py` | 105 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | D04 |
| `src/insar_monitor/transfer.py` | 640 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; поглиблений ручний review коду/контрактів | - |
| `src/insar_monitor/web/app.js` | 74 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний flow review і Node syntax check | D28 |
| `src/insar_monitor/web/diagnostic_report.js` | 103 | Inventory, bytes/SHA256; перевірка ролі в пакеті; ручний flow review і Node syntax check | - |
| `src/insar_monitor/web/index.html` | 29 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `src/insar_monitor/web/style.css` | 1 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `src/insar_monitor/workers/__init__.py` | 6 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | - |
| `src/insar_monitor/workers/forecast.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | - |
| `src/insar_monitor/workers/geodesy.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | - |
| `src/insar_monitor/workers/sar.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G01 |
| `src/insar_monitor/workers/scheduler.py` | 13 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; TODO boundary перевірено, не runtime capability | G01 |
| `tests/conftest.py` | 42 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/fixtures/asf/LICENSE.txt` | 29 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `tests/fixtures/asf/PROVENANCE.json` | 32 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `tests/fixtures/asf/burst_20180815.json` | 74 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `tests/fixtures/asf/slc_fairbanks_2021.json` | 149 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `tests/js/test_diagnostic_report.cjs` | 24 | Inventory, bytes/SHA256; перевірка ролі в пакеті | - |
| `tests/m02_helpers.py` | 101 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_amplitude_diagnostics.py` | 80 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_aoi.py` | 42 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_burst_assets.py` | 105 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_burst_overlap_support.py` | 62 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_catalogue_plans.py` | 135 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_cdse.py` | 266 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_cli_m01.py` | 88 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_controlled_pair.py` | 48 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_deburst_diagnostics.py` | 79 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_diagnostics_cli_m02.py` | 96 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_esd_block_diagnostics.py` | 63 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_esd_control_runner.py` | 31 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_geometry.py` | 87 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_handoff.py` | 92 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests; TODO boundary перевірено, не runtime capability | - |
| `tests/test_ingestion_m02.py` | 127 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_live_catalogue.py` | 28 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_m01.py` | 420 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_multiburst.py` | 208 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_multiburst_completion_limits.py` | 34 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_multiburst_epoch_resume.py` | 84 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_multiburst_partial_restart.py` | 73 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_network_api.py` | 53 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_parent_slc_burst_compare.py` | 558 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_phase_diagnostics.py` | 81 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_raster_diagnostics.py` | 172 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_raster_report_verification.py` | 56 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_raster_support.py` | 48 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_reference.py` | 96 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_response_body_budget.py` | 98 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_safe_manifest_paths.py` | 28 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_safe_support.py` | 126 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_safe_validation_m02.py` | 426 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | D23 |
| `tests/test_sample_equality.py` | 254 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_snap_diagnostics.py` | 104 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_socket_transport_m02.py` | 59 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_transfer_m02.py` | 489 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |
| `tests/test_windows_launcher.py` | 37 | AST: синтаксис, imports, definitions, sensitive calls, assert, top-level effects; suite execution/collection (окремі skips/failures у JUnit), вибірковий огляд tests | - |

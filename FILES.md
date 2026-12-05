# Повний файловий реєстр Codex handoff

## Поточний validation workflow handoff, 2026-12-05

R7 source changes are committed as `dec57bb2bdae214c724a6a3c7fcac15fbabb2521`, based on audited `4b92e0ef71da29e9def1189a59152abb5a17d741`. The file hashes for this increment and its checks are in `reports/validation-workflow-r7-20261205/files.json` and `reports/validation-workflow-r7-20261205/validation.json`. These describe the current source snapshot, not a built/accepted Windows package. The older 196-file M0.2 manifest below is preserved as historical inventory.

| File | Origin | Status | Purpose |
|---|---|---|---|
| `README.md` | UPDATED | DOC | Current R7 implementation identity, source validation, package gate and blocked pilot status. |
| `START_WINDOWS_UK.md` | UPDATED | DOC | Current exploratory/confirmatory UI semantics and exact package/pilot boundaries. |
| `TODO.md` | UPDATED | BACKLOG | R7 closeout, remaining MintPy/package/pilot gates and exact code commit. |
| `docs/SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md` | UPDATED | EVIDENCE_MATRIX | R7 findings, results and remaining exact-runtime/scientific evidence. |
| `docs/RELEASE_CANDIDATE_HANDOFF_2026-12-05_UK.md` | UPDATED | HANDOFF | Source commit, verification scope, missing release inputs and pilot gates. |
| `docs/FIRST_NUMERICAL_PILOT_MANIFEST_2026-12-05_UK.json` | NEW | CAMPAIGN_MANIFEST | Required candidate/reference files, preregistration fields and blocked status; no fabricated inputs/results. |
| `HANDOFF_MANIFEST.json` | UPDATED | INVENTORY | Adds the current R7 source increment while preserving historical entries. |
| `FILES.md` | UPDATED | INVENTORY | Adds this current handoff index; historical M0.2 table remains unchanged. |
| `packaging/native_desktop/README_UK.txt` | UPDATED | PACKAGE_DOC | Clarifies unchecked exploratory default and exact artifact acceptance status. |
| `scripts/accept_native_desktop_installer.ps1` | UPDATED | ACCEPTANCE_DRIVER | Adds separate default exploratory browser route and verifies its report/exports. |
| `scripts/browser_native_desktop_smoke.py` | UPDATED | ACCEPTANCE_DRIVER | Exercises incomplete/complete preregistration, already-bound JSON, viewer identity and default example routes. |
| `src/insar_monitor/comparison.py` | UPDATED | IMPLEMENTED_LOCAL | Owns and cleans MintPy comparison adapter temp outputs. |
| `src/insar_monitor/desktop_web/app.js` | UPDATED | IMPLEMENTED_LOCAL | Explicit preregistration, bound JSON retention and reset/example behavior. |
| `src/insar_monitor/desktop_web/index.html` | UPDATED | IMPLEMENTED_LOCAL | Explicit unchecked preregistration control and reset action. |
| `src/insar_monitor/processing/native_pipeline.py` | UPDATED | IMPLEMENTED_LOCAL | Binds and verifies primary, array, correction and geometry content inventory for validation protocol `/2`. |
| `src/insar_monitor/processing/native_sbas_workflow.py` | UPDATED | IMPLEMENTED_LOCAL | Parses bounded integer and canonical decimal-string/bytes MintPy reference coordinates. |
| `tests/test_comparison.py` | UPDATED | TEST | MintPy adapter coordinate parsing, output isolation and late-failure cleanup. |
| `tests/test_native_desktop.py` | UPDATED | TEST | Desktop comparison path preserves the bound candidate protocol identity. |
| `tests/test_native_pipeline.py` | UPDATED | TEST | Prepared-input mutations, geometry inventory, unchanged runs, and metadata-free primary hash coverage. |
| `tests/test_v4_scene_worker.py` | UPDATED | TEST | Scene ESD prior completeness, scope, bounds and positive overlap checks. |
| `reports/validation-workflow-r7-20261205/files.json` | NEW | VALIDATION_EVIDENCE | SHA-256 inventory for the current source/docs/evidence handoff; excludes itself and its paired validation report. |
| `reports/validation-workflow-r7-20261205/validation.json` | NEW | VALIDATION_EVIDENCE | Full suite, focused pinned-h5py tests, browser routes, project-check mismatch and source release-input preflight. |
| `reports/validation-workflow-r7-20261205/project-check.json` | NEW | VALIDATION_EVIDENCE | Python 3.12 offline consistency check; fails on installed h5py version mismatch. |
| `reports/validation-workflow-r7-20261205/project-check-py311.json` | NEW | VALIDATION_EVIDENCE | Python 3.11 offline consistency check; fails on installed setuptools/tifffile version mismatches. |
| `reports/validation-workflow-r7-20261205/release-inputs-check.json` | NEW | VALIDATION_EVIDENCE | Source release-input check at the exact R7 code commit; all 27 declared files found. |
| `reports/r7-final-c/browser-report.json` | NEW | VALIDATION_EVIDENCE | Final source Chrome confirmatory route report; synthetic inputs, no scientific acceptance. |
| `reports/r7-final-d/browser-report.json` | NEW | VALIDATION_EVIDENCE | Final source Chrome exploratory Fernandina route and observation export report. |
| `reports/r7-final-c/*.png`, `reports/r7-final-d/*.png` | NEW | VALIDATION_EVIDENCE | Browser screenshots from the two source-only acceptance routes. |

## Поточний геодезичний інкремент, 2026-11-29

Нові/оновлені модулі, тести та контракти перелічені з SHA-256 у
`reports/geodetic-core-20261129/files.json`; фактична перевірка записана у
`reports/geodetic-core-20261129/validation.json`. Готова інструкція:
`docs/CODEX_GEODETIC_MODULES_READY_UK.txt`.
Нижчий реєстр зберігає первинний M0.2 handoff і не є поточним Git inventory.

## Історичний M0.2 handoff

Усього **196 файлів**. Нових: **78**; побайтово перенесених із M0.2: **115**; оновлених: **3**.

`IMPLEMENTED_LOCAL` означає реальний код у межах M0.2, але не пройдену live/scientific валідацію. `IMPLEMENTED_LIMITED` - вузькі numerical/legacy primitives. `TODO` і `TODO_NAMESPACE` не містять готового workflow.
`COPIED_UNCHANGED` - початковий файл з наданого M0.2; `NEW` - новий файл цього handoff, зокрема копія іншого наданого джерела; `UPDATED` - свідомо оновлений README/.gitignore/wheel.

Погоджену архітектуру не змінено. Дані validation наведено в docs/HANDOFF_VALIDATION_UK.md; повне дерево - PROJECT_TREE.txt.

| Файл | Походження | Стан | Призначення |
|---|---|---|---|
| `.dockerignore` | NEW | CONFIG | Не передавати секрети, SAFE та кеші в Docker build context. |
| `.editorconfig` | NEW | CONFIG | Єдині UTF-8, LF і відступи для наступних змін. |
| `.gitattributes` | NEW | CONFIG | Правила текстових та бінарних файлів у Git. |
| `.gitignore` | UPDATED | CONFIG | Виключення секретів, даних, кешів і локальних середовищ із Git. |
| `AGENTS.md` | NEW | DOC | Контекст, межі архітектури, правила безпеки/науки, команди й порядок роботи Codex. |
| `CHANGELOG.md` | COPIED_UNCHANGED | DOC | Історія функціонального інкременту M0.2, незмінна. |
| `CODEX_START_PROMPT.txt` | NEW | DOC | Готовий перший prompt для Codex: baseline та metadata-only live gate без SLC download. |
| `FILES.md` | NEW | DOC | Повний реєстр кожного файла: походження, статус і призначення. |
| `HANDOFF_CHECKSUMS.sha256` | NEW | INVENTORY | SHA256 усіх переданих файлів, окрім самого файла checksums. |
| `HANDOFF_MANIFEST.json` | NEW | INVENTORY | Машиночитаний реєстр шляхів, призначення та статусів файлів snapshot. |
| `PROJECT_TREE.txt` | NEW | INVENTORY | Повне дерево всіх файлів переданого snapshot, без скорочень. |
| `README.md` | UPDATED | DOC | Головний README: scope, установка, UI/API/CLI, конфігурація, тести та межі готовності. |
| `TODO.md` | NEW | DOC | Пріоритетний backlog із критеріями готовності та забороною автоматичного переходу далі. |
| `config.example.toml` | COPIED_UNCHANGED | CONFIG | Наявний приклад catalogue/download settings без credentials. |
| `deploy/Dockerfile` | COPIED_UNCHANGED | CONFIG | Наявний metadata API container recipe; не validated SAR worker image. |
| `deploy/README.md` | NEW | DOC | Наявний API Dockerfile, обмеження та погоджені TODO контейнерів/інфраструктури. |
| `dist/insar_monitor-0.3.0-py3-none-any.whl` | UPDATED | BUILT_ARTIFACT | Зібраний wheel 0.3.0 цього handoff; для Codex використовувати source tree. |
| `docs/ADR_0002_SINGLE_BURST_ZIP.md` | COPIED_UNCHANGED | DOC | Уже погоджене обмеження pilot одним ASF burst ZIP. |
| `docs/ARCHITECTURE_APPROVED_UK.md` | NEW | SOURCE_DOCUMENT | Повний погоджений архітектурний документ, побайтова копія. |
| `docs/ARCHITECTURE_UK.md` | COPIED_UNCHANGED | DOC | Незмінний core architecture document із вихідного package. |
| `docs/AUDIT_M0_1_UK.md` | COPIED_UNCHANGED | DOC | Історичний аудит M0/M0.1. |
| `docs/CODEX_HANDOFF_UK.md` | NEW | DOC | Локальна передача в Codex, baseline Git, перша задача й межі перевірок. |
| `docs/DATA_PIPELINE.md` | COPIED_UNCHANGED | DOC | Документація наявного metadata/stack/subset pipeline M0.1. |
| `docs/HANDOFF_VALIDATION_UK.md` | NEW | DOC | Новий фактичний звіт про тести, imports, пакування і незмінність бази. |
| `docs/IMPLEMENTATION_STATUS.md` | NEW | DOC | Матриця архітектурних шарів, реального коду й TODO, значення статусів. |
| `docs/ORIGINAL_REQUIREMENTS_UK.txt` | NEW | SOURCE_DOCUMENT | Початкові вимоги користувача, побайтова копія. |
| `docs/QUICKSTART_UK.md` | COPIED_UNCHANGED | DOC | Початкова покрокова інструкція M0.2/Earthdata/local download. |
| `docs/README_M01.md` | COPIED_UNCHANGED | DOC | Збережений README попереднього M0.1. |
| `docs/README_M02.md` | NEW | SOURCE_DOCUMENT | Незмінна інструкція попереднього інкременту M0.2. |
| `docs/RUNBOOK_UK.md` | COPIED_UNCHANGED | DOC | Історичний runbook M0; читати разом із актуальним README. |
| `docs/SOURCES.md` | COPIED_UNCHANGED | DOC | Первинні технічні джерела погодженого проєкту. |
| `docs/VALIDATION.md` | COPIED_UNCHANGED | DOC | Історичний фактичний звіт M0.2, включно з live DNS failure. |
| `docs/VALIDATION_M01.md` | COPIED_UNCHANGED | DOC | Історичний звіт M0.1 та походження ASF metadata fixtures. |
| `examples/fairbanks_request.json` | COPIED_UNCHANGED | CONFIG | Малий історичний AOI/період для реального metadata live-check. |
| `examples/search_request.json` | COPIED_UNCHANGED | CONFIG | Приклад request для пошуку й opt-in burst test. |
| `frontend/README.md` | NEW | DOC | Пояснення TODO frontend і шляху до чинного metadata UI. |
| `frontend/package.json` | NEW | TODO_CONFIG | Явно неготовий frontend package; dev/build відмовляють замість фальшивого UI. |
| `frontend/src/App.tsx` | NEW | TODO | Композиція погодженого клієнта та станів UI, без SAR-обчислень. |
| `frontend/src/api.ts` | NEW | TODO | Typed FastAPI client; не вигадувати endpoints, які ще повертають 404/501. |
| `frontend/src/components/AoiEditor.tsx` | NEW | TODO | Полігон на карті, GeoJSON/KML import, AOI/coverage review. |
| `frontend/src/components/CatalogueView.tsx` | NEW | TODO | Справжні metadata, обрані ASC/DESC relative-orbit stacks і причини відмови. |
| `frontend/src/components/ResultsMap.tsx` | NEW | TODO | Підтверджені signed LOS/East/Up layers, reference, masks/uncertainty/hotspots. |
| `frontend/src/components/RunReview.tsx` | NEW | TODO | Ресурсний план, jobs/logs/cancel і review reference без імітації успіху. |
| `frontend/src/components/TimeSeriesView.tsx` | NEW | TODO | Фактичні observation dates, quality, reference version і MODEL_EVALUATED dates. |
| `migrations/README.md` | NEW | DOC | Явна відсутність DDL/migrations; прив’язка до погодженого entity list. |
| `pyproject.toml` | COPIED_UNCHANGED | CONFIG | Незмінні project metadata, pinned dependencies/extras, CLI entry point, pytest/package-data. |
| `reports/README.md` | COPIED_UNCHANGED | DOC | Історичний покажчик evidence M0.2; новий handoff описано окремо. |
| `reports/environment.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: версії попереднього середовища. |
| `reports/handoff/baseline_pytest.txt` | NEW | VALIDATION_EVIDENCE | Текст нового повтору базових тестів наданого M0.2. |
| `reports/handoff/baseline_pytest.xml` | NEW | VALIDATION_EVIDENCE | JUnit XML нового повтору базових тестів M0.2. |
| `reports/handoff/frontend_placeholder.txt` | NEW | VALIDATION_EVIDENCE | Expected failure npm dev TODO-клієнта, не fake запущена програма. |
| `reports/handoff/installed_cli_help.txt` | NEW | VALIDATION_EVIDENCE | Вивід --help із встановленого wheel поза source tree. |
| `reports/handoff/installed_smoke.json` | NEW | VALIDATION_EVIDENCE | Imports усіх installed modules, версії, HTTP 200/501 поза source tree. |
| `reports/handoff/installed_smoke_stderr.txt` | NEW | VALIDATION_EVIDENCE | Stderr installed smoke, збережений для аудиту. |
| `reports/handoff/javascript_syntax.txt` | NEW | VALIDATION_EVIDENCE | Результат node --check для чинного static UI. |
| `reports/handoff/preservation.json` | NEW | VALIDATION_EVIDENCE | SHA256-порівняння handoff із 118 початковими файлами M0.2. |
| `reports/handoff/project_check.json` | NEW | VALIDATION_EVIDENCE | Фактичний offline report imports/config/dependencies/paths. |
| `reports/handoff/pytest.txt` | NEW | VALIDATION_EVIDENCE | Текст фінального pytest цього handoff. |
| `reports/handoff/pytest.xml` | NEW | VALIDATION_EVIDENCE | JUnit XML фінального pytest цього handoff. |
| `reports/handoff/source_inventory.json` | NEW | VALIDATION_EVIDENCE | SHA256 архіву M0.2, оригінальних файлів і повної архітектури. |
| `reports/handoff/wheel_build.txt` | NEW | VALIDATION_EVIDENCE | Фактичний журнал збірки wheel handoff. |
| `reports/handoff/wheel_install.txt` | NEW | VALIDATION_EVIDENCE | Фактичний журнал встановлення wheel в окремий target. |
| `reports/m01_package_manifest_sha256.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: SHA256 snapshot M0.1. |
| `reports/m02/after_wiring.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: проміжний pytest після wiring попереднього інкременту. |
| `reports/m02/baseline.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: baseline до попередніх змін. |
| `reports/m02/changes_from_m01.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: перелік змін M0.1 -> M0.2. |
| `reports/m02/changes_from_m01.patch` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: diff реалізації M0.1 -> M0.2. |
| `reports/m02/coverage.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: statement coverage попередніх локальних tests. |
| `reports/m02/installed_cli_help.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: попередній installed CLI help. |
| `reports/m02/installed_wheel_smoke.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: попередній installed-wheel smoke. |
| `reports/m02/integration_first.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: перший локальний integration test попереднього інкременту. |
| `reports/m02/live_01/catalogue_runs/6077ffc53a0c4d7497be68155db2582c/manifest.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історичний live attempt: manifest невдалого каталожного запуску. |
| `reports/m02/live_01/catalogue_runs/6077ffc53a0c4d7497be68155db2582c/request.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історичний live attempt: реальний input request до невдалого каталожного запуску. |
| `reports/m02/live_01/doctor.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історичний live attempt: DNS/credential diagnostics без секретів. |
| `reports/m02/live_01/validation.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історичний live attempt: failure report live-check, не успішний radar download. |
| `reports/m02/live_check_exit_code.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історичний live attempt: exit code попереднього live-check. |
| `reports/m02/live_check_stderr.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історичний live attempt: stderr попереднього live-check. |
| `reports/m02/live_check_stdout.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історичний live attempt: stdout попереднього live-check. |
| `reports/m02/new_tests_first.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: перший запуск доданих попередніх тестів. |
| `reports/m02/pytest.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: текст результатів tests. |
| `reports/m02/pytest.xml` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: JUnit результати tests. |
| `reports/m02/summary.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: підсумок фактичних попередніх checks. |
| `reports/m02/unchanged_modules.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: hashes незмінених математичних модулів. |
| `reports/m02/wheel_build.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: журнал попередньої wheel build. |
| `reports/m02/wheel_install.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0.2: Історична перевірка: журнал попереднього встановлення wheel. |
| `reports/m0_baseline/environment.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0: Історична перевірка: версії попереднього середовища. |
| `reports/m0_baseline/package_manifest_sha256.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0: Історична перевірка: SHA256 попереднього snapshot, не поточного handoff. |
| `reports/m0_baseline/pytest.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0: Історична перевірка: текст результатів tests. |
| `reports/m0_baseline/pytest.xml` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0: Історична перевірка: JUnit результати tests. |
| `reports/package_manifest_sha256.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: SHA256 попереднього snapshot, не поточного handoff. |
| `reports/pytest.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: текст результатів tests. |
| `reports/pytest.xml` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: JUnit результати tests. |
| `reports/qa/archived_metadata_validation.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: результат перевірки historical ASF fixtures. |
| `reports/qa/browser_server.log` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: журнал локального server під час browser attempt. |
| `reports/qa/browser_smoke.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: recorded browser limitation, не visual success. |
| `reports/qa/coverage.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: statement coverage попередніх локальних tests. |
| `reports/qa/javascript_syntax.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: попередній синтаксичний check JavaScript. |
| `reports/qa/live_exit_code.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історичний live attempt: exit code попередніх live tests. |
| `reports/qa/live_pytest.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історичний live attempt: попередні live tests, що завершилися DNS failure. |
| `reports/qa/live_pytest.xml` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історичний live attempt: JUnit попередніх невдалих live tests. |
| `reports/qa/live_runs/3226623ed7d34e5d834c7326bf13c870/manifest.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історичний live attempt: manifest невдалого каталожного запуску. |
| `reports/qa/live_runs/3226623ed7d34e5d834c7326bf13c870/request.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історичний live attempt: реальний input request до невдалого каталожного запуску. |
| `reports/qa/live_runs/732fa5a7dbee492886678aeffb526d72/manifest.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історичний live attempt: manifest невдалого каталожного запуску. |
| `reports/qa/live_runs/732fa5a7dbee492886678aeffb526d72/request.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історичний live attempt: реальний input request до невдалого каталожного запуску. |
| `reports/qa/pytest.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: текст результатів tests. |
| `reports/qa/pytest.xml` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: JUnit результати tests. |
| `reports/qa/wheel_build.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: журнал попередньої wheel build. |
| `reports/qa/wheel_install.txt` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: журнал попереднього встановлення wheel. |
| `reports/qa/wheel_installed_smoke.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: попередній installed-wheel smoke. |
| `reports/qa/wheel_manifest.json` | COPIED_UNCHANGED | HISTORICAL_EVIDENCE | M0/M0.1: Історична перевірка: SHA256 попередньої збірки wheel. |
| `requirements-dev.txt` | NEW | CONFIG | Одна команда встановлення наявних runtime/test/geodesy/io extras; без нових залежностей. |
| `requirements-io.lock` | COPIED_UNCHANGED | CONFIG | Незмінні reference constraints optional TIFF/XML IO. |
| `requirements-runtime.lock` | COPIED_UNCHANGED | CONFIG | Незмінні reference constraints runtime залежностей, не hash-lock. |
| `scripts/browser_smoke.py` | COPIED_UNCHANGED | OPTIONAL_TOOL | Optional Playwright/Chromium helper, не default test/dependency; не запускається handoff checker. |
| `scripts/check_project.py` | NEW | IMPLEMENTED_TOOL | Offline перевірка синтаксису, runtime imports, залежностей, config, UI assets, entry point та реєстру шляхів. |
| `scripts/validate_archived_metadata.py` | COPIED_UNCHANGED | IMPLEMENTED_TOOL | Локальна регресійна перевірка атрибутованих historical ASF metadata. |
| `src/insar_monitor/__init__.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Версія пакета 0.3.0. |
| `src/insar_monitor/acquire.py` | COPIED_UNCHANGED | IMPLEMENTED_LIMITED | Legacy burst2safe command builder; unbounded acquire навмисно відмовляє. |
| `src/insar_monitor/aoi.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Валідація GeoJSON/WGS84, buffering, площі та coverage/intersection. |
| `src/insar_monitor/api.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | FastAPI metadata/subset/health і static UI; processing endpoint 501. |
| `src/insar_monitor/artifacts.py` | NEW | TODO | Незмінні inputs/outputs manifests та реєстрація перевірених artifacts; не дублювати наявний локальний RunStore. |
| `src/insar_monitor/catalogue.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | ASF metadata normalization, discovery, screening і orchestration збереження runs. |
| `src/insar_monitor/cli.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Реальні CLI entry points search/subset/replay/doctor/live-check/preflight/download/validate. |
| `src/insar_monitor/config.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Validated catalogue/stack settings, TOML/env precedence. |
| `src/insar_monitor/controls.py` | NEW | TODO | Імпорт незалежних controls із CRS, height datum, UTC, units, covariance і withheld validation; не вигадувати unsupported file schema. |
| `src/insar_monitor/diagnostics.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | DNS/dependency/credential-presence doctor і live pipeline із явним звітом. |
| `src/insar_monitor/download_config.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Окремі download/disk/timeout/archive constraints. |
| `src/insar_monitor/execution.py` | NEW | TODO | Погоджена state machine, SQL leases, idempotence, cancel/checkpoints; queue не є джерелом істини. |
| `src/insar_monitor/forecasting/__init__.py` | NEW | TODO_NAMESPACE | Окремий прогнозний модуль, не частина InSAR engine. |
| `src/insar_monitor/forecasting/evaluation.py` | NEW | TODO | Єдині horizons/metrics, intervals, missing/event flags, prefix/data-vintage leakage checks; не виправляти поганий InSAR прогнозом. |
| `src/insar_monitor/forecasting/models.py` | NEW | TODO | Спершу persistence/linear/Kalman, згодом ARIMA/SVR/Random Forest/XGBoost/LSTM/GRU/TCN/Transformer; dependencies лише за потреби. |
| `src/insar_monitor/geodesy/__init__.py` | NEW | TODO_NAMESPACE | Межа інтеграції reference, datum, колокації і hotspots. |
| `src/insar_monitor/geodesy/collocation.py` | NEW | TODO | Сумісна physical support, actual dates, спільні velocity interval/model, MODEL_EVALUATED labels і north uncertainty; nearest PS не достатньо. |
| `src/insar_monitor/geodesy/datum.py` | NEW | TODO | Зовнішня прив’язка і versioned reference products; raw LOS не переписується, gauge ambiguity та uncertainty явні. |
| `src/insar_monitor/geodesy/hotspots.py` | NEW | TODO | Physical threshold + uncertainty + temporal persistence + valid cells; unknown не stable, convex hull рідких PS не площа осідання. |
| `src/insar_monitor/geodesy/reference_validation.py` | NEW | TODO | External controls, holdout/cluster sensitivity, alternative reference versioning; internal screening reference.py не доводить нерухомість. |
| `src/insar_monitor/geometry.py` | COPIED_UNCHANGED | IMPLEMENTED_LIMITED | Чисельна LOS -> East/Up inversion, conditioning/covariance; не geodetic pipeline. |
| `src/insar_monitor/http_source.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Bounded ASF REST transport, retry/timeouts, response budgets, temporal subdivision. |
| `src/insar_monitor/ingestion.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Вибір одного burst із плану, preflight, transfer/SAFE orchestration і receipts. |
| `src/insar_monitor/logging_setup.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | JSON logging із діагностичним контекстом. |
| `src/insar_monitor/models.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Pydantic contracts SearchRequest/Scene/DiscoveryResult та нормалізація дат/ідентичності. |
| `src/insar_monitor/multiburst.py` | NEW | TODO | Підключити погоджений burst2safe для повного epoch/layout після single-burst live gate; перевірити overlap/continuity, cache, quotas. |
| `src/insar_monitor/network.py` | COPIED_UNCHANGED | IMPLEMENTED_LIMITED | Перевірка графа IFG: connectivity/redundancy; не обчислення SBAS. |
| `src/insar_monitor/planning.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Детермінований burst layout plan і canonical hash. |
| `src/insar_monitor/processing/__init__.py` | NEW | TODO_NAMESPACE | Межа погоджених SAR processor adapters і workflows. |
| `src/insar_monitor/processing/auto.py` | NEW | TODO | Обмежений справжній pilot, виміряні indicators і обґрунтований вибір або відмова; не підмінювати land-cover правилом. |
| `src/insar_monitor/processing/isce2.py` | NEW | TODO | Окремий pinned image, SLC/IFG workflows, ESD/overlap diagnostics, commands/logs/resources; адаптер не виконується в HTTP. |
| `src/insar_monitor/processing/mintpy.py` | NEW | TODO | Приймати валідовані unwrapped IFG/geometry, виконувати inversion/corrections, зберігати native artifacts; не приймати raw SLC як готовий input. |
| `src/insar_monitor/processing/preprocessing.py` | NEW | TODO | Версії precise orbits/DEM, datum, masks, master selection, input manifests; реальні computations тільки через SAR engine. |
| `src/insar_monitor/processing/ps.py` | NEW | TODO | Amplitude/phase PS candidate screening, StaMPS selection/weeding/unwrapping/corrections і LOS QA; не генерувати PS штучно. |
| `src/insar_monitor/processing/sbas.py` | NEW | TODO | Реальні baselines/IFG/coherence/filtering/unwrap, graph/component/closure QA і MintPy; наявний network.py лишається graph primitive. |
| `src/insar_monitor/processing/stamps.py` | NEW | TODO | Validated merged slc_stack bridge, MATLAB/compiled tool environment, native artifacts; не використовувати unfinished slc_stack_burst. |
| `src/insar_monitor/projects.py` | NEW | TODO | Версії проєктів/AOI та доступ до погоджених сутностей через PostgreSQL/PostGIS; без вигаданих готових таблиць. |
| `src/insar_monitor/provenance.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Незмінні local runs, atomic JSON, checksums і verify-run. |
| `src/insar_monitor/providers/__init__.py` | NEW | TODO_NAMESPACE | Межа додаткових погоджених datasource adapters; поточний ASF лишається на старому шляху. |
| `src/insar_monitor/providers/cdse.py` | NEW | TODO | Реальний незалежний catalog/on-demand adapter, provider-specific UUID/auth/provenance; без автоматичного fake fallback. |
| `src/insar_monitor/publication.py` | NEW | TODO | Публікація accepted products, spatial queries/tiles та GeoJSON/KML/GeoPackage/CSV із quantity/units/datum/quality. |
| `src/insar_monitor/quality.py` | NEW | TODO | Відокремити metadata/structure від phase/geodetic QA; сформувати reason codes і uncertainty scope без штучного HIGH. |
| `src/insar_monitor/reference.py` | COPIED_UNCHANGED | IMPLEMENTED_LIMITED | Початковий internal reference screening та robust estimator; не доказ нерухомості. |
| `src/insar_monitor/replay.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Явний offline replay перевірених збережених metadata, не automatic fallback. |
| `src/insar_monitor/safe_validation.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Bounded ZIP/XML/SAFE/complex-TIFF structural checks для одного burst. |
| `src/insar_monitor/stacks.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Acquisition grouping, slice union, spatial/temporal gates і ranking за relative orbit. |
| `src/insar_monitor/storage/__init__.py` | NEW | TODO_NAMESPACE | Межа PostgreSQL/PostGIS, object storage та time-series сховищ. |
| `src/insar_monitor/storage/object_store.py` | NEW | TODO | Immutable artifacts, staged writes, checksums, isolation і короткоживучі URL; не замінювати локальний validated cache автоматично. |
| `src/insar_monitor/storage/postgres.py` | NEW | TODO | Погоджені metadata/spatial entities, транзакції/leases/індекси; migrations ще треба спроектувати в межах existing entity list. |
| `src/insar_monitor/storage/timeseries.py` | NEW | TODO | Зберегти native HDF5 та versioned chunked arrays, quantity/units/datum/support; формат/версія потребують перевірки, не вигаданого writer. |
| `src/insar_monitor/subset.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Зв’язування вибраних SLC epochs/parents із реальними burst metadata та coverage gate. |
| `src/insar_monitor/transfer.py` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Stream/cache/resume/auth redirect boundaries, budgets, locks і local SHA256. |
| `src/insar_monitor/web/app.js` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Виклики чинного API, валідація вводу, metadata/stack display та JSON export. |
| `src/insar_monitor/web/index.html` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Форма AOI/dates/polarization/direction і таблиці metadata. |
| `src/insar_monitor/web/style.css` | COPIED_UNCHANGED | IMPLEMENTED_LOCAL | Стилі чинного локального metadata UI. |
| `src/insar_monitor/workers/__init__.py` | NEW | TODO_NAMESPACE | Межа scheduler і окремих SAR/geodesy/forecast workers. |
| `src/insar_monitor/workers/forecast.py` | NEW | TODO | Працювати з незмінними прийнятими products; forecast artifacts відокремлені від виміряного LOS. |
| `src/insar_monitor/workers/geodesy.py` | NEW | TODO | Підключити validated LOS до reference/common datum/E-U/QA без дублювання geometry.py/reference.py. |
| `src/insar_monitor/workers/sar.py` | NEW | TODO | Immutable manifest -> окремий processor image -> validated artifact manifest, logs/resources; не робити heavy processing у FastAPI. |
| `src/insar_monitor/workers/scheduler.py` | NEW | TODO | Durable queue, PostgreSQL state/leases, bounded CPU/RAM/scratch admission, repeat delivery/cancel; не запускати брокер під час import. |
| `tests/conftest.py` | COPIED_UNCHANGED | TEST | Явні unit-test fixtures AOI/metadata, без production fallback. |
| `tests/fixtures/asf/LICENSE.txt` | COPIED_UNCHANGED | TEST_FIXTURE_WITH_PROVENANCE | Збережений BSD-3-Clause notice Alaska Satellite Facility для fixtures. |
| `tests/fixtures/asf/PROVENANCE.json` | COPIED_UNCHANGED | TEST_FIXTURE_WITH_PROVENANCE | Commit/source paths, опис перетворень і hashes historical ASF metadata. |
| `tests/fixtures/asf/burst_20180815.json` | COPIED_UNCHANGED | TEST_FIXTURE_WITH_PROVENANCE | Справжні historical metadata одного DESC174 burst; не live/raw radar. |
| `tests/fixtures/asf/slc_fairbanks_2021.json` | COPIED_UNCHANGED | TEST_FIXTURE_WITH_PROVENANCE | Три historical ASF SLC metadata ASC94; не повний сучасний catalogue. |
| `tests/m02_helpers.py` | COPIED_UNCHANGED | TEST | Синтетичний test-only SAFE/TIFF і fixtures для негативних IO випадків. |
| `tests/test_aoi.py` | COPIED_UNCHANGED | TEST | Unit tests геометрії AOI та coverage. |
| `tests/test_catalogue_plans.py` | COPIED_UNCHANGED | TEST | Нормалізація metadata, орбіти, burst plans і відмови. |
| `tests/test_cli_m01.py` | COPIED_UNCHANGED | TEST | Регресії CLI metadata/subset/replay і обробка помилок. |
| `tests/test_diagnostics_cli_m02.py` | COPIED_UNCHANGED | TEST | Doctor/live-check/CLI diagnostics і чесні failure reports. |
| `tests/test_geometry.py` | COPIED_UNCHANGED | TEST | Аналітичні тести LOS inversion, north sensitivity та covariance. |
| `tests/test_handoff.py` | NEW | TEST | Тести TODO-only modules, source imports, версій, frontend scaffold, HTTP 501 та меж першого Codex prompt. |
| `tests/test_ingestion_m02.py` | COPIED_UNCHANGED | TEST | Single-burst selection/identity/preflight/receipt/caching orchestration. |
| `tests/test_live_catalogue.py` | COPIED_UNCHANGED | TEST | Два opt-in read-only live ASF tests; без network за замовчуванням. |
| `tests/test_m01.py` | COPIED_UNCHANGED | TEST | AOI/dates/catalogue/stack/pagination/provenance/replay/API/subset edge cases. |
| `tests/test_network_api.py` | COPIED_UNCHANGED | TEST | Graph QA, HTTP health і неможливість fake processing. |
| `tests/test_reference.py` | COPIED_UNCHANGED | TEST | Reference estimator та чисельні edge cases, не незалежна geodetic validation. |
| `tests/test_safe_validation_m02.py` | COPIED_UNCHANGED | TEST | Негативні/позитивні structural checks synthetic ZIP/SAFE/XML/TIFF. |
| `tests/test_socket_transport_m02.py` | COPIED_UNCHANGED | TEST | Справжній локальний HTTP socket, обрив і Range, synthetic payload. |
| `tests/test_transfer_m02.py` | COPIED_UNCHANGED | TEST | Retries/redirect/auth/cache/resume/disk budgets і transfer failure cases. |

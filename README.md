# InSAR Monitor — локальний InSAR Monitor

**Fix follow-up, 2026-12-06:** база робочого дерева — `90e5efcbe91707114bf23953b2774ad2760509b8`; A01–A06 fixes ще незакомічені. На Python 3.12.16 `check_project.py` пройшов, повний suite має **2029 passed / 22 skipped / 23 subtests**, scoped active-code Pyflakes — **0 undefined names**. Offline actual-upstream SAFE integration пройшла на локальному `burst2safe 2.0.3`, але з Python 3.14.8/GDAL 3.13.3/PROJ 9.9.0, а не з exact bundle. Новий Portable/Setup не зібраний: builder вимагає чистий committed SHA. Старий Setup із run `47650436053` (source `90e5efc…`, SHA-256 `6347ad70ea2c5e3e57d43f79383f3246e5584c8e3648bfbedca98ab9b474ace9`) не містить цих змін. `pip check` у локальному venv виявив 15 відсутніх MintPy dependencies. Подробиці: [поточна матриця](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-06_UK.md), [A01–A11 closeout](reports/a01-a06-fix-closeout-2026-12-06/A01_A11_fix_closeout_UK.md). `scientific_readiness=NOT_VALIDATED`, `scientific_acceptance=false`.

**Історичний release audit, 2026-12-05:** R7 стабілізацію source зафіксовано у commit `dec57bb2bdae214c724a6a3c7fcac15fbabb2521` від бази `4b92e0ef71da29e9def1189a59152abb5a17d741`. `scripts/check_project.py` пройшов у штатному Python 3.12 середовищі після вирівнювання pinned `h5py==3.15.1`; повний suite: **1,981 passed, 21 skipped, 23 subtests**. Для MintPy 1.6.2 створено metadata-only fixture його справжнім HDF5 writer; це не незалежний SBAS export. Поточний exact candidate `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac` зібрав Portable ZIP і Setup 0.3.0 на pinned Linux toolchain; Windows install/runtime/browser/uninstall acceptance пройшов у [workflow run 47576290445](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290445). Три платформні P0.4 checks завершились у [workflow run 47576290638](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290638). Точні hashes і відомі межі: [звіт package acceptance](reports/validation-workflow-r7-20261205/exact-package-acceptance-c3e254e.json). Перший prepared-SBAS numerical pilot залишається `BLOCKED_INPUTS_NOT_SUPPLIED`: немає реального campaign input, повного незалежного MintPy export і заморожених policy/support. Наукову оцінку не виконано; статус лишається `NOT_VALIDATED`. Див. [матрицю доказів](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md), [release handoff](docs/RELEASE_CANDIDATE_HANDOFF_2026-12-05_UK.md) і [pilot manifest](docs/FIRST_NUMERICAL_PILOT_MANIFEST_2026-12-05_UK.json).

**Bundled desktop quickstart:** [START_WINDOWS_UK.md](START_WINDOWS_UK.md) описує попередній accepted package. Він не містить незакомічених A01–A06 fix changes; дочекайтеся нового exact-SHA build та Windows acceptance перед використанням як підтвердження виправлень.

Цей historical package evidence стосується source `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac`. Поточний follow-up базується на `90e5efcbe91707114bf23953b2774ad2760509b8`; його локальні правки ще не увійшли до жодного пакета.

## Історичні записи

Release follow-up 2026-12-03, P04 audit 2026-12-01 і M0.2 validation нижче описують попередні SHA/артефакти; вони не замінюють наведені вище точні package acceptance докази.

**Release follow-up 2026-12-03:** hosted-перевірки справжнього PS wheel,
Docker/P0.4 та Windows installer/portable пройшли на commit
`fdf54a9051badd5e77b2bfda11e5cfc0545ab37a`. Перевірка in-place оновлення
інсталятора ще відкрита; наукова готовність залишається `NOT_VALIDATED`.
Історичні межі й артефакти: [матриця доказів 2026-12-02](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-02_UK.md).

**Попередній аудит P04 (2026-12-01):** до версії 0.3.0 додано Native SBAS 0.1.0 і локальний Native Desktop 0.2.0 як окремий profile. Попередні ISCE2 0.4.0, PS engine 0.2.0 та геодезичне ядро збережені. Історичні деталі D01–D28/G01–G06: [план проєкту](docs/PROJECT_COMPLETION_PLAN_UK.md).


**Оновлення 2026-11-29:** реалізовано offline geodetic validation core:
`controls.py`, `geodesy/datum.py`, `geodesy/collocation.py`,
`geodesy/reference_validation.py`, `quality.py` та CLI `validate-science`.
Передача готових модулів: [інструкція для Codex](docs/CODEX_GEODETIC_MODULES_READY_UK.txt).
Контракт входів і обмеження: [quality](docs/QUALITY_CONTRACT_UK.md),
[controls](docs/CONTROLS_CONTRACT_UK.md), [datum/collocation](docs/DATUM_COLLOCATION_CONTRACT_UK.md),
[reference validation](docs/REFERENCE_VALIDATION_CONTRACT_UK.md).
Обчислюваний `scientific_decision=PASS` стосується лише заданого зіставлення;
загальний `scientific_readiness=NOT_VALIDATED` потребує окремої native/product acceptance.

Поточний аудит наукової валідації: [висновки та підтверджені дефекти](docs/SCIENTIFIC_VALIDATION_AUDIT_20261129_UK.md).
Наступна обмежена послідовність для Codex: [інструкція](docs/CODEX_SCIENTIFIC_VALIDATION_NEXT_UK.txt).

Поточний bundled quick start: [START_WINDOWS_UK.md](START_WINDOWS_UK.md). Legacy metadata quickstart: [docs/QUICKSTART_UK.md](docs/QUICKSTART_UK.md).

**Попередня опублікована база:** P04 / application version 0.3.0. У ній погоджена архітектура та попередні API, workers, ISCE2, PS і geodetic modules; додані окремий Native SBAS рушій і локальний desktop profile. Точний статус змін цього аудиту наведено у верхньому release banner.

Native SBAS 0.1.0 обробляє підготовлені розгорнуті IFG у власному перевіреному HDF5-контракті або сумісному ifgramStack.h5; це не повна реалізація MintPy. SAFE candidate маршрути використовують ISCE2 та Native SBAS рушій InSAR Monitor. MintPy не запускається для цього candidate: його повний незалежний export може бути окремим SBAS reference для numerical comparison. safe_sbas/safe_ps приймають локальні SAFE, DEM та orbit inputs і явну конфігурацію burst. Native Desktop надає локальну чергу, карту, pixel/time-series перегляд і експорт. Server /v1/processing/runs запускає PS jobs через локальний SQLite worker; це не production PG/Celery.

Наявність рушіїв, синтетичні/інтеграційні тести й збіг із upstream чисельним kernel не є незалежною фізичною валідацією. До проходження геодезичного holdout gate scientific_readiness=NOT_VALIDATED.

## Почати звідси

- AGENTS.md: контекст і правила Codex.
- TODO.md: поточні release gates, відкриті обмеження та подальший backlog.
- CODEX_START_PROMPT.txt: перший prompt, без перепроєктування системи.
- docs/CODEX_HANDOFF_UK.md: передача в локальний Codex CLI.
- docs/IMPLEMENTATION_STATUS.md: що реально реалізовано і що є TODO.
- docs/PROJECT_COMPLETION_PLAN_UK.md: актуальний аудит, D/G статуси та залежності робіт.
- FILES.md, PROJECT_TREE.txt, HANDOFF_MANIFEST.json: кожен файл, його роль та статус.
- docs/ARCHITECTURE_APPROVED_UK.md: незмінний повний погоджений дизайн.
- docs/HANDOFF_VALIDATION_UK.md: нові фактичні перевірки цього пакета.

## Що вже працює в локально перевірених межах

AOI validation; реальний ASF HTTP adapter; SLC/BURST metadata normalization;
ASC/DESC/relative-orbit grouping; acquisition/coverage/temporal screening;
subset planning; local immutable evidence/hashes/replay; bounded single-burst transfer,
cache/resume/resource preflight; limited SAFE/complex TIFF validation; numerical
LOS inversion, internal reference screening та SBAS graph QA; local metadata API/UI;
normalized GNSS/leveling import, full covariance datum transforms, matched ASC/DESC
E/U inversion, reference sensitivity/external controls and scoped LOS acceptance.

Історичний M0.2 baseline: 256 passed, 2 skipped; окремий live-check завершився DNS failure,
без Earthdata credentials та без реального radar payload. Це не успішний live gate.
Історичні докази: docs/VALIDATION.md та reports/m02/. Новий handoff не переписує їх.

## Встановлення

Для metadata runtime потрібен Python 3.11+ за pyproject.toml. Для встановлення
`requirements-dev.txt` або extra `io` потрібен **Python 3.12+**: зафіксований
`tifffile==2026.5.15` не підтримує Python 3.11. Перед створенням venv перевірити
`python --version` і вибрати відповідний інтерпретатор (наприклад, `py -3.12` на
Windows, якщо він встановлений). Фактично перевірений у цьому пакеті Python/OS
наведено в docs/HANDOFF_VALIDATION_UK.md; це не автоматична гарантія інших платформ.
Команди виконувати **з кореня** розпакованого `insar-monitor-codex/`.

```bash
python -m venv .venv
```

Активація bash/zsh (Linux/macOS):

```bash
source .venv/bin/activate
```

Активація Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Якщо активація заборонена політикою PowerShell, не змінювати системну політику:
використовувати `.\.venv\Scripts\python.exe` замість `python` у наступних командах.

```bash
python -m pip install -r requirements-dev.txt
python scripts/check_project.py --report work/project-check.json
python -m pytest -q
```

requirements-dev.txt встановлює extras `test,geodesy,io,browser,diagnostics,embedded`;
Playwright потрібен лише для окремого локального UI smoke-тесту. Extra `embedded`
містить pinned залежності для локальних ISCE2/PS/SBAS процесорів і не входить до
базового runtime.
Canonical dependencies: pyproject.toml. Constraints requirements-runtime.lock і
requirements-io.lock - reference versions, не hash-locked cross-platform environment.
Лише metadata API: `python -m pip install -c requirements-runtime.lock -e .`.
Для локальної обробки запускається `insar-monitor-desktop`; PostgreSQL, RabbitMQ,
object storage і React для цього профілю не потрібні.

## Локальний запуск UI/API

```bash
python -m uvicorn insar_monitor.api:app --host 127.0.0.1 --port 8000
```

Відкрити `http://127.0.0.1:8000/ui/`, API schema `http://127.0.0.1:8000/docs`.
Форма підтримує bbox/GeoJSON, UTC dates, polarization та ASC/DESC/BOTH;
результат - metadata/stack table. Це не повноцінний map frontend.
Окремий локальний Native Desktop має map/pixel/time-series перегляд обчислених Native SBAS і PS products.
Папка frontend/ лишається scaffold для погодженого React/Next.js production client.

Наявні endpoints:

| Endpoint | Стан |
|---|---|
| GET /health | Діагностика metadata service; не science readiness |
| POST /v1/catalogue/search | SLC або BURST metadata |
| POST /v1/subsets/prepare | Перевірений metadata-only subset plan |
| POST /v1/plans/bursts | Legacy burst layout plan |
| POST /v1/processing/runs | HTTP 202, asynchronous PS run із підготовленого stack через local SQLite worker |
| GET /ui/ | Пакований static metadata client |

P04 містить ISCE2 0.4.0, PS engine 0.2.0 та Native SBAS 0.1.0. safe_sbas/safe_ps є локальними pipeline routes через ці чинні engines; окремий Native Desktop process запускається insar-monitor-desktop. Це однокористувацький local profile, не багатокористувацька production-служба.

Встановіть desktop extra командою python -m pip install ".[desktop]", потім запускайте insar-monitor-desktop. CLI підготовленого SBAS: insar-native-sbas --help. pyTMD tides backend встановлюється окремо через .[tides].

Windows installer build є, але Windows GUI/installer acceptance для цього source не виконані. Докази та відкриті release gates: docs/NATIVE_DESKTOP_02_UK.md, docs/NATIVE_SBAS_INTEGRATION_UK.md та docs/PROJECT_COMPLETION_PLAN_UK.md.

## CLI: metadata, subset та відтворення

```bash
insar-monitor --help
insar-monitor search examples/fairbanks_request.json --output work/slc.json
insar-monitor prepare-subset work/slc.json --output work/subset.json
insar-monitor preflight-burst work/subset.json --output work/downloads
insar-monitor prepare-multiburst work/subset.json --stack 0 --epoch 0 --output-dir work/multi-safe --output work/multiburst-request.json
insar-monitor prepare-multiburst-pair work/subset.json --stack 0 --reference-epoch 0 --secondary-epoch 1 --output-dir work/pair --output work/multiburst-pair.json
insar-monitor prepare-multiburst-stack work/subset.json --stack 0 --output-dir work/asf-stack --output work/asf-stack-preflight.json
```

Ці приклади звертаються до реального ASF; tests/fixtures не використовується як fallback.
`prepare-multiburst` лише перевіряє один повний epoch і записує точний argv для
`burst2safe`; він не запускає завантаження та не приймає облікові дані.
`prepare-multiburst-stack` перевіряє кожен epoch hash-bound plan, chronology,
спільний full-burst layout і catalogue size hint; це також metadata-only команда.
`prepare-multiburst-pair` окремо перевіряє reference/secondary epochs того самого
напрямку та relative orbit, з однаковими впорядкованими burst IDs та VV/HH
поляризацією, і формує окремі команди для кожного SAFE. ASCENDING і DESCENDING
залишаються окремими часовими рядами, а не однією парою для інтерферограми.
Команда лише створює JSON плану; вона не завантажує та не складає SAFE.

Для багатодатного стеку InSAR Monitor зберігає затверджений plan і отримує лише
вибрані burst TIFF/XML через bounded transport. Ізольований worker запускає
pinned `burst2safe 2.0.3 burst2stack` з plan-bound адаптерами для catalogue,
групування та локальних asset paths: upstream `Safe.check_group_validity` і
SAFE assembly залишаються, але worker не виконує новий ASF search чи мережеве
завантаження. SAFE є підготовчим продуктом для подальшого `safe_ps`/`safe_sbas`;
тут не запускаються MintPy або SBAS numerical engine і не заявляється наукова
валідація. Запуск вимагає окремого підтвердження:

```powershell
insar-monitor assemble-multiburst-stack work\subset.json --stack 0 --output-dir work\asf-stack --output work\asf-stack-report.json --confirm-download
```

Перед запуском перегляньте записаний preflight. Потрібні локальна Earthdata
авторизація та окремий pinned Windows runtime із GDAL/PROJ; `burst2safe` у системному
`PATH`, system Python, conda та WSL не використовуються. Команда не перезаписує
вихід, зберігає checkpoint для resume, обмежує bytes/time/disk і перевіряє кожний
SAFE структурно. `--resume --offline` використовує лише перевірені завершені SAFE
та локальний asset cache; `--resume --retry-partial` зберігає стару спробу й
продовжує у свіжій директорії epoch. `--keep-files` копіює відібрані TIFF/XML у
вихід epoch для аудиту. Це не завантажує повні SLC сцени.

Та сама операція доступна у Native Desktop: форма приймає GeoJSON, BBOX або
контрольні точки `longitude,latitude` з метричним радіусом навколо кожної точки,
період, напрямок орбіти та поляризацію, виконує окремий metadata-only ASF
burst search і створює plan. Перегляньте його epochs, bursts, catalogue-footprint
coverage та квоти; потім виконайте preflight, поставте явне підтвердження й
додайте задачу до локальної черги. Пошук не отримує Sentinel payload. Runtime
відсутній — задача не ставиться в чергу. Windows release builder вимагає
`asf-runtime-windows-x86_64.zip` і відмовляється видавати portable/Setup без ASF
runtime. Pair-only команда
`assemble-multiburst-pair` делегує той самий контрольований executor для двох
зазначених epochs.

Структурна перевірка SAFE не доводить фазову continuity, AOI valid-sample coverage,
parent-SLC I/Q equality, TOPS processing або InSAR/scientific readiness.
Окремий явно викликаний replay читає тільки збережені перевірені metadata responses:

```bash
insar-monitor verify-run work/runs/ACTUAL_RUN_ID
insar-monitor replay work/runs/ACTUAL_RUN_ID --output work/replayed.json
```

Замінити ACTUAL_RUN_ID на каталог фактичного запуску. Не вигадувати raw response чи hashes.

## Наступна перевірка Codex: без скачування SLC

```bash
insar-monitor doctor --output work/doctor.json
insar-monitor live-check examples/fairbanks_request.json --output work/live-codex-01
```

Потрібен новий output directory. `doctor` перевіряє DNS/наявність credentials,
`live-check` - справжній metadata pipeline та replay. Failure зберігається і повертає exit 1.

Після окремого дозволу й локального Earthdata налаштування можна отримати **один burst**:

```bash
insar-monitor live-check examples/fairbanks_request.json --output work/live-codex-02 --download-one-burst
```

Або повторити конкретне завантаження із збереженого плану:

```bash
insar-monitor download-burst work/subset.json --stack 0 --epoch 0 --burst 0 --output work/downloads
insar-monitor validate-safe path/to/product.SAFE --output work/safe-validation.json
```

Індекси zero-based. Earthdata token/.netrc setup: docs/QUICKSTART_UK.md; точна змінна
середовища `EARTHDATA_TOKEN`. Токени вводяться локально, не надсилаються в Codex prompt/чат
і не потрапляють у Git. Старий unbounded `acquire` навмисно вимкнений.
Single-burst SAFE не означає повне AOI, coregistration або виміряну деформацію.

Для зібраного `burst2safe` SAFE перевіряйте його проти того самого повного epoch у плані:

```powershell
insar-monitor validate-multiburst-safe path\to\assembled.SAFE work\subset.json --stack 0 --epoch 0 --output work\multi-safe-validation.json
```

Команда перевіряє послідовність і кількість burst-анотацій, час кожного burst ID,
розміри спільного complex TIFF, valid-sample vectors окремо для кожного burst,
geolocation grid, manifest/checksums і calibration/noise headers. Це структурна перевірка:
вона не порівнює всі I/Q значення з parent SLC і не перевіряє AOI coverage, ESD,
coregistration, phase continuity чи готовність до InSAR. Вхідний план має бути тим самим
підготовленим epoch, для якого зібрано SAFE.

Коли зібрані обидві дати, перевірте пару за одним підготовленим парним запитом:

```powershell
insar-monitor validate-multiburst-pair path\to\reference.SAFE path\to\secondary.SAFE work\subset.json --stack 0 --reference-epoch 0 --secondary-epoch 1 --output work\multi-pair-validation.json
```

Команда окремо перевіряє обидві SAFE та підтверджує спільний впорядкований burst layout,
напрямок, relative orbit, платформу, swath і поляризацію. Статус явно лишається
`NOT_INSAR_READY`: потрібні наступні перевірки parent-SLC, spatial continuity, AOI coverage,
phase/ESD та coregistration.

### CDSE burst fallback

CDSE is an explicit independent burst provider. Search its public catalogue
without credentials. When `--orbit-direction` is omitted, results may include
both directions. Search by WGS84 AOI and a UTC time interval; the command
follows OData pages up to the requested total:

```powershell
insar-monitor cdse-search --aoi-json path\to\your-request.json --start 2021-01-01T00:00:00Z --end 2021-02-01T00:00:00Z --swath IW2 --polarization VV --top 1000 --output work/cdse-search.json
insar-monitor cdse-download-burst 35d6ae34-dc97-4b63-ab6d-f62d78f978e3 --output work/cdse-20261008/burst-200142.zip
insar-monitor validate-burst-archive work/cdse-20261008/burst-200142.zip work/p03-20261007/downloads/runs/c5f2998d9e614ca1a096e8678b4203fd/selected_scene.json --output work/cdse-20261008/validated
insar-monitor cdse-download-orbit-pair ASC_UUID DESC_UUID --output-dir work/cdse-20261008/orbit-pair
```

The download command reads `CDSE_ACCESS_TOKEN`, or `CDSE_USERNAME` and
`CDSE_PASSWORD`, from the local environment; when absent it prompts without
echoing the password. It preserves Authorization across the documented CDSE
redirect and fails closed on non-CDSE hosts, oversized/non-ZIP responses, or
partial output. Redirects may target CDSE subdomains under
`dataspace.copernicus.eu`; the bearer token is never sent to a host outside
that domain. It does not silently replace the ASF provider or download a full
SLC scene.
`validate-burst-archive` extracts into a new directory and applies the existing
SAFE identity, annotation, calibration/noise, checksum, and complex-TIFF checks.
Use a new output ZIP path on each download; existing files are preserved.
For `cdse-download-orbit-pair`, replace `ASC_UUID` and `DESC_UUID` with selected
catalogue IDs from the search result. The command requires one record per
direction and matching swath/polarization, obtains one token, checks a disk
upper bound, then downloads both archives sequentially. If one fails, the
successful archive is preserved and the failed ID can be retried individually.
This does not automatically match acquisitions by time/coverage or establish
interferometric compatibility; review the metadata and validate each SAFE.

## Конфігурація

Скопіювати config.example.toml у config.toml (Git-ignored), використати
`insar-monitor --config config.toml ...`. API використовує `INSAR_CONFIG`.
Пріоритет: defaults < TOML < INSAR_* / INSAR_DOWNLOAD_* environment.
Дозволені розділи TOML: catalogue/download. Секрети не є HTTP input або config fields.

## Тести і локальна перевірка

```bash
python scripts/check_project.py --report work/project-check.json
python -m pytest -q
```

Перевірка handoff компілює source, імпортує модулі, звіряє залежності/config/resources,
перевіряє paths, документацію та відсутність підключених TODO в runtime. Без зовнішньої мережі.
Live pytest opt-in: `INSAR_LIVE_TEST=1`; запускати тільки для явно дозволеної live-задачі.
Окремий browser smoke не входить у pytest і не звертається до ASF. Після встановлення
`requirements-dev.txt` встановити керований Chromium через `python -m playwright install chromium`,
потім запустити `python scripts/browser_smoke.py`. Кожен запуск пише нові докази у
`work/browser-smoke-<UTC timestamp>/`; `--output-dir` задає власний шлях, а
`--browser-executable` дозволяє використати вже встановлений Chrome/Chromium.

## Поточні межі та відкриті роботи

### Локальне повторне використання multi-burst SAFE

Для вже отриманої пари у каталозі з підкаталогами `reference` і `secondary`
(по одному SAFE безпосередньо в кожному) доступна явна offline-реєстрація.
Вона перевіряє підготовлений план, структуру SAFE та SHA-256 усіх файлів;
публікує новий `completed-stack.json`, не змінює radar payload.

```powershell
$env:PYTHONPATH = 'src'
python -m insar_monitor.cli checkpoint-multiburst-pair PLAN.json --reference-epoch 0 --secondary-epoch 1 --output-dir PAIR_DIR
python -m insar_monitor.cli assemble-multiburst-pair PLAN.json --reference-epoch 0 --secondary-epoch 1 --output-dir PAIR_DIR --resume --offline --output NEW_REPORT.json
```

Використовуйте Python із залежностями проєкту та поточний checkout. Offline reuse
перевіряє відповідність plan/epochs, структуру й SHA-256 кожної SAFE та не робить
ASF requests. Неповний або змінений checkpoint завершується помилкою.

Для окремо дозволеного повторного отримання перерваної епохи доступне
`--resume --retry-partial` (несумісне з `--offline`). Перервана спроба залишається
у своєму каталозі, а нова отримує свіжий `<epoch>-attempt-<uuid>`; завершені
епохи повторно перевіряються. Перервані burst transfers можуть продовжитися за
ETag/range checkpoints у контрольованому cache. Файли всіх спроб враховуються в
ліміті; автоматичного очищення немає. Потрібен новий шлях звіту.

Контрольоване отримання inputs доступне окремою командою:

```powershell
$env:PYTHONPATH = 'src'
python -m insar_monitor.cli --config LIMITS.toml assemble-controlled-pair PLAN.json --reference-epoch 0 --secondary-epoch 1 --sar-python SAR_PYTHON --output-dir NEW_PAIR_DIR --output NEW_REPORT.json --offline
```

Власний transport перевіряє канонічні TIFF/XML URLs, використовує SHA-256 cache,
strong-ETag range-resume та спільні deadline/request/body budgets. `--offline`
дозволяє лише готові cache inputs. Без нього команда може завантажувати inputs
і потребує окремої авторизації для конкретної пари та лімітів. Upstream
`local2safe` працює в окремому SAR Python із забороною socket-запитів; inputs
не видаляються. Для Windows новостворені manifest-посилання нормалізуються,
оригінальний manifest і receipt залишаються поруч. Сувора SAFE-валідація збережена.
Ліміт `max_unpacked_bytes` охоплює input cache разом із поточним output;
налаштуйте його для одночасного зберігання TIFF/XML і зібраних SAFE.
Облік transfer означає прочитані raw response-body bytes, без headers/TLS та
непрочитаного socket-prefetch; блок, який перетнув ліміт, враховується й відхиляється.

Для локального safe_sbas/safe_ps можна явно увімкнути bounded POEORB retrieval для acquisitions без окремого EOF. Desktop має checkbox; CLI читає job JSON із auto_fetch_precise_orbits: true і потребує додатковий прапорець підтвердження:

```powershell
insar-monitor run-native-job work\safe-job.json --output-dir work\native-result --confirm-auxiliary-downloads
```

Цей крок звертається лише до офіційного ESA STEP за перевіреними POEORB ZIP/EOF, записує hash-bound manifest і повторно запускає повний preflight із точними орбітами. Він не завантажує Sentinel SAFE. Automatic orbit retrieval не можна прив'язати до validation protocol до отримання та фіксації EOF; для confirmatory job передайте заморожені orbit paths явно. DEM залишається локальним входом із WGS84 ellipsoidal height. Повний цикл від AOI/catalogue до точного DEM, вибору master і ESD prior в одному job contract ще не завершений. Довільний cross-swath merge, real-data ESD acceptance і StaMPS parity не підтверджені.
Також відкриті незалежна science acceptance з controls/holdout, phase-centre tie, production PostgreSQL/PostGIS/object storage, ширший production map/export profile та AUTO/forecasting. Відсутність даних або зовнішнього контролю має лишати результат NOT_VALIDATED, а не формувати штучне підтвердження.

## Збірка й історичні докази

```bash
python -m pip wheel --no-deps --no-build-isolation . --wheel-dir work/wheels
```

Для локальної збірки потрібен setuptools із build-system pyproject.toml; звичайний pip install
може встановити його в isolated build environment. dist/ містить wheel цього handoff, але
для Codex джерелом істини є editable source tree, не встановлений wheel.
Docker recipe - deploy/Dockerfile; команда та обмеження - deploy/README.md.

reports/m0_baseline/, reports/qa/, reports/m02/ - історичні докази, не нові запуски.
Їхні manifests описують попередні snapshots. HANDOFF_CHECKSUMS.sha256 і reports/handoff/
належать саме цій передачі. ZIP не містить venv, credentials, SLC або згенерованих деформацій.

Архітектура залишається погодженою. Наступна робота Codex - P0, не новий великий модуль.

### SARVEX Viewer і PS DEM

[Перегляд, імпорт та побудова моделей висот](docs/SARVEX_VIEWER_PS_DEM_UK.md).

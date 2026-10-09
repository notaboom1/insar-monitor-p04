# Наступні задачі InSAR Monitor

Це backlog реалізації погодженої архітектури, не новий дизайн. TODO-файли вже створені,
але не підключені як робочі модулі. Поточний код: M0.2 / 0.3.0. Реєстр: FILES.md.

## P0: наступна дозволена невелика задача - перевірка на реальних даних

- [x] **P0.1. Відтворити базову перевірку на машині Codex.** Встановити залежності,
  виконати `scripts/check_project.py`, pytest, CLI help та HTTP smoke. Нові результати
  зберегти окремо. Не оновлювати pinned versions або архітектуру без підтвердженої причини.
- [x] **P0.2. Закрити live metadata.** `doctor`, SLC -> BURST -> subset -> verify/replay
  для examples/fairbanks_request.json. Критерій: реальні непорожні відповіді, збережені
  raw metadata, узгоджені parent/epoch/layout, PASSED report, відтворюваний replay.
  DNS/timeout не замінювати порожнім успіхом чи fixtures. Фіксувати фактичний блокер.
  Перевірено 07.10.2026 на Windows/Python 3.12.14: 301 passed, 3 skipped;
  live metadata PASSED (7 SLC, 6 BURST, 2 verified replays). Лише ASC/094:
  DESC відсутній, BOTH не задоволено повністю; radar payload не завантажувався.
  Межі та виправлення: docs/P0_VALIDATION_20261007_UK.md.
- [x] **P0.3. Один справжній burst SAFE.** Після P0.2 виконано окреме локально
  автентифіковане отримання одного CDSE burst (Earthdata/ASF auth лишається окремим
  блокером). Перевірено identity, ZIP CRC, manifest/annotations, TIFF та I/Q spot reads;
  записано HTTP body/ZIP/SAFE bytes і SHA-256. Cache/resume відзначено як непридатні/
  неперевірені для цього CDSE endpoint. Результат структурний, не InSAR validation;
  звіт: `docs/P0_VALIDATION_20261008_UK.md`, machine evidence:
  `work/p03-20261008/cdse-single-burst-validation.json`.
- [x] **P0.4. Відтворюване середовище.** Чисте встановлення Python-залежностей,
  Docker build, браузерні тести, platform matrix Windows/macOS/Linux окремими перевірками.
  Python частину перевірено 08.10.2026: чисте `.venv-p04`, `pip check`,
  `scripts/check_project.py`, pytest (321 passed, 3 skipped) та локальний Playwright smoke.
  CI run #1 виявив CSP-блокування `wait_for_function` в Ubuntu; замінено на Playwright
  text locator у `scripts/browser_smoke.py` (CI workflow запускає саме цей файл).
  Після окремого виправлення в кореневій копії скрипту CI run на `720a424` ще
  відтворив CSP-помилку; commit `36a5869` виправив фактично запущений файл.
  CI run #4 PASSED повністю: Python/browser на Ubuntu/Windows/macOS та Docker build.
  Evidence: `work/p04-check-clean-20261008-final.json`,
  `work/browser-smoke-20261008T133236Z/`.
  Вказувати, що фактично виконано. Не змінювати constraints лише заради косметики.

Після звіту P0 зупинитися. Наступні розділи є backlog, не дозволом виконати все одразу.

## P1: перший валідований LOS після дозволу користувача

- [ ] **P1.1. Multi-burst acquisition.** `multiburst.py`: burst2safe для повного
  погодженого layout, cache/quotas, cross-burst/cross-slice continuity, valid-sample
  coverage AOI, порівняння з parent SLC. CDSE AOI search та завантаження двох
  явних ASC/DESC UUID не виконують автоматичного temporal/spatial pairing чи повного
  layout; офлайн-валідатори multi-burst SAFE вже є gate після окремого запуску
  `burst2safe`, але самі не збирають SAFE і не завантажують дані.
  Перший offline increment: `prepare-multiburst` перевіряє hash підготовленого плану,
  повноту одного epoch, AOI footprint check, ідентичності/орбіту/поляризацію та суміжність
  burst IDs; формує точний `burst2safe` argv для всіх granule IDs. Команда не завантажує
  дані; повна SAFE-збірка, bounded cache/quotas і перевірка анотацій/valid-sample
  continuity ще не реалізовані. Перевірки цього increment: 9 нових contract tests;
  повний pytest — 329 passed, 3 skipped; `scripts/check_project.py` PASSED.
  Наступний offline increment: `prepare-multiburst-pair` формує два окремі `burst2safe`
  argv для reference/secondary у межах одного напряму й relative orbit. Валідує
  однакові ordered full burst IDs, співполяризацію VV/HH, порядок дат і максимум
  120 секунд усередині кожного epoch. ASC/DESC не змішуються в одну пару.
  Це лише pair candidate: без завантаження/SAFE assembly; annotation continuity,
  valid-sample AOI coverage і processor checks залишаються відкритими.
  Офлайн-контракт: 13 тестів разом у `tests/test_multiburst.py`.
  Наступний offline increment: додано `validate-multiburst-safe` для вже зібраного
  `burst2safe` SAFE та того самого підготовленого плану/epoch. Перевіряються повний
  впорядкований burst set, узгоджені granule/fullBurstID, same-track/swath/polarization,
  часи bursts і product header, розмір concatenated TIFF, valid-sample vectors кожного
  burst, bounded manifest/checksums, geolocation-grid raster bounds та I/Q spot reads
  у кожному burst. Одноберстова команда залишається суворою і окремою. Це не є перевіркою
  parent-SLC I/Q equality, cross-slice continuity, AOI coverage, ESD чи InSAR readiness.
  Додано synthetic contract tests; локальний fixture smoke і py_compile пройшли.
  Повний pytest запуск у цьому Codex sandbox обмежений Windows ACL: pytest не може
  створити/перерахувати тимчасову теку (`WinError 5`); CI run #6 passed after push.
  Зібраного реального multi-burst SAFE у цьому середовищі немає.
  Наступний offline increment: `validate-multiburst-pair` перевіряє обидві зібрані
  SAFE за одним підготовленим reference/secondary планом, звіряє однаковий ordered
  full-burst layout та orbit/swath/polarization/platform перед наступною обробкою.
  Сім цільових synthetic tests проходять, включно з end-to-end CLI перевіркою проти
  підготовленого plan; статус пари не означає InSAR readiness. CI run #7 підтвердив
  попередній кодовий increment; CI run #8 підтвердив CLI contract test для обох SAFE
  проти підготовленого plan на Linux/Windows/macOS і Docker build. Структурна перевірка
  не означає InSAR readiness. Додано явний CLI `assemble-multiburst-pair`: він бере
  підготовлений ASF plan, послідовно запускає `burst2safe` для reference/secondary без
  shell, використовує тільки локальну авторизацію, обмежує deadline/output/disk reserve,
  зберігає лише звіт і структурно перевіряє пару. HTTP/API/UI не запускають download.
  Для цього command upstream `burst2safe` має бути встановлений окремо та доступний через
  PATH або `--executable`. Цільові перевірки: 54 passed, 1 skipped; шість архівних тестів
  виключено через Windows ACL (`WinError 5`) під час очищення staging; project checker
  PASSED. CI для runner ще очікується. У `work/` немає реальної assembled SAFE;
  continuity/AOI valid-sample thresholds, parent-SLC equality та InSAR readiness відкриті.
- [ ] **P1.2. SAR inputs.** `processing/preprocessing.py`: precise orbits, DEM/datum,
  masks, відтворювана підготовка inputs і обґрунтований master. Без generic image resize.
- [ ] **P1.3. ISCE2.** `processing/isce2.py`: окремий pinned image, topsStack SLC/IFG,
  overlap/ESD diagnostics і незалежна перевірка співреєстрації. Спочатку малий test case.
- [ ] **P1.4. SBAS/MintPy.** `processing/sbas.py`, `processing/mintpy.py`: фактичні
  baselines, IFG/coherence/unwrapping, closure/component QA, інверсія LOS, corrections,
  artifacts/quality report і незалежне зіставлення. Не плутати graph QA з SBAS processing.

## P2: погоджені інфраструктура, геодезія та публікація

- [ ] **P2.1. Control plane/storage/jobs.** `projects.py`, `execution.py`, `artifacts.py`,
  `storage/`, `workers/`: PostgreSQL/PostGIS, durable Celery/RabbitMQ jobs, SQL leases,
  повторна доставка, idempotence, cancel/restart, S3-compatible artifacts/chunked arrays.
  Схеми/migrations та worker image digests ще не реалізовані.
- [ ] **P2.2. Geodetic product.** `controls.py`, `geodesy/`, `quality.py`: GNSS/leveling,
  reference validation, common datum/spatial/time support, E/U з явною north-моделлю,
  covariance scope, withheld controls і versioned products.
- [ ] **P2.3. UI/publication.** `frontend/`, `publication.py`: погоджений React/Next.js
  map editor, layer/time-series views, run/reference review, tiles та GeoJSON/KML/
  GeoPackage/CSV exports із units/datum/quality. Не ламати чинний локальний metadata UI.
- [ ] **P2.4. Production prerequisites.** Права на рівні проєкту, OIDC/TLS, secrets,
  tenant scratch, retention/quota/cancellation, аудит і перевірка навантаження.

## P3: PS і AUTO

- [ ] **P3.1. Classic PS.** `processing/stamps.py`, `processing/ps.py`: validated
  ISCE2 merged `slc_stack` bridge, MATLAB/tool licensing environment, phase/PS QA і LOS.
  Не використовувати незавершений raw-burst bridge як нібито готовий.
- [ ] **P3.2. AUTO.** `processing/auto.py`: обмежений реальний pilot і пояснюваний вибір
  за виміряними PS/coherence/coverage/network/resource indicators; відмова за поганих даних.

## P4: окремі наступні розширення

- [ ] **P4.1. Forecast.** `forecasting/`, `workers/forecast.py`: лише accepted immutable
  products; спершу persistence/linear/Kalman, потім погоджений список моделей.
  Rolling-origin, однакові horizons, prediction intervals та leakage/data-vintage checks.
- [x] **P4.2. CDSE.** `providers/cdse.py`: окремий перевірений резервний burst-адаптер;
  не вигадувати API та не підміняти ним непомітно provenance первинного джерела.

## Що вже є

- [x] Модулі M0.2: catalogue/stack/subset, transfer/cache/resume, single-burst SAFE validator.
- [x] Математичні primitives, local metadata API/UI, CLI, logging/config та provenance/replay.
- [x] Локальні unit/contract/socket тести й історичні ASF metadata fixtures.
- [x] Цей handoff: AGENTS.md, README.md, файловий реєстр, TODO-модулі та перевірка пакета.

Позначка [x] означає наявність реалізації у вказаних межах, не сертифікацію точності,
не підтверджене завантаження ASF і не production readiness.

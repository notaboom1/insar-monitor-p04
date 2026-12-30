# Матриця підтримки та доказів — 2026-12-02

## Продуктивність кореєстрації — 2026-12-30

- Метадані SAFE передаються між етапами сцени та парою. Повні SHA-256 джерел і CRC вибраних ZIP-членів повторно використовуються лише в межах запуску. Зміни джерел перевіряються за ідентичністю файлів, відбиток рушія повторно перевіряється перед поверненням.
- Центральний та два сусідні ESD-запити читають спільний тайл. За перевищення ліміту пам’яті виконуються окремі запити з початковими обмеженнями.
- Windows, Python 3.11, синтетичні SAFE та аналітичні тести ESD/Scene/Multi-IW/Joint: 73 passed, 8 subtests passed. Остаточний варіант із перевіркою резервного шляху ESD та трьох IW: 8 passed.
- Локальний мікробенчмарк на синтетичних даних виміряв 12 перевірок SHA файла 64 MiB за 2,771 с до повторного використання і 0,241 с після. 20 трійок ESD-запитів на тестовому SAFE зайняли 0,140 с окремо і 0,065 с разом. Ці числа стосуються лише вказаних операцій.
- Час повного запуску на реальному стеку не вимірювався. Науковий статус залишається `NOT_VALIDATED`.

## Користувацький вибір знімків — 2026-12-17

- Desktop надсилає ASF прямокутник без додаткової смуги. Локальна нормалізація залишає продукти з додатною площею перетину.
- Користувацька форма підставляє SAFE та індекси burst зі звіту завершеного багатодатного набору цього проєкту. За наявності кількох наборів користувач обирає один. Зовнішні підготовлені файли й JSON залишаються в розширеному режимі.
- `pytest tests/test_desktop_asf_orbits.py tests/test_desktop_web_contract.py tests/test_desktop_guidance.py tests/test_desktop_workflow_api.py tests/test_desktop_processing_progress.py tests/test_local_projects.py -q` на Windows завершився з 34 passed. `scripts/browser_unified_workbench_smoke.py` пройшов у Edge з тестовими відповідями API, включно з перемиканням PS/SBAS та вибором опорної дати.
- Живе завантаження й обчислення на Sentinel-1 не виконувалися. DEM, опорні точки та перевірки перед запуском залишаються потрібними. Науковий статус не змінено.

## ASF stack code increment — 2026-12-06

| Gate | Поточний стан | Межа |
|---|---|---|
| ASF multi-date SAFE code path | Metadata-only Desktop search приймає GeoJSON, BBOX або WGS84 контрольні точки з явним метричним радіусом; CLI приймає ті самі поля в SearchRequest JSON. Preflight показує epochs, burst IDs, catalogue footprint coverage та квоти. Підтверджений runner використовує bounded TIFF/XML cache, resume/checkpoint і pinned offline `local2safe`. Hash-bound звіт може передати SAFE paths до наявної `safe_ps`/`safe_sbas` форми без копіювання. ASF component pinned до `burst2safe 2.0.3` / commit `b5436cea79885bf95bc49114060b906392741917`. | Жоден Sentinel payload не завантажувався. Перед запуском engines користувач має подати та пройти preflight для точних POEORB, DEM, master і ESD/support. Автоматичне отримання допоміжних даних та автономний engine submit цим increment не приймаються; SAFE залишається лише структурно перевіреним. |
| Private Windows ASF runtime | Builder перевіряє локальний runtime ZIP: повний file inventory, pinned upstream identity, GDAL/PROJ версії та upstream license files; Windows smoke має імпортувати `local2safe` і `burst2stack`. Builder і payload acceptance тепер вимагають цей runtime і відмовляються від ASF-disabled artifacts. | Це не приватний runtime package acceptance; Python 3.14.8 dev environment поза контрактом 3.10–3.13. Runtime ZIP, CPython/wheelhouse та Zig inputs відсутні; worktree не є clean committed checkout. Portable/Setup не будувалися. |
| Numerical campaign pilot | `NOT_VALIDATED`; downstream Native PS/SBAS і MintPy adapter не змінювали scientific gates. | Campaign inputs, повний незалежний MintPy export і frozen policy/support відсутні; candidate-derived fixture не є незалежною reference. |

`check_project.py` пройшов на Python 3.12.16 з усіма задекларованими dependency pins; `check_native_release_inputs.py` — 27/27; свіжий targeted offline run — 37 passed, включно з control-point AOI та round-trip збереженого discovery. Повний pytest не завершився: Windows sandbox відмовляє у створенні підкаталогів, потрібних `tmp_path`; це не є повним regression result. Перевірки збережено в [project check](../work/project-check-asf-final-20261206.json), [release source preflight](../work/native-release-inputs-asf-final-20261206.json) і [targeted JUnit report](../work/asf-stack-targeted-final-20261206.xml). Hosted artifacts з інших revisions не є package acceptance цього worktree.

## Свіже продовження release follow-up — 2026-12-03

Перевірений source commit для завершених hosted gates: `fdf54a9051badd5e77b2bfda11e5cfc0545ab37a`.
Результати нижче доповнюють, а не переписують історичну матрицю F01–F09.

| Gate | Фактичний результат | Межа |
|---|---|---|
| Actual PS wheel | `PASSED`; Windows wheel містить `pskernels.dll`, встановлений у приватне venv поза checkout, ABI 1 завантажився, `grid_fit` виконав числовий виклик. Wheel SHA-256 `caf88d029ab2644d5fe6683631587c4f4129bcedd8ca40722f464e410aa3f395`. [Run 47064756017](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47064756017) | Artifact побудовано на SHA `7c3e44bf5a0fa21c04e3270cd010e812631aba30`; це engineering/package acceptance, не scientific acceptance. |
| Docker image + P0.4 | `PASSED` на Ubuntu, Windows, macOS і Docker health/metadata routes. [Run 47077930746](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47077930746) | Source/runtime checks не є геодезичною валідацією. |
| Windows installer + portable | `PASSED` на hosted Windows Server 2025. Browser A/B, packaged worker, uninstall exit code 0, відсутність install directory/registry та збереження marker підтверджені artifact report. [Run 47077930828](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47077930828) | Не є перевіркою фізичного Windows 10/11 пристрою чи наукової готовності. |
| Installer upgrade | Реалізація додана локально до `packaging/native_desktop/installer.nsi`, але `NOT_RUN`; `makensis` у робочому середовищі відсутній. | Не вважати in-place update підтриманим до нової збірки та hosted upgrade acceptance. |
| R4 real SAFE pilot | `BLOCKED` для поточного checkout: `work/native-desktop-inputs` відсутній; нового input package не створював і дані не завантажував. | Потрібен визначений non-holdout локальний SAFE/POE/DEM scope з frozen limits; holdout stacks не використовувати для tuning. |

Наукова готовність залишається `NOT_VALIDATED`, `scientific_acceptance=false`.

## Межі підтримки

| Профіль | Підтримується вихідним кодом | Операційні межі |
|---|---|---|
| `local_desktop` | Однокористувацький локальний інтерфейс і черга; підготовлені PS/SBAS стеки та локальні SAFE → ISCE2 → PS/SBAS шляхи; карта, часовий ряд, журнали й експорт | Пакетний Windows/installer acceptance має окремі gates. Кодова й синтетична перевірка не доводить точність реальних деформацій. |
| `server_metadata` | FastAPI для metadata/search/planning. Підготовлені PS-stack run endpoints доступні лише з SciPy/HDF5; один worker owner захищений ОС-lease, локальний реєстр SQLite | Не production multi-user: немає PostgreSQL/Celery/object storage, повної авторизації, сервісних квот чи deployment acceptance. Базовий профіль має запускатися без PS processing extras. |
| `scientific_readiness` | Підтримується явне значення `NOT_VALIDATED` у звітах і API | Немає незалежної приймальні зі StaMPS/geodetic control для аудиторського scope; readiness не підвищувати за результатами цих software fixes. |

Native PS engine — окремий реалізований engine, не StaMPS parity. Native SBAS — окремий рушій для підготовлених IFG, не MintPy parity. `safe_ps`/`safe_sbas` виконують локальну обробку й не запускають автоматичне завантаження зовнішніх сцен.

## Аудиторський scope

- Source baseline: `030fcba7edda723245fad206b829c7160439aa63`.
- Результати аудиту та рекомендовані кроки: `E:\project_insar\auditresults\INSAR_AUDIT_HANDOFF_2026-12-02`.
- Робоча гілка виправлень: `codex/audit-stabilization-20261202`.
- У фінальному записі нижче вказати commit виправлень, hash свіжого preflight, середовище та фактичні результати доступних gates.

| Finding | Кодова дія | Межа приймання |
|---|---|---|
| F01 — map/log identity | Відокремити вибраний log від snapshot карти; API-запити прив’язати до job/product; два різні референси у browser regression | Browser job A/B проходить у браузері на фактичному Windows host або у CI Windows job. |
| F02 — resume log | Унікальний незмінний log і metadata для кожної спроби; log history endpoint; збереження engine checkpoint/input | Скасування, resume, різні attempt IDs і незмінність першого log підтверджені інтеграційним тестом. |
| F03 — manager ownership | Manager створюється один раз у FastAPI lifespan; exclusive OS lease до завершення worker-ів | Паралельні HTTP виклики бачать одного manager; інший процес не виконує recovery під активним власником. |
| F04 — Windows paths | Єдині canonical source/test paths і preflight із fail-closed перевіркою обов’язкових файлів | Windows CMake build запускається на фактичному Windows runner; відсутні файли не фільтруються мовчки. |
| F05 — native wheel | Нативний payload і ліцензії включені; wheel platform tag узгоджений із DLL; clean venv перевіряє DLL та чисельний виклик | Побудувати wheel, встановити поза checkout і виконати `grid_fit`; цього не замінює source-tree імпорт. |
| F06 — fixture/CI | Єдиний pinned Fernandina resource resolver; видалені старі шляхи; CI перевіряє fixture і PS engine tests | Звірити manifest hash і перевірити, що імпорт `psinsar` походить з поточного checkout/artifact. |
| F07 — optional imports | PS manager імпортується в lifespan тільки з потрібним extra; metadata API доступний без SciPy/HDF5; Docker має runtime health/readiness gate | Перевірка base-only import/health/OpenAPI, а також фактичний container run. |
| F08 — int64 IDs | UI передає decimal strings; API відхиляє unsafe JSON numbers і тримає signed int64 у string boundary; індекс точки окремий | Перевірити negative, `2^53+1`, int64 min/max і відмову для out-of-range. |
| F09 — підтримка | Поточні профілі та evidence відокремлені від історичного M0.2 snapshot | Не змінювати historical audit evidence; у статусі позначити джерело, hash і неперевірені gates. |

## Початковий доказовий знімок аудиту — 2026-12-02 (історичний)

Наведені нижче результати зафіксовано до release follow-up від 2026-12-03.
Їхні стани `NOT_RUN` для Docker, PS wheel та installer superseded актуальною
таблицею на початку цього документа; інші рядки залишаються історичними доказами
для того знімка і не є новим запуском перевірок.

| Gate | Результат | Evidence |
|---|---|---|
| Release source preflight | `PASSED` | 27 обов'язкових source inputs; stale contract refs відсутні; Fernandina manifest SHA-256 `07114de822d6b62227b3865a2b593802b7ef5987d8199af86272e31d0bcb9b30`. Після коміту створено свіжий звіт у `work/audit-stabilization-20261202/release-source-preflight.json`. Це structural/source gate, не runtime перевірка. |
| JS/Python/PowerShell syntax | `PASSED` | `node --check`, `py_compile` для змінених Python-файлів та AST parse `scripts/accept_native_desktop_installer.ps1`. Синтаксис не є інтеграційним прийманням. |
| Windows targeted regression | `35 passed, 2 skipped` | Цільова suite: PS run/cancel/resume, immutable attempt logs, manager lease/lifespan, base-only API, native pipeline/viewer IDs і long-path supervisor regression; Python 3.12 на Windows, 66.26 s. |
| Full root pytest | `1848 passed, 20 skipped, 23 subtests passed` | `.venv312` / Python 3.12 на Windows; 296.63 s. Жодної помилки. |
| PS engine + Fernandina numerical regression | `332 passed, 8 skipped` | `third_party/psinsar-engine-0.2.0/tests` та `tests/test_native_sbas_acceptance.py`; skips зумовлені відсутнім CMake та недоступними optional symlink сценаріями. |
| Browser F01 — два різні job snapshots | `PASSED` — ручний Chrome на цьому Windows host | Обидві локальні Fernandina SBAS задачі завершились (`36` епох, `102` IFG, grid `32 × 32`): AUDIT-A ref `(16,16)`, AUDIT-B ref `(15,15)`. Відкриття B показало зсунуту reference cell/іншу карту; після повторного відкриття A натискання B «Журнал» залишило карту A видимою. Це ручний перевірений UI flow, без збереженого screenshot artifact. |
| Base-only API / Docker | API `PASSED`; Docker `NOT_RUN` | `tests/test_api_base_install.py` перевірив import/health/OpenAPI та PS `503` без SciPy/HDF5. Docker CLI відсутній, тож container health/readiness не виконувався. |
| Actual PS wheel with DLL and clean venv | `NOT_RUN` | У checkout немає `src/psinsar/_native/pskernels.dll`; також відсутні Zig/CMake/Ninja і `work/native-desktop-inputs`. Wheel builder/verification та Windows CI оновлені, але реальний DLL wheel не створено. |
| Installer / portable acceptance | `NOT_RUN` | Немає зібраного artifact, NSIS та поточного native DLL. Acceptance script пройшов PowerShell parse й прив'язаний до build report/source SHA, але install/upgrade/uninstall і чистий профіль не запускалися. |
| Наукова приймальня | `NOT_VALIDATED` | Незалежне порівняння з StaMPS/geodetic control не проводилося цим follow-up. |

### Перевірка SAFE ZIP і керування запусками · 2026-12-30

- Попередня перевірка DEFLATE ZIP читає метадані SAFE без повного читання TIFF. Перевірка структури TIFF залишається обов’язковою перед читанням вимірювань у виконавці.
- На локальному запиті IW2 перевірка контурів тривала 4,156 с, попередня перевірка IW2 — 3,429 с. Це вимірювання підготовки, без часу обробки SLC.
- Керування чергою підтримує переривання підготовки AOI та робочих завдань. Видалення прибирає запуск зі списку, зберігаючи файли й результати.
- Цільові перевірки дали 85 пройдених і 2 пропущені тести, 55 пройдених регресійних тестів, 7 пройдених тестів керування та 24 пройдені тести ESD. У браузері Edge пройшли 4 тести.
- На локальному запуску всі 11 вторинних дат було відхилено перевіркою ESD. Повтор без двох дат неможливий. Нові діагностики зберігають причини перевірки дальності та її числові показники. Наукове підтвердження залишається NOT_VALIDATED.

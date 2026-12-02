# InSAR Monitor P04 — аудит і план завершення

Актуальний зведений план і джерело статусів станом на **2026-12-02**. Останнє доповнення — нижче; воно задає точний baseline для аудиту, не переписуючи попередні результати.

## Аудиторський follow-up F01–F09 — 2026-12-02

Користувацький аудит: `E:\project_insar\auditresults\INSAR_AUDIT_HANDOFF_2026-12-02`.
Перевірений baseline HEAD `030fcba7edda723245fad206b829c7160439aa63`; виправлення ізольовані у
гілці `codex/audit-stabilization-20261202`. Зміни стосуються прив'язки map/log до різних job
identities (F01), незмінної історії спроб PS resume (F02), singleton manager та міжпроцесного
lease (F03), canonical Windows native paths (F04), platform-tagged wheel із DLL/licenses (F05),
pinned Fernandina resolver і PS CI suite (F06), metadata-only API startup/health (F07), точних
signed int64 IDs (F08), і виправлення поточної матриці підтримки (F09).

Фактичні результати кожного check, точний commit та залишкові межі оновлюються у
[`SUPPORT_EVIDENCE_MATRIX_2026-12-02_UK.md`](SUPPORT_EVIDENCE_MATRIX_2026-12-02_UK.md).
Незібраний/неперевірений installer, portable bundle чи контейнер не можна позначати як passed;
цей follow-up не змінює `scientific_readiness=NOT_VALIDATED`.

## Попередній зведений план

Наведений нижче раніший follow-up містить власний знімок стану та свої звіти. Він зберігається як історичне джерело.

## Аудит і відтворюваний стан

Перевірено `AGENTS.md`, `README.md`, `TODO.md`, погоджену архітектуру, `reviews/p04_deep_review/AUDIT_UK.md`, runtime/API/CLI/UI/worker/storage/scripts/tests/configs та фактичні точки входу. Базовий HEAD — P04 `codex/geodetic-validation-core-20261130` на `08d504b`; робоча копія містить непідкомічені follow-up виправлення Desktop/Windows, package evidence та тести. Поточний код має перевагу над історичними статусами README та review-документів.

Користувач підтвердив, що `E:\project_insar\workspace\InSAR_Monitor_NativeDesktop_0.2.0_Codex` є підготовленим аналогом. Перевірений пакет походить із commit `fed52930bfafa3d2f18baab981e4211c7cca4556` (`implementation/native-sbas-engine-20261130`, manifest підтверджує snapshot). Інтегровані Native SBAS job contract, desktop queue/UI, тести й докази; початковий SBAS пакет був 0.1.0, а поточний `ENGINE_VERSION` у P04 дорівнює 0.2.0. Новіші P04 ISCE2 0.4.0, PS engine 0.2.0, API, SQLite PS jobs, геодезичні модулі та ліцензії не замінено.

Native SBAS — окремий рушій для підготовлених розгорнутих IFG, із читанням/записом перевірених MintPy-сумісних HDF5 контрактів. Це не встановлення MintPy і не заява повної алгоритмічної паритетності з MintPy. Native Desktop додає явний локальний однокористувацький профіль. `safe_sbas`/`safe_ps` викликають чинний P04 `isce2_s1` зі справжніми локальними SAFE, DEM, орбітами та конфігурацією кожного burst; вони не автоматизують пошук і завантаження сцен.

| Перевірка | Фактичний результат |
|---|---|
| Початкова P04 suite | Зібрала 1 525 parametrized cases, але повний запуск не дав підсумку за відведену годину; це **незавершений baseline**, не pass/fail. |
| Перевірка пакета SBAS | `68 passed` для аналітичного та sparse ядра. Однотестова HDF5 перевірка пройшла поза sandbox (`1 passed`); у sandbox системний pytest temp дає WinError 5. |
| Цільова інтеграційна suite | `373 passed, 6 skipped` на Windows/Python 3.12 у 17 файлах SBAS, Desktop, native pipeline, P04 ISCE2/MintPy та PS API; це цільова suite до поточного G02 follow-up, не повний 1 525-case baseline. |
| G02/G04 quality follow-up | `tests/test_quality_scientific.py`: `51 passed, 1 skipped`. Наявний ZEGV PS manifest повертає `BLOCKED`, `QUALITY_POLICY_NOT_FROZEN`, `NOT_VALIDATED`, без promotion. |
| Product quality disposition | `tests/test_native_desktop.py`: `25 passed`. Completion відхиляє product-level `VALIDATED` та `scientific_acceptance=true`, а handshake відкидає нецілі/некоректні PID. |
| Актуальний wheel | `dist/insar_monitor-0.3.0-py3-none-any.whl`, 2 253 789 bytes, SHA-256 `bd73990864f467ce0987be96e0a063898cc27ac0ba11087f53a70b21407ac5cc`; 196 members, усі source `.py` присутні, DLL/desktop assets/example включені. `quality.py` і `desktop_jobs.py` у wheel мають ті самі source hashes; zip import відтворив ZEGV `QUALITY_POLICY_NOT_FROZEN`, `NOT_VALIDATED`, без promotion. Ізольований target import та `--help` трьох entry points пройшли для попередньої збірки; follow-up wheel має ті самі console entry points. |
| Наукова готовність | `NOT_VALIDATED`. Структурні/чисельні тести та порівняння з іншим solver-ом не є незалежною валідацією деформацій на місцевості. |

Пакетні звіти для Fernandina містять 36 дат, 102 IFG і 32×32 реальний фрагмент; задокументоване порівняння чисельного kernel із зафіксованим upstream MintPy має максимальну різницю 4.38e-10 m. Це перевірка реалізації на однакових підготовлених спостереженнях, не ground-truth. Звіти про Linux успішні; запуск/GUI/інсталятор на Windows та наукова приймальня не підтверджені.

## D01–D28: поточний статус попереднього аудиту

`FIXED` нижче означає перевірену поведінку коду/контракту, не фізичну точність продукту. `PARTIAL` зберігає конкретний відкритий крайовий випадок.

| ID | Статус на 2026-12-02 | Стан / незакритий критерій |
|---|---|---|
| D01 | FIXED | CLI захищає вхідні шляхи від перезапису; зберегти негативні регресії. |
| D02 | FIXED | Результат не публікується як завершений до перевірки; лишити receipt/hash gates. |
| D03 | FIXED | Parent-SLC порівняння повертає ненульовий статус при розбіжностях. |
| D04 | FIXED | Coverage обчислюється тільки для прийнятих burst. |
| D05 | FIXED | Preprocessing зберігає контракт перевіреного стека. |
| D06 | FIXED | CRS та affine-сітка валідовуються; потрібне покриття нових режимів. |
| D07 | FIXED | Multi-burst admission перевіряє поріг coverage, не лише порожній список проблем. |
| D08 | PARTIAL | Рекурсивна ідентичність source посилена; не всі receipts зв’язують git, wheel та engine digest. |
| D09 | FIXED | Wheel перебудований з актуального source; усі `.py`, процесорні пакети, assets/DLL і console imports перевірені. |
| D10 | PARTIAL | Додані SBAS/desktop build і check scripts; ще перевірити всі runtime helper-и на залежність від ignored `work/` та generated code. |
| D11 | PARTIAL | Windows Job Object має тести; POSIX child/process-group termination та реальна зупинка довгого native worker-а не прийняті. |
| D12 | PARTIAL | Є захист спільних SNAP sidecar; native concurrency/унікальне run binding лишається відкритим. |
| D13 | FIXED | Невдалий local asset import можна повторити без застряглого cache entry. |
| D14 | FIXED | CDSE числа/дати перевіряються строгіше; потрібні живі provider fixtures без облікових даних. |
| D15 | FIXED | Межі відповіді/deadline застосовуються в коді; live CDSE acceptance не виконана. |
| D16 | FIXED | Завантаження не перезаписує файл, створений конкурентно. |
| D17 | FIXED | ASF retry-витрати включаються у межі запитів/облік. |
| D18 | FIXED | Circular phase error використовує кругову статистику. |
| D19 | PARTIAL | Загальна межа останнього рядка виправлена; SNAP-native seam policy треба прийняти на реальному продукті. |
| D20 | PARTIAL | UTC нормалізовано; native time-scale/Zero-Doppler provenance для процесора ще треба довести. |
| D21 | FIXED | Runtime наукові інваріанти не покладаються лише на `assert`. |
| D22 | FIXED | Комплексний I/Q layout перевіряється перед parent-SLC порівнянням. |
| D23 | PARTIAL | Extras оголошені; активне середовище має `h5py 3.16.0` проти поточного P04 pin `3.15.1`. Перевірити чисте розгортання extras. |
| D24 | PARTIAL | Додані SBAS/desktop contract tests; потрібен фінальний coverage run для двох критичних runtime-модулів та чинного quality gate. |
| D25 | PARTIAL | Є work/memory budgets; потрібен вимір worst-case на реальному робочому стеку та перевірка скасування. |
| D26 | PARTIAL | Windows HTTP job round-trip пройшов із Unicode/пробілами; MintPy template тест читає UTF-8 явно. Ширше покриття шляхів і sandbox pytest ACL лишаються обмеженнями. |
| D27 | FIXED | Runtime не повинен покладатися на зашиті test counts; кожен acceptance receipt має посилатися на новий запуск. |
| D28 | PARTIAL | Є generation-bound UI тести; desktop/server UI потрібен browser smoke із перевіркою фактичного рендерингу. |

## G01–G06: цілі завершення

| Gate | Поточний стан | Умова закриття |
|---|---|---|
| G01 Execution | Локальний SQLite PS worker та Native Desktop single-owner queue доступні. Production PostgreSQL/Celery і переживання системного збою не завершені. | Відтворювані job lifecycle, resume/cancel, lock, audit/hash receipts і failure recovery; production backend — окремий профіль без заміни local desktop. |
| G02 Quality | Є offline quality ledger/evaluator та геодезичні primitives; повний quality decision не під’єднаний до кожного опублікованого продукту. | Один versioned quality report на продукт, fail-closed schema/coverage/covariance checks, контрольні та holdout gates у pipeline. |
| G03 Processors | P04 ISCE2 0.4.0, PS engine 0.2.0 та Native SBAS 0.2.0; safe jobs і desktop orchestration є в source. | Поточна інтеграційна suite, реальний SAFE/SBAS/PS run, support matrix та перевірені exports. Точний StaMPS parity не заявляти без окремого порівняння. |
| G04 Geodesy | Controls, datum, collocation, reference validation наявні offline. Поточний ZEGV–STWK PS результат лишається BLOCKED: quality input має `insar-quality-protocol-draft/1` зі статусом `DRAFT_BLOCKED`, а survey-to-radar phase-centre tie не доведений. Попередній `QUALITY_SCHEMA_INVALID` приховував, що acceptance policy навмисно не заморожена. | Валідний frozen protocol, covariance-aware datum/tie, незалежний holdout GNSS/leveling, reference stability та прийнятний residual/closure протокол. |
| G05 Application | Local Desktop/UI і локальні артефакти; PostgreSQL/PostGIS/object store/publication не є завершеним production профілем. | Desktop install/upgrade/clean-run прийнятий на цільовій ОС; окремі схеми, міграції, storage identity та API release gates для production. |
| G06 Optional workflows | AUTO/forecasting лишаються необов’язковими; готовність PS/SBAS від них не залежить. | Відкладено до закриття G01–G05; жодних неперевірених hotspot/forecast claims. |

## Єдиний план реалізації

Пріоритети впорядковані за залежностями. Після кожного етапу оновлювати цей файл лише за новим запуском/артефактом; відсутні дані позначати `BLOCKED`, а не замінювати синтетикою.

| ID / пріоритет | Завдання та залежності | Критерій приймання |
|---|---|---|
| A0 — DONE, 2026-12-02 | Native SBAS/Desktop інтегровані в P04; `pyproject`, CLI та package data узгоджені. | `373 passed, 6 skipped` у цільовій suite; wheel містить обидва engines, desktop UI/sample та ISCE2 DLL; усі `.py` звірені; ізольовані imports і `--help` трьох console entry points пройшли. |
| A1 — ACTIVE / P0 | Вирівняти contracts: native/MintPy prepared IFG, `insar-native-sbas`, `insar-monitor-desktop`, `safe_sbas`/`safe_ps`, hashes/receipts/quality fields. Desktop completion тепер перевіряє science disposition кожного product entry окремо від top-level job. Залежить від A0. | Тести round-trip/stream/export, строгі поля/дати/units/uncertainty, відмова при mismatch/partial/cancel; кожен завершений продукт має `NOT_VALIDATED`, доки G02/G04 не пройдені. |
| A2 — P1 | Закрити P1.1 TOPS: незалежно виміряти залишкові range/azimuth shifts до/після ESD на реальних спільних bursts; довести seam/burst continuity та multi-burst/multi-swath policy. Залежить від доступу до відповідних SLC/orbit/DEM. | Пороги та контрольні точки заздалегідь у протоколі; усі burst-boundary/ESD diagnostics зберігають source identity; no-data/no-stability дає reject, не нульову поправку; зовнішній review підтверджує критерії. |
| A3 — P1 | Повний ingestion: AOI/date/polarization → ASF і CDSE search/download → SLC stack; exact-orbit/DEM retrieval, вертикальний datum, checksum/cache/resume, сумісність orbit/subswath/burst/layout. Залежить від A2 і явно дозволених input/credential settings. | Replayable inventory усіх сцен/версій; точні орбіти та DEM vertical reference відомі; несумісний стек відхиляється до важких обчислень; запити/bytes/deadlines обмежені; live tests окремо opt-in. |
| A4 — P1 | Закрити підтримувану геометрію ISCE2: TOPS+ESD, deburst/merge в межах матриці, flat-earth/topographic removal, coherence/filter/unwrap, геокодування/masks, baseline, geometry/final prepared stack. Залежить від A3. | Реальні перевірені SAFE, числові незалежні residual/closure та коректність фазової конвенції; manifests містять grid/geometry/units/time basis/source hashes; unsupported swath/burst modes явно відхиляються. |
| A5 — P1 | PS продукт і сумісність: current PS engine, reference/APS/uncertainty, CSV/GeoPackage/GeoTIFF/map/time-series; окремо оцінити StaMPS parity. Залежить від A4. | Повторюваний контрольний стек; amplitude/phase/coherence/geometry masks і reference policy документовані; independent point/network checks; лише підтверджені режими позначені supported. |
| A6 — P1 | SBAS продукт: зібрати prepared IFG у Native SBAS (та MintPy HDF5 import/export bridge), QA time-series/velocity/covariance/coherence/closure; порівняти upstream MintPy без підміни. Залежить від A4. | Набір реальних IFG повністю відповідає inventory; pair graph/time basis/uncertainty/reference перевірені; результат узгоджується з upstream kernel у tolerance з документованими масками; незалежний control gate окремо пройдено. |
| A7 — P1 | Зв’язати G02/G04: розрізняти draft і frozen protocol, контролі, datum/covariance, collocation, reference stability та holdout; довести phase-centre tie для реального PS scope. Залежить від A5/A6, замороженої незалежно погодженої acceptance policy та виміряних геодезичних даних. | Schema-valid independent report; holdout не використаний у fit/reference; вертикальна/LOS модель та uncertainty propagation задекларовані; `PASS` тільки для незалежно прийнятого звіту. |
| A8 — P2 | Візуалізація/експорт і runtime: UI maps, pixel/point histories, AOI, masks, artifacts, cancellation, queue recovery. Local desktop уже є; production PG/PostGIS/object-store — лише окремо. Залежить від A1/A5/A6. | Browser smoke на Windows/Linux; map extent/nodata/date/reference/units перевірені; інвентар export має hashes/CRS/units; UI generation binding та local security regressions проходять. |
| A9 — P2 | Release: D08–D10/D23–D28 closeout, wheel/sdist, Windows installer/runtime, Linux package, supply-chain manifest. Залежить від A0–A8. | Чиста інсталяція з кожного артефакту; source→wheel file/hash comparison; deterministic CLI smoke; повні ОС-specific logs; всі заяви в README відповідають саме цим артефактам. |

### Межі заявленої підтримки

До проходження A2/A4 не заявляти acceptance для довільного multi-burst, multi-swath, real ESD, cross-swath merge чи raw L0. Поточний `safe_sbas` використовує наявний P04 per-burst SAFE stack та Native SBAS solver; зафіксований MintPy-kernel збіг є numerical regression evidence на підготовлених даних, не оцінкою абсолютної деформації. StaMPS parity, автоматична ASF/CDSE оркестрація, phase-centre tie та загальна наукова приймальня лишаються відкритими.

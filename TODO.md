# Наступні задачі InSAR Monitor

## Продуктивність кореєстрації, 2026-12-30

- [x] Повторно використовувати метадані SAFE, контрольні суми джерел і відбиток рушія в межах одного запуску. Об’єднати три ESD-запити до одного тайла з поверненням до окремих запитів за обмеження пам’яті.
- [ ] Виміряти час і пікову пам’ять на репрезентативному реальному стеку та незалежно перевірити наукові результати.

## Автоматичний інтерфейс AOI, 2026-12-29

- [x] Типово використовувати автоматичний ESD prior, допуск PairConfig 0,01 пікселя та спільну інверсію AOI та блокове виконання PS з типовими параметрами плиток. Ручні перемикачі доступні під F5.
- [ ] Перевірити спільний режим на реальних даних із незалежним контролем ESD та оцінкою стабільності опори.

## Виключення дат після відмови ESD

- [x] Показувати причини відхилення дат для кожної IW. Новий запуск без дат потребує явного вибору. Попередні запуски зберігаються.
- [ ] Перевірити виключення на реальних Sentinel-1 стеках із незалежним контролем точності.

## Діагностика SARVEX IW2, 2026-12-30

- [x] Виправити межі блоків ESD, фінальну перевірку R, розкладку амплітудних вікон і оцінку PS для WGS84.
- [x] Додати відомості про відбір та інструмент перегляду журналів `scripts/summarize_esd_runs.py`.
- [ ] Перевірити реальні пари на однаковій геометрії та незалежному фазовому контролі. Наукове приймання залишається заблокованим.

## Multi-IW v3, 2026-12-25

- [x] Блокувати спільну інверсію, коли істотне уточнення ESD не підтверджено незалежним виміром. Додано діагностику на рівні пар і повторну перевірку з готових кореєстрацій.
- [x] Показувати внесок IW у валідні комірки загорнутих IFG. Враховувати перекриття кількох burst однієї IW тільки один раз.
- [x] Перевіряти контрольні точки інверсії, повторно використовувати перевірені хеші лише в межах однієї задачі та відновлювати запис кешу DEM.
- [x] Звірити порядок обчислень Python з `orbitHermite.c` та порівняти вихідні HDF5 і маски на однакових синтетичних серіях.
- [ ] Перевірити на реальних стеках із незалежним контролем кореєстрації та опори. Виконати регресії й збірку на цільовій Windows.
- [Контракти та протокол v3](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-25_MULTI_IW_V3_UK.md)


## Спільна інверсія IW, 2026-12-25, v2

- [x] Додано режим однієї географічної інверсії PS або SBAS зі спільною відносною опорою та повторним використанням перевірених кореєстрацій.
- [x] Додано блокове формування DEM, перевірку ресурсів і окремі інверсії за відхилення фазового зв'язку.
- [ ] Перевірити фізичну стабільність опори, тотожність відбивачів, геометрію швів і зсуви на незалежних реальних стеках. Зберегти NOT_VALIDATED до проходження наукових перевірок.
- [Інструкція, тести та обмеження v2](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-25_MULTI_IW_V2_UK.md)

## Кілька IW та початковий DEM, 2026-12-25

- [x] Додано план прямокутної AOI, незалежні завдання IW для PS і SBAS та контрольовану мозаїку загорнутих IFG.
- [x] Додано підготовку Copernicus GLO-30 з EGM2008 і ручний режим. Обробка абсолютних висот PS залишається окремою.
- [ ] Перевірити реальні суміжні IW, ефективне покриття й опори, живі джерела DEM, ресурси великого стека та нову збірку Windows.
- [ ] Зберігати незалежні ряди, доки не підтверджено просторову опору, компоненти розгортання та ідентичність відбивачів.
- [Контракти, тести та обмеження](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-25_UK.md)

## Читання SAFE ZIP, 2026-12-24

- [x] Додано пряме читання ZIP_STORED, потокове читання DEFLATE і вибірковий кеш TIFF у проєкті.
- [ ] Перевірити Windows Portable/Setup, реальні ZIP64 від постачальника та витрати часу і диска на цільовому стеку.
- [API, перевірки та межі підтримки](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-24_UK.md)

## Карта перед кореєстрацією, 2026-12-22

- [x] Додано другу плитку з контурами вибраних burst, затемненням, уточненням AOI, вибором master і переглядом амплітуди.
- [x] Додано запуск кореєстрації в локальній черзі, перегляд і явне підтвердження результату перед продовженням PS або SBAS.
- [ ] Перевірити на реальному Sentinel-1 SAFE, включно з EOF, DEM, ESD і витратами диска. Повторити у Windows Desktop.
- [Контракт і перевірки](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-22_UK.md)

## Прямокутна область та перегляд кореєстрації, 2026-12-20

- [x] Додано межі WGS84 або індекси пікселів для локальних завдань SAFE PS і SBAS. Збережено повне перекриття для ESD.
- [x] З плитки суміщення можна відкрити готові пари, порівняти амплітуди й переглянути значення пікселя.
- [ ] Перевірити на реальному багатодатному SAFE з відповідною DEM та незалежними опорними даними. Повторити у Windows Desktop.
- [Опис і перевірки](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-20_UK.md)

## Вибір знімків проєкту — 2026-12-17

- [x] Підставляти завершений багатодатний ASF-набір у користувацьку форму PS/SBAS; пошук за прямокутником без буфера.
- [ ] Перевірити повний сценарій на реальному завантаженому наборі з DEM та обґрунтованими опорними точками.

## Audit fix follow-up A01–A06 — 2026-12-06

- [x] A01–A05: виправлено route scope, ASF swath/polarization handoff, ESD tolerance, bounded prepared-SBAS preflight і CDSE missing-token error; додано regression tests.
- [x] A06: додано offline actual-upstream SAFE integration fixture, completion/inventory checks та hook у exact Windows bundle runtime probe; local installed-runtime synthetic integration пройшла на `burst2safe 2.0.3`.
- [ ] A06: повторити acceptance у новому bundled runtime після Portable/Setup build. Поточний локальний Python/GDAL/PROJ stack не збігається з package manifest.
- [ ] Зібрати новий Windows Portable/Setup із чистого committed source SHA та пройти installed-runtime acceptance. Local builder відхиляє dirty worktree; build inputs Zig/NSIS/embedded Python/wheels ще не всі підготовлені.
- [ ] Залагодити `pip check` в окремому відповідному dev environment або задокументувати неповне dependency closure MintPy; поточний `.venv312` не має 15 залежностей встановленого MintPy 1.6.2.
- [ ] A07/A08/A09/A11 залишаються open: DEM/master/ESD automation boundary; stale wheel у `dist/`; pinned ASF conda lock; installer upgrade/repair acceptance.
- [x] A10: README, Windows quickstart, support matrix та implementation ledger розділяють поточне локальне дерево й попередній accepted artifact.
- Наукові статуси не змінювати: `scientific_readiness=NOT_VALIDATED`, `scientific_acceptance=false`. [Детальний closeout](reports/a01-a06-fix-closeout-2026-12-06/A01_A11_fix_closeout_UK.md).


## Продовження аудиту 2026-12-06 — SAFE auxiliary workflow і відкриті release gates

- [x] `scripts/check_project.py` пройшов у підтримуваному Python 3.12.16 venv на HEAD `a50c2aa`: залежності збігаються з pins, скомпільовано 322 Python-файли. Report: `work/project-check-github-a50c2-20261206.json`. Старий Python 3.11 venv не є визначеним dev environment.
- [x] Додано явний bounded POEORB шлях для локальних `safe_sbas`/`safe_ps`: Desktop checkbox і CLI `run-native-job --confirm-auxiliary-downloads`, перевірка ESA ZIP/EOF, manifest із SHA-256, повторне використання того самого EOF при resume та повний worker preflight після орбітальної підготовки. Трафік Sentinel SAFE не запускається автоматично.
- [x] Auto-POEORB preflight відділяє локальну metadata перевірку від точного geometry/ESD/resource preflight у worker. Unresolved auto-orbit input не можна включити до preregistered validation protocol; спершу потрібно зафіксувати EOF.
- [x] Mock-only focused route: **14 passed**; ширший native SAFE/Desktop regression: **109 passed** на Python 3.12.16 із коротким `basetemp`, який потрібен для Windows path length. ESA/Sentinel мережевих запитів не було.
- [x] `scripts/check_native_release_inputs.py`: **27/27** на HEAD `a50c2aa`. Report: `work/native-release-inputs-github-a50c2-20261206.json`; це перевірка source contract, не ASF runtime чи пакет.
- [x] На початку цього продовження GitHub `main` був на `114ecbf646cfb045f1d4289b448c8bc1382580fe`; Native SBAS, Native Desktop Windows і P0.4 пройшли на `a50c2aa` і `114ecbf` (runs `47629063006`, `47629062988`, `47629063042`). Пізніші runtime failures і виправлення зафіксовані нижче.
- [x] `.github/workflows/native-desktop.yml` тепер запускає ASF/POEORB tests і враховує їхні source paths.
- [x] Provisioning workflow для Portable/Setup закомічений у `114ecbf`: Windows job створює ASF runtime з pinned burst2safe 2.0.3, conda-forge GDAL/PROJ, explicit conda lock, ліцензіями, manifest і import smoke; Linux package job використовує артефакт із тим самим source SHA.
- [x] Переглянуто hosted failure [run 47629063114](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47629063114): pinned source checkout був shallow без tags, через що setuptools-scm сформував `0.1.dev1+gb5436cea7`, а перевірка очікувала release `2.0.3`. Локальне виправлення завантажує upstream tags/history, перевіряє точний `v2.0.3` tag і прибирає застарілий `nodefaults` channel warning.
- [x] Runtime runs [#39](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47630925778) and [#40](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47631965296): after tag resolution, `conda-pack 0.8.1` failed importing `pkg_resources`, absent from resolved `setuptools 84.2.1`. Bounded subprocess stderr exposed the cause; ASF build env now pins `setuptools<82`.
- [x] Runtime run [#41](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47632807572): Windows runtime build and upload passed; Linux packaging rejected `licenses/burst2safe/LICENSE` because its bytes differed from the pinned Git blob SHA-1. The follow-up reads and verifies canonical bytes from `git cat-file`.
- [x] Runtime run [#42](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47633837877): runtime build and LICENSE verification passed; Linux packaging rejected pip's `distlib/t32.exe` template. The validator narrowly allows known distlib launcher templates and checks their exact path, machine and PE format.
- [x] Runtime run [#43](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47634662460): Windows runtime passed; Linux packaging rejected pip's `distlib/t64-arm.exe` template after the x86 templates passed. The exact pip 26.3 source tree includes two ARM64 PE32+ launcher templates, now checked at their exact paths.
- [x] Runtime run [#44](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47635737162): pinned ASF runtime passed; packaging passed pip distlib templates and next rejected `setuptools/cli-32.exe`. The exact pip 26.3 and setuptools 81.0.0 source trees list the Windows launcher templates; the builder now checks all known non-x64 templates at their exact paths and with expected PE signatures.
- [x] Runtime run [#45](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47636619664): pinned runtime and all known pip/setuptools launcher-template checks passed; PE inspection then failed with `Unterminated PE name` without reporting the file. The next build adds payload-path context to PE parser failures.
- [x] Runtime run [#46](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47637450970): runtime and all other workflows passed; package PE inspection identified `asf_runtime/Library/bin/gdal.dll` as the parser failure. The PE name reader now searches within the containing section (up to 64 KiB) instead of the previous fixed 1 KiB and includes the RVA if a name is still unterminated.
- [x] Runtime run [#47](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47638614385): PE inspection passed, then the static import audit found unresolved DLL dependencies without listing them. The next builder change added a bounded import preview.
- [x] Runtime run [#48](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47639756420): detailed audit found 16 imports: eight Windows System32 DLLs and four optional MKL MPI BLACS backends requiring `impi.dll`/`msmpi.dll`. The next builder allows only those exact system DLLs and excludes the unused cluster backends while recording their hashes.
- [x] Package run [#49](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47640606415) passed runtime build, Portable ZIP, Setup, browser checks, install and uninstall on exact source `0e20a10401957f01dddfcc1cf88d88f9eca6c1c7`. Portable SHA-256: `c10755c1870de7d9ce990d3daef3960d3283c6f22a832e71307c2c476b645ae4`; Setup: `c4492553354d7395a6c8bc9c58ebc186ba6b1974b215a6405f24df27aaf271a0`; acceptance artifact: `85a6a2355e2eea6aeebf97ac2c6b3bfb6131e7c89be824dedbe1c34afa22bc64`.
- [ ] Після попередніх **14 focused** і **109 native SAFE/Desktop** проходжень локальний повтор ASF suite зупинився на Windows `WinError 5` під час доступу pytest до тимчасового кореня; assertion failure не зафіксований, але цього повтору не зараховую як нову перевірку.
- [ ] Numerical pilot залишається `BLOCKED_INPUTS_NOT_SUPPLIED`: потрібні реальний prepared candidate stack і geometry/time assets, candidate completion receipt, повний незалежний MintPy 1.6.2 export із reference receipt, а також заморожені owner policy та observation support. Метадані MintPy writer fixture не є reference product.
- Залишати `scientific_readiness=NOT_VALIDATED`, `scientific_acceptance=false`. Native SBAS рушій формує candidate; MintPy потрібен лише як незалежний SBAS reference для порівняння. Жодної кампанії, MintPy run або Sentinel SAFE download не виконувалося.
- Детальний стан і точні межі: [SUPPORT_EVIDENCE_MATRIX_2026-12-06_UK.md](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-06_UK.md).

## Release audit 2026-12-05 — package acceptance passed; numerical pilot open

- Implementation commit: `dec57bb2bdae214c724a6a3c7fcac15fbabb2521` on `main`, based on audited `4b92e0ef71da29e9def1189a59152abb5a17d741`.
- [x] R7-01: isolate MintPy adapter output and clean temporary artifacts on success and late failure.
- [x] R7-02 parser: accept integer/canonical decimal-string coordinate metadata and validate ranges/consistency. A metadata-only HDF5 fixture from the pinned MintPy 1.6.2 writer confirms integer inputs become string `REF_X`/`REF_Y`; fixture and hashes are retained. **Open:** validate a complete independent MintPy SBAS export in the exact package runtime.
- [x] R7-03: bind prepared primary input, manifest arrays, corrections and geometry assets to immutable protocol `/2`; verify hashes during bind, admission and worker execution.
- [x] R7-04: make preregistration an explicit unchecked-by-default choice; reject incomplete bindings; preserve bound JSON identity on resubmission; provide reset/example behavior.
- [x] R7-05: require exact scene ESD prior scope and positive selected adjacent-burst overlap before admission.
- [x] Source browser acceptance in Chrome: exploratory Fernandina and confirmatory protocol/A-B/viewer flows passed. Confirmatory inputs include a synthetic exact-time wrapper; this is not independent-reference evidence.
- [x] Full repository suite on Python 3.12.16 with pinned `h5py==3.15.1`: **1,981 passed, 21 skipped, 23 subtests passed** in 441.20s. JUnit evidence: `reports/validation-workflow-r7-20261205/pytest-full-py312.xml`. Focused desktop/input-inventory rerun: **7 passed, 55 deselected**.
- [x] Key R7 subset on Python 3.11 with pinned `h5py==3.15.1`: **10 passed, 22 deselected**.
- [x] Native release-source preflight: all **27 declared source inputs** present at `dec57bb2bdae214c724a6a3c7fcac15fbabb2521`.
- [x] Align the supported Python 3.12 dev venv and rerun `scripts/check_project.py`: **PASSED** with declared pins. A separate Python 3.11 venv still has stale `setuptools`/`tifffile`; it is outside `requirements-dev.txt`'s Python 3.12+ environment.
- [x] Build portable ZIP and Setup 0.3.0 with the pinned Linux CI toolchain and accept the exact artifacts on Windows for source `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac`; [workflow run 47576290445](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290445), [hash-bound evidence](reports/validation-workflow-r7-20261205/exact-package-acceptance-c3e254e.json). Windows acceptance passed install/uninstall, browser checks, portable and installed private runtimes, and the 22-test V4 matrix. The all-platform P0.4 validation passed in [run 47576290638](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290638).
- [ ] Complete all six prepared/SAFE/scene PS/SBAS comparison routes inside the exact artifacts with their private runtime. Acceptance currently covers bundled regression and a candidate-derived synthetic SBAS adapter/UI smoke route; it does not cover the full six-route matrix or an independent reference.
- [ ] Start the prepared-SBAS product/reference pilot only after the real input/reference and owner-frozen policy/support listed in [the manifest](docs/FIRST_NUMERICAL_PILOT_MANIFEST_2026-12-05_UK.json) are available. Current status: `BLOCKED_INPUTS_NOT_SUPPLIED`; no campaign comparison was run.
- Keep `scientific_readiness=NOT_VALIDATED` and `scientific_acceptance=false`. GNSS evidence builder remains outside the first product/reference campaign.

## Аудит кінцевого маршруту продукту 2026-12-04

- [x] **A03 — scene network normalization.** Canonical scene specs are idempotent: omitted defaults stay omitted, explicit SBAS pairs/connections survive, and scene PS keeps its measured reference-star network.
- [x] **A04 — multi-date ESD prior.** Validate the complete parent table, retain its canonical hash and evidence identity, and dispatch only the exact child-pair subset. Scene stacks record per-swath scopes, including different acquisition IDs.
- [x] **ESD overlap preflight.** ESD jobs are blocked before queueing unless selected matching adjacent bursts have positive within-acquisition sensing-time overlap. Geometry remains an explicit separate mode.
- [x] **A05 — PS product units.** Final PS sidecars describe `result.h5` in `mm` / `mm/year`; source-unit provenance and conversion lineage are retained.
- [x] **A06 — observation CSV.** Use the verified sidecar contract and hash-bound geometry path for prepared, SAFE, and scene-style products; preserve exact acquisition instants, selected identity, coordinates, reference, LOS, component and fit support.
- [x] Targeted regression run: **10 passed** on Python 3.12.16. This was a focused synthetic suite, not the full repository suite. Detailed scope and coverage limits: [SUPPORT_EVIDENCE_MATRIX_2026-12-04_UK.md](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-04_UK.md).
- [x] Keep `scientific_readiness=NOT_VALIDATED` and `scientific_acceptance=false`.

A03–A06/ESD і наступні V1–V4 зміни увійшли до main commit 8fe34f671c6db963c262552d42097f3e2686fc6a. Після його CI у checkout є локальні незакомічені виправлення для V4 та native SBAS. Реальне виконання scene SAFE/SLC стека не запускалося: scene coverage охоплює synthetic worker fixtures, idempotent admission, per-swath ESD scope та HTTP route.

## Native-product observation adapter V1 — 2026-12-04

- [x] Додати версійований bounded observation bundle для завершеного PS/SBAS продукту з точним product/receipt/data identity, хешами джерел і geometry/time contract.
- [x] Вимагати точний PS `point_id` або SBAS `row`/`column` для JSON/HDF5 bundle; заморожувати вибрані date labels та UTC instants у selection plan.
- [x] Видавати canonical JSON та HDF5 з того самого snapshot; зробити compatibility CSV похідним поданням цього bundle.
- [x] Позначати відсутню PS displacement uncertainty як `NOT_PROVIDED`; відокремлювати fit standard error від joint temporal covariance; переносити наявну SBAS uncertainty/covariance зі scope.
- [x] Виконати V1 endpoint acceptance для prepared, SAFE та scene-style PS/SBAS; перевірити JSON/HDF5/CSV parity, SBAS covariance round-trip і hash-change rejection. Цільові acceptance тести: 5 passed; prepared SBAS covariance rerun: 1 passed. Scene worker execution і real-data acceptance лишаються окремими відкритими межами.
- [x] Залишити scientific readiness `NOT_VALIDATED`; на момент закриття V1 наступний V2 comparison/report ще не починався.

## Product-bound comparison runner V2 — 2026-12-04

- [x] Додати `insar-comparison-request/1` і content-addressed `insar-comparison-report/1` із create-only записом та повторною перевіркою report hash. PASS, FAIL і BLOCKED зберігаються окремо від scientific readiness.
- [x] Реалізувати `PS_PRODUCT_NUMERICAL/1` через exact completed-job inventory та існуючі PS integrity verifier / `psinsar.validation.compare_results`. Admission вимагає exact UTC axis, grid/support, output units/sign, component datum, координати вибраних point IDs і policy freeze до candidate job submission.
- [x] Реалізувати `SBAS_PRODUCT_NUMERICAL/1` для hash-verified completed native SBAS продуктів: exact grid/time/sign/units/component datum, common pixel + epoch rebase, coverage/exclusions та bias/RMSE/max error для displacement і velocity.
- [x] Додати reproducible SBAS source/runtime fingerprint до run receipt і HDF5; перевіряти fingerprint у product verifier. Старі продукти без нього не проходять V2 admission.
- [x] Додати `GNSS_RELATIVE_LOS/1` adapter до чинного quality evaluator. Новий `insar-relative-los/2` вимагає engine SHA-256 та artifact source ID, а V2 перевіряє engine bytes через quality manifest; старий формат без цього лишається `BLOCKED`.
- [x] Цільовий синтетичний acceptance `tests/test_comparison.py`: **27 passed** — good/bad PS і SBAS references, несумісні grid/time/sign/datum, late policy, missing support, hash tampering та immutable report; GNSS v1 BLOCKED і v2 hash-bound PASS.
- [x] V3 CLI: `insar-monitor compare-products REQUEST --reports-dir DIR` запускає версійований JSON request і створює immutable report.
- [x] V3 desktop: вибір завершеного native candidate; для SBAS — другого native SBAS reference, для PS — незалежного PS reference descriptor з перевірним receipt. Policy/plan JSON і фонова queue action; чисельна робота не виконується в HTTP handler.
- [x] V3 desktop acceptance: `tests/test_comparison.py`, `tests/test_comparison_cli.py` та `tests/test_native_desktop.py` — **67 passed**. Локальний UI перевірено з completed PS fixture: показує незалежний PS reference descriptor, пояснення хешів, policy/plan та вимкнену submit-дію до заповнення descriptor. Scientific readiness залишається `NOT_VALIDATED`.
- [x] Не підвищувати scientific readiness: лишити `NOT_VALIDATED` / `scientific_acceptance=false`.

Детальний контракт і межі: [V2_COMPARISON_RUNNER_UK.md](docs/V2_COMPARISON_RUNNER_UK.md).

## Actual worker chain V4 — 2026-12-04

- [x] Перевірити реальний desktop queue/child worker для шести job kinds: prepared `sbas` і `ps`, `safe_sbas` і `safe_ps`, `scene_sbas` і `scene_ps`.
- [x] Для scene SBAS і PS пройти preflight → submit → worker completion → відкрити карту/піксель → observation bundle export; перевірити числові reference assertions та відхилення geometry tamper.
- [x] Перевірити PS standard і tiled на SAFE та scene маршрутах.
- [x] Перевірити resume завершеного native SBAS stage: валідний продукт зберігає receipt; модифікований HDF5 продукт відхиляється verifier-ом. Цей scope не є перевіркою recovery перерваного SAFE/SLC processing.
- [x] Два завершені SBAS worker jobs подано у comparison queue; перевірені збережений report і числовий `NUMERICAL_PASS`. `scientific_readiness` лишається `NOT_VALIDATED`, `scientific_acceptance=false`.
- [x] Локальний Windows acceptance-набір V4: **12 passed** на Python 3.12.16 з коротким `basetemp`; набір включає всі шість routes, PS standard/tiled, resume, map/export, tamper та comparison reports.
- [x] Додати до `native-desktop-acceptance.yml` V4 acceptance-набір для точного checkout SHA перед portable/NSIS package acceptance.
- [x] Hosted Windows package workflow 47385543876 зібрав portable/NSIS artifacts і пройшов V4 worker matrix на SHA 8fe34f6; package acceptance виявив повторне створення папки evidence, локальне виправлення — New-Item -Force.
- [x] Hosted P0.4 47385544216 і native desktop 47385544207 підтвердили єдине тестове падіння через очікування date-only при UTC instant. Локально виправлено helper фікстури зі збереженням UTC_DATE за замовчуванням; цільовий rerun: 3 passed.
- [ ] Native SBAS run 47385544315 побудував executables на Windows і Linux, але bundled real-data replay не пройшов: frozen package не містив Python source-файлів, потрібних engine fingerprint. Локально додано їх до bundle та обмежений stderr у failure log; hosted rerun ще потрібен.
- [ ] Опублікувати локальні виправлення окремим commit і повторити hosted package, desktop/P0.4 та native-SBAS workflows. makensis відсутній на локальному хості.
- [ ] Реальний non-holdout SAFE/POE/DEM pilot лишається окремим наступним scope; scientific acceptance не заявляється.

## Release follow-up 2026-12-03

- [x] Зібрати справжній Windows PS wheel із `pskernels.dll`, встановити поза source tree
  в ізольоване venv і виконати числовий native виклик. Artifact/report: Actions run
  [47064756017](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47064756017),
  wheel SHA-256 `caf88d029ab2644d5fe6683631587c4f4129bcedd8ca40722f464e410aa3f395`.
- [x] Зібрати й запустити Docker image та пройти P0.4 CI для Linux, Windows і macOS на
  commit `fdf54a9051badd5e77b2bfda11e5cfc0545ab37a`: Actions run
  [47077930746](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47077930746).
- [x] Пройти Windows hosted installer/portable acceptance на тому самому commit, включно з
  packaged numerical run, browser A/B, uninstall і збереженням user data: Actions run
  [47077930828](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47077930828).
- [ ] Перевірити повторне встановлення поверх чинної збірки. У робочому дереві додано
  NSIS update path, який допускає лише зареєстровану власну інсталяцію з manifest і
  uninstaller; його ще не зібрано й не прийнято, бо локального `makensis` немає.
- [ ] Почати R4 тільки з визначеного non-holdout локального SAFE/POE/DEM scope. У цьому
  checkout немає `work/native-desktop-inputs`; нові дані не завантажувалися.

## Аудит ядра C01–C05 — 2026-12-03

- [x] C01: посилити семантичну перевірку результатів/тайлів, потокову перевірку HDF5 і узгодженість datum/reference для компонентів.
- [x] C02: прибрати застарілу межу 256 епох, не прибираючи ресурсні caps; додати регресію 300 епох / 597 IFG.
- [x] C03: обрізати неповні multilook-клітинки узгоджено з геометрією та масками.
- [x] C04: вимагати типізовану capability і точне provenance-binding для reference comparison та real-corpus gate.
- [x] C05: додати конфігурований temporal-support preflight, перевірку унікальної впорядкованої осі дат, rank і попередній header scan.
- [x] Перевірити цільові suites: PS engine 311 passed / 6 skipped; native pipeline 41 passed; SBAS export + PS adapter 20 passed; real-corpus gate 13 passed. Синтаксис і git diff --check пройшли; повний root pytest у цьому increment не запускався.
- [x] Заморозити non-holdout S1A IW1/VV pair 2025-09-07/19, POE та ellipsoidal DEM і виконати bounded sample reads. Усі manifests та підсумки: docs/SUPPORT_EVIDENCE_MATRIX_2026-12-03_UK.md.
- [ ] Розібрати ESD_AMBIGUITY: виміряна чутливість вимагає max_abs_shift <0.00921489473 px, тоді як заморожений engine default дорівнює 0.1 px. Не звужувати bound після перегляду результату; потрібен незалежний prior/reference і попередньо задокументована політика.
- [x] Для ICU_TILE_MIXED_GAUGE на Tiles 1/5 встановлено, що єдиний +1-cycle outlier (320,1800) лежить у halo нового tile 5, поза його owner-core (row 320<384, column 1800≥1792). Overlap constraints тепер використовують лише owned core нового тайла проти prior extent; mixed offsets усередині owner-core лишаються fail-closed. `tests/test_icu_tiled.py`: 13 passed.
- [x] Повторити exact-input ICU на заморожених IFG/coherence/mask: 8/8 tiles, 0 mixed pairs, 428 accepted constraints, 24 seam-exclusion pixels, 1,679 gauge components, 474,868/1,610,000 valid pixels. Це локальна діагностика без незалежної приймальні; output не є scientific acceptance.
- [ ] Отримати pinned незалежний unwrap/phase reference для цієї пари й пояснити 1,679 gauge-компонентів (1,453 мають ≤100 px), 29.5% фазового coverage та 124,123 branch-cut pixels. Завершення ICU без mixed-gauge error саме по собі не кваліфікує результат.
- [ ] Повторно перевірити native pipeline suite на сумісному Windows temp/ACL середовищі: поточний запуск дав 59 passed, 1 failed, 15 subtests; єдине падіння — PermissionError під час створення HDF5 partial-файлу. Direct short `--basetemp` повтор уперся в Access denied ще до запуску test body.
- [ ] Зібрати pinned незалежні stage references і до повторного запуску заморозити межі для geometry, resampling phase, ESD, flattening, IFG/coherence та unwrap; прогнати exact-run evaluator.
- [ ] Окремо завершити real multi-date PS і SBAS/full-chain докази на non-holdout даних; цього парного SLC pilot недостатньо.
- [x] Залишити scientific_readiness=NOT_VALIDATED та scientific_acceptance=false.

Поточний source HEAD: 6f3c2f69b835657342238281b51cf07dd5f0c116 на main; зміни цього аудиту залишені локальними й не закомічені.

## Аудит стабілізації F01–F09 — 2026-12-02

- [x] Виправити спільну ідентичність map/log у Desktop, зберегти snapshot запиту для карти й точки.
- [x] Зберігати журнали PS окремо за attempt; створювати одного manager у lifespan і захищати каталог ОС lease.
- [x] Узгодити release source paths, Fernandina resource resolver, native wheel payload/tag і metadata-only imports.
- [x] Перевести PS IDs на точні signed int64 decimal strings у UI/API boundaries.
- [x] Прогнати browser A/B, process resume/lease, base-only API, engine regression і повний root pytest; занести фактичні результати та межі у `docs/SUPPORT_EVIDENCE_MATRIX_2026-12-02_UK.md`.
- [x] Виконати актуальні Windows native/wheel та installer/portable gates і Docker/P0.4; точні SHA, артефакти й межі наведені у [release follow-up 2026-12-03](#release-follow-up-2026-12-03). In-place update acceptance винесено в окрему незакриту задачу нижче.
- [x] Зберегти `scientific_readiness=NOT_VALIDATED` до незалежної geodetic/StaMPS приймальні.

## PS-InSAR Engine 0.2.0 integration, 2026-12-01

- [x] Vendor the supplied engine source under `third_party/`, package its
  unchanged `psinsar` Python modules in the application wheel, and retain its
  license, build scripts, data contracts and 308-test suite.
- [x] Run the supplied suite on this Windows host: 302 passed, 6 skipped
  because CMake is unavailable. Build and inspect a host wheel containing all
  20 `psinsar` package entries and engine source digest.
- [x] Add the fail-closed geographic scene to `psinsar.stack/1` adapter:
  explicit reference-star pairs, canonical phase sign, per-pixel signed DEM
  sensitivity, local UTM coordinates, source point IDs and true temporal SLC
  amplitude dispersion. Adapter validation is structural only.
- [ ] Run the enabled four-or-more epoch PS export on a real prepared scene
  and independently verify phase/baseline signs and candidate quality before
  treating the resulting stack as production-ready.
- [x] Persist local prepared-stack PS runs in SQLite and execute the bundled
  engine CLI under the existing process-tree supervisor. API supports list,
  status, events, logs, cancellation, checkpoint resume, and safe artifacts;
  completion stays separate from scientific status.
- [x] Add the PS workbench: prepared-stack selection by path, explicit
  spatial/space-time and kNN/CLAP-family choices, progress, cancellation,
  completed-run history/resume, sampled point map, per-point LOS series,
  quality/provenance and HDF5/CSV/GeoJSON downloads.
- [ ] Visually verify the browser flow and verify cancellation, resume, and
  application restart recovery on real SAR input with the real worker.
- [ ] Bundle a private runtime/worker into the actual Windows installer and
  validate it on Windows. StaMPS parity, real integrated-stack processing and
  independent geodetic validation remain open.

## Embedded engine integration, 2026-12-01

- [x] Include the supplied ISCE2 S1 Embedded 0.4.0 source, Windows DLL,
  single-swath/scene host adapters, upstream tests and release notices.
- [x] Verify Windows runtime DLL loading, S1C/D synthetic RAW-to-focus cases,
  host wheel contents, and the combined host/engine regression suite.
- [ ] Implement the durable application run/job contract and register the
  `isce2-s1` scene worker; expose status, progress and cancellation through API/UI.
- [ ] Add direct admission and downstream SBAS/MintPy validation for the
  engine's geographic `ifgramStack.h5` and `geometryRadar.h5` exports; StaMPS
  remains a separate unsupported workflow until its bridge exists.
- [ ] Build the private Windows runtime and actual application installer, then
  verify it on a clean Windows environment. A module wheel is not that installer.
- [ ] Run real SAFE/EOF/ellipsoidal DEM processing against predeclared,
  independent references before changing scientific readiness from
  `NOT_VALIDATED`; retain the S1C/D AUX, `azimuthTimeBias` and IPF parity gates.

Evidence and exact blockers: `docs/isce2_s1/HOST_INTEGRATION_REPORT_UK.md`.

## Наступний інкремент після аудиту 2026-11-29

На запит користувача реалізовано модулі offline geodetic validation core.
Готовий handoff: `docs/CODEX_GEODETIC_MODULES_READY_UK.txt`; вхідний контракт:
`docs/QUALITY_CONTRACT_UK.md`. Наведений нижче аудит описує стан до цього інкременту.

Поточні висновки: `docs/SCIENTIFIC_VALIDATION_AUDIT_20261129_UK.md`.
Виконувана послідовність роботи: `docs/CODEX_SCIENTIFIC_VALIDATION_NEXT_UK.txt`.
Нижчі записи про Calern, Польщу, Kyiv та ZEGV є історією окремих scopes;
їхні вимоги не слід автоматично об'єднувати в передумови одного SBAS-пілота.

- [x] Виправити ISCE2 reference date на native `YYYYMMDD`, шлях MintPy
  `inputs/ifgramStack.h5` та очевидне повторне використання evidence як holdout.
  Підтверджено локальними regression tests; native acceptance залишається відкритим.
- [ ] Верифікувати фактичні inputs/runtime/config при запуску нових адаптерів,
  додати контроль процесного дерева й bounded logs.
- [ ] Відновити portable evidence inventory наявного ZEGV stack і оригінальні
  missing helpers лише для вибраного workflow; зберегти первинні дані.
- [x] Реалізувати scoped scientific evaluator для normalized relative LOS change:
  повна joint covariance, перевірений manifest, frozen protocol, незалежні controls,
  обчислювані PASS/FAIL/INCONCLUSIVE/BLOCKED та CLI `validate-science`.
- [ ] Реалізувати витяг normalized inputs з HDF5/ISCE products із masks, units,
  sign, reference/operator metadata та виміряними uncertainty components;
  провести bounded native pilot і незалежно перевірити native phase evidence.
- [ ] Незалежно перевірити LOS у тому самому scope із datum/epoch/tie/uncertainty;
  зберігати `BLOCKED` або `INCONCLUSIVE`, якщо відповідного доказу немає.

## Історичні задачі та результати

> **Calern, новий прохід 2023, 2026-10-19:** отримано й перевірено бурст 2023-02-02 (187128/IW1/VV, орбіта 88) та POEORB. Виправлено розбір RFI XML і часової домовленості в дослідницькому завантажувачі; 4 перевірки пройдено. Сильний відгук біля передбаченої вершини: невиправлена різниця −0.0451/+1.3661 пікселя. Для переміщень потрібен числовий датований ряд відбивача/референса IGN, позначений як доступний за запитом. Лист підготовлено, не надіслано. `NOT_VALIDATED`; це не результат обробки двоепохового InSAR. Докази: `E:/project_insar/work/calern-validation-20261019/CALERN_PROGRESS_UK.md`.

> **Calern, надані PDF/LiDAR, 2026-10-19:** повністю прочитано 33 793 193 точки COPC LAZ; локальний файл узгоджується з обмеженою перевіркою заголовка на сервері IGN. Вилучено SINEX covariance 21×21 і побудовано локальну 1 м модель IGN69. Орієнтовний вплив заміни SRTM на LiDAR для наявної пари 2019-08-10/22: −0.001103 рад; поправку не застосовано. Це не закриває незалежний фазовий відлік, атмосферу та рух GRCC/референса на SAR-епохи. `NOT_VALIDATED`. Дані й 10 успішних перевірок: `E:/project_insar/work/calern-final-20261019/CALERN_REVIEW_UK.md`. Подальша робота обмежена Calern за вказівкою користувача; нових майданчиків не додавати.

Поточний стислий перелік готових можливостей: `docs/CURRENT_CAPABILITIES_UK.md`.

> **Оновлення наукової валідації 2026-10-17:** пізніший closeout-підсумок розширив STWK–ZEGV до трьох незалежних інтервалів (22.01–03.02, 04–16.04, 07–19.09), із головногілковими залишками +0.92, +0.51 і −8.55 mm LOS. Це завершує лише повторюванісну діагностику; `SCIENTIFIC_ACCEPTANCE: NOT_VALIDATED` лишається через відсутній CR-apex↔ARP tie, незалежну межу залишкової орбіти та SAR-only cycle resolution. Повна матриця: `../work/STWK_ZEGV_FINAL_CLOSEOUT_20261017_UK.md`.

- [ ] **P1.1 альтернативний фізичний validation track: STWK/CBW1, оновлено 2026-10-17.** Зведено чотири 12-денні інтервали: два січневі STWK–кандидатне фонове вікно (залежні через спільне 22 січня), квітневий і вересневий STWK–CBW1. Для прямого сезонного контрасту STWK–CBW1 залишки −1.48 і −7.35 mm LOS; сезонна різниця −5.87 mm становить 0.53 від RSS грубих формальних σ. Локальна 3×3 когерентність CR повторюється, широка 5×5 фазова мінливість у вересні більша; листя — можлива, але не доведена причина. Залишкову фазу кількісно наведено як сумарний nuisance gradient: −0.14 mm/km у квітні та −0.68 mm/km у вересні; окремий орбітальний член неідентифікований від атмосфери/фону: у квітні є лише 2 точки, а вереснева 3-точкова площина має нуль ступенів свободи. Водночас ізольований ефект заміни SAFE annotation orbit на застосований POEORB у STWK–CBW1 диференціальному фазовому контрасті становить +0.22 mm LOS у квітні та +0.008 mm у вересневому STWK–CBW1; для додаткового STWK–ZEGV вересневого baseline — +0.043 mm, а induced 3-точковий orbit-update gradient має норму 0.0024 mm/km (знаки за фазовою конвенцією; максимум серед 4 інтервалів — 0.45 mm). Це чутливість до оновлення орбіти, не повна залишкова орбітальна похибка. Картка STWK уточнює конструкцію: 2×90 cm CR, монумент–GCP 1.412 m, GCP–бетон 1.126 m; однак ARP-to-apex tie для кожного CR відсутній, тому абсолютна висота фазового центра лишається чисельно невідомою. Повторюваність — діагностична, не повне наукове приймання; `NOT_VALIDATED`. Нових SAR сцен не завантажено. Наступний доказ: локальна зйомка ARP і apex кожного CR з азимутом/нахилом та невизначеністю, плюс незалежний просторовий фазовий референс. Звіт: `../work/stwk-orbit-phase-center-repeatability-20261017-uk.md`; орбітальний розрахунок: `../work/stwk-orbit-solution-phase-diagnostic-20261017.json` і `../work/orbit_solution_phase_diagnostic.py`.

- [x] **P1.1 річне phase-contrast зіставлення польських відбивачів, 2026-10-15.**
  На вже наявних SAFE/EOF/DEM офлайн побудована S1A пара 2018-07-01 →
  2019-06-26 (360 днів). Для фіксованих CR01/02/04/06 утворено одноразово
  flattened IFG без ESD. Три незалежні міжточкові контрасти мають нев'язки
  −0.524, +1.035, +1.647 рад modulo 2π проти ground LOS; це +2.31, −4.57,
  −7.27 мм еквівалента LOS до супутника modulo λ/2. Ground ENU проєкцію уточнено точними
  EOF обох епох; зміна прогнозного LOS менша за0.008мм. Число повних циклів не визначене,
  а SNAP незалежно відтворив фази ISCE з різницею −0.047…+0.096рад при комплексній
  кореляції .9982–.9996. Ground residuals зберегли знак/масштаб, тобто перехресна
  реалізація не усунула незгоду. Результати не є прийманням фізичної точності;
  `scientific_readiness` лишається
  `NOT_VALIDATED`. Не завантажували решту мережі. Докази:
  `work/cburst19/physical-validation/annual-pair/annual-comparison.json`,
  `snap-isce-comparison.json` та
  `stage1-review-uk.md`.

- [x] **P1.1 інженерний етап закрито для затвердженого січневого набору,
  2026-10-13.** 11/11 епох зібрано у структурно валідовані SAFE; provenance,
  контрольоване відновлення, перевірка I/Q та вибіркове читання валідних вікон
  мають збережені докази. Це закриває інженерний обсяг затвердженого набору.
- [x] **P1.1 зовнішній геолокаційний контроль Париж/Calern пройдено в межах
  номінальної 7 м вимоги для двох S1A IW SLC сцен.** Epoch-adjusted залишки до
  IGN GRCC-404: 4,662 м і 5,588 м. Це перевіряє геолокацію на одному незалежному
  пункті, але двох дат недостатньо для оцінки системної 3σ статистики. На парі
  вікон сирцева комплексна повторюваність біля CR висока (5×5 coherence 0,950;
  72 локальні фонові вікна мають максимум 0,893). Це ще не точність фази після
  обробки. Локальний amplitude-chip NCC на вікнах 9–33 px стабільно оцінив
  shift для суміщення вторинної сцени приблизно -0,18 рядка / +0,16 пікселя
  (NCC 0,78–0,93); це повторюваність біля відбивача, не процесорний залишок і
  не приймання фази/ESD. ESD не тестований: в архівах по одному burst без overlap. Загальний
  `scientific_readiness` лишається
  `NOT_VALIDATED`, а P1.2 production processing заблокований. Шов N/A лише для
  sampled Kyiv AOI, що цілком належить burst 0. Докази й межі:
  `docs/P11_SCIENTIFIC_DECISION_20261013.md` та
  `work/paris-validation/calern-metadata-search/calern-complex-repeatability-20261014.json`;
  локальне суміщення:
  `work/paris-validation/calern-metadata-search/calern-subpixel-registration-20261014.json`.

- [ ] **Науковий follow-up: Calern phase/ESD benchmark.** Знайдена peer-reviewed
  робота про той самий Calern corner reflector, orbit 88 і 18 Sentinel-1 SLC
  дат (2018-11—2019-08); вона повідомляє local survey та фазову PS time series.
  Спершу звірити її supplementary date list і порівняльну фазову конвенцію.
  Для ESD підготовлено рівно 4 каталожно підтверджені сусідні IW1/VV burst-и
  187127/187129 для 2019-08-10 та 2019-08-22; cap 120 MB кожен / 480 MB разом.
  Завантаження ще не запущене: потрібна інтерактивна CDSE автентифікація у
  локальному PowerShell. План, звіт літератури й безпечний launcher:
  `docs/P11_EXTERNAL_CASE_STUDIES_20261014.md`,
  `work/paris-validation/calern-metadata-search/calern-esd-overlap-plan-20261014.json`,
  `work/paris-validation/calern-metadata-search/run_calern_esd_download.ps1`.
  Навіть успішний двосценовий ESD benchmark не дасть глобальної статистики й не
  замінить незалежну phase truth; загальний статус лишається `NOT_VALIDATED`.

- [ ] **Науковий follow-up: Rosamond, США — абсолютна геолокація.** Додано
  незалежний американський майданчик NASA/JPL з відомими координатами CR у IGS20,
  рухом пунктів та історією їх обслуговування. Зафіксований відкритий пакет
  OPERA COMPASS для S1A від 2022-10-16: рівно п'ять файлів (один SLC burst, EOF,
  DEM, burst map і CSV CR), сумарний ліміт 160 MB; MD5 за каталогом. Перед
  оцінкою залишків треба узгодити епоху/координатну систему, стан і орієнтацію CR.
  Пакет дає незалежний однодатний geolocation case, але не ESD і не phase truth.
  План і launcher: `work/paris-validation/rosamond-validation-plan-20261014.json`,
  `work/paris-validation/calern-metadata-search/run_rosamond_download.ps1`;
  148,985,192 байти п'яти файлів уже завантажено, усі п'ять MD5 збігаються.
  ZIP має дев'ять IW2/VV burst-ів на ascending relative orbit 64; абсолютні
  геолокаційні залишки ще не обчислено.
- [ ] **Науковий follow-up: Rosamond, США — overlap/ESD.** ASF підтвердив S1A
  повторні проходи orbit 64 з інтервалом 12 днів (2022-10-04/16); CDSE точно
  повернув IW2/VV burst-и 135522–135524 для обох дат. Для reference використати
  уже наявний 2022-10-16 SAFE; acquisition обмежений лише трьома secondary
  архівами від 2022-10-04, по 120 MB кожен / 360 MB разом, без full-scene SAFE.
  План і launcher: `work/paris-validation/rosamond-esd-overlap-plan-20261014.json`,
  `work/paris-validation/calern-metadata-search/run_rosamond_esd_download.ps1`.
  Потрібна інтерактивна CDSE автентифікація локально; overlap support, sample
  identity та ESD ще не перевірені.

- [x] **P1.1 діагностика Calern, 2026-10-13 (без приймання точності).** Для двох
  S1A IW1/VV сцен із незалежним пунктом IGN перевірено burst-local час за
  POEORB і повторюваний сильний пік-кандидат. Розбіжність ~78 рядків виникла через
  інтерполяцію parent-grid між перекривними burst-ами. RAF20 дає приблизну
  поправку 48,09 м і висоту контрольного пункту близько 1272,27 м у NGF-IGN69;
  однак найближчі annotation tiepoints розташовані за 9,4 км. Тому ~1,094 км
  різниці дальності не можна приписати локальній висоті або вважати похибкою
  геолокації: це непідтверджене порівняння розрідженої інтерполяції. IGS20 швидкість
  опорної станції GRAS перенесла вершину з епохи 2023.09 до сцен 2019 року; прогноз
  змінився менш ніж на 0,02 пікселя, а оцінений горизонтальний залишок становить
  близько 4,66 і 5,59 м. Це не калібрована оцінка точності;
  альтернативне sinc²-центрування змінило положення на 0,214 пікселя для 10 серпня
  при зміні вікна та на 0,012 пікселя для 22 серпня; тому субпіксельний центр
  пари не є модельно стійким. Відносне зміщення між датами відрізняється від
  спрощеного POEORB-прогнозу приблизно на 2,63 м у локальній горизонтальній
  апроксимації; це лише двосценова повторюваність, не абсолютна точність.
  Додаткова перевірка координат трьох IGN-маркерів відновила нормаль трикутника
  контрольних міток (азимут 262,01°, зенітний кут 35,70°): вона відрізняється від
  POEORB напрямку на 2,16° в обох сценах і узгоджується з орієнтацією orbit 88.
  Це підтверджує конструктивну орієнтацію. Вершина GRCC-404 є стандартною
  геометричною опорою фазового центра тригранного відбивача; сам відгук піка
  ще не відкалібрований точковою моделлю та повними поправками.
  ETAD для 2019 сцен недоступний; незалежна точність і повне наукове приймання
  не підтверджені, `NOT_VALIDATED` лишається. Звіти й локальні скрипти: `work/paris-validation/
  calern-metadata-search/calern-parent-annotation-review.md`,
  `calern-image-feature-annotation-vs-orbit-diagnostic.json`,
  `calern-peak-subpixel-fit.json`, `calern-reflector-orientation-vs-poeorb.json`
  (відтворюється `derive_calern_reflector_orientation.py`),
  `calern-control-epoch-propagation.json` (відтворюється
  `propagate_calern_control_epoch.py`),
  `calern-sinc-power-fit-sensitivity.json` (відтворюється
  `fit_calern_sinc_power_response.py`),
  `calern-repeatability-diagnostic.json` (відтворюється
  `compare_calern_repeatability.py`).

- [x] **P1.1 погоджене отримання XML та precise orbits, 2026-10-12.**
  Завантажено та перевірено 10 погоджених ASF XML-анотацій; 11 ESA POEORB
  архівів мають коректну структуру й вектори, що охоплюють час зйомки. 41 запит,
  76,113,494 байти відповідей, у межах 60 запитів / 408 MiB. Точна інвентаризація
  burst-URL показала 16/22 доступних XML; ще 6 анотацій потрібні для складання
  всіх burst SAFE. Наукові ворота лишаються відкритими. Звіти:
  `work/p11-metadata-acquisition-20261012.json`,
  `work/p11-burst-xml-inventory-20261012.json`.

- [x] **P1.1 observed amplitude correspondence, 2026-10-11.** Added bounded
  real-valued normalized window search with explicit annotation masks, ambiguity
  and boundary reporting, reverse search and same-index controls. Zero amplitude
  is preserved as valid data when annotation support is valid. Final AOI controls:
  9/9 windows searchable at both 33x65 and 49x97; reverse return 9/9 and 8/9.
  Maximum additional integer shifts are one pixel. Same-index control has near-zero
  median NCC; model-predicted median NCC is 0.351/0.303. Sparse overlap: 24/30
  windows searchable; within-epoch burst matches have varying residuals and remain
  insufficient for independent continuity or phase acceptance. 31 targeted tests
  passed. Evidence: `work/p11-observed-amplitude-summary-final-20261011.json`.

- [x] **P1.1 third real ASC epoch and live TIFF resume, 2026-10-11.** Acquired
  only two S1B IW2/VV bursts for Jan-13, reused Jan-01 inputs, assembled and
  structurally validated a same-platform Jan-01/Jan-13 pair. Deliberate TIFF
  interruption resumed from 8,398,431 bytes via HTTP 206. Actual body bytes
  324,044,348 / 805,306,368 cap; 25/32 requests. All 77,873,120 new assembled
  complex samples equal downloaded sources, zero mismatches. Evidence:
  `work/controlled-third-epoch-20261011-73aad3b91d4348a4b71abd94f32aca54/result.json`.
  This is source-to-assembly preservation, not new parent-SLC equality or phase
  acceptance. Three ASC dates now available; full planned ASC/DESC layout remains
  incomplete. Ledger: `work/p11-closeout-ledger-20261011.json` (5 passed / 4 open).

- [x] **P1.1 ISCE2 metadata-only SAFE read, 2026-10-11.** ISCE2 2.6.5
  `Sentinel1.parse()` read both retained Jan-01/Jan-13 S1B IW2/VV SAFE
  annotations and manifests with their already cached precise EOFs (9 and 8
  orbit vectors). Neither measurement TIFF was opened; zero SAR samples were
  read and no network or new download occurred.
  Annotation-orbit fallback alone is blocked by unresolved native symbol
  `orbit2sch_`; the retained EOF path succeeds. This validates metadata parsing,
  not TIFF compatibility or processing. Evidence:
  `work/isce2-safe-metadata-20210101-20261011.json` and
  `work/isce2-safe-metadata-20210113-20261011.json`; ledger remains 5 passed /
  4 open scientific gates, P1.1 OPEN / NOT_VALIDATED.

- [x] **P1.1 bounded ISCE2/GDAL TIFF reader check, 2026-10-11.** Read three
  32×8 windows from each already cached Jan-01/Jan-13 TIFF using read-only GDAL
  in the ISCE2 WSL1 environment. Both opened as one-band CInt16 rasters
  (25,820×3,016); 1,536 values were requested. GDAL reports full-width one-row
  blocks, so up to 24 complete rows per TIFF (619,680 complex values) may have
  been decoded; physical disk bytes were not measured. No full scan, stack or
  download. This checks selected payload access only. Evidence:
  `work/isce2-safe-window-read-20261011.json`.

- [x] **P1.1 finer AOI support estimate, 2026-10-12.** Recomputed annotation
  support on a 5 m grid for the already validated Jan-01/Jan-13 pair. All
  164,000 sampled AOI centres were located and supported in both dates; each
  maps to burst 0. No TIFF pixels or network were used. This is denser sampled
  evidence, not exact area coverage; the AOI acceptance gate remains OPEN.
  Evidence: `work/kyiv-pilot-2km-aoi-support-5m-20261012.json`.

- [x] **P1.1 1 m AOI support audit, 2026-10-12.** Evaluated 4,100,550
  projected grid centres in the Jan-01/Jan-13 AOI. Both annotations located
  and supported every centre; all were mapped to burst 0. Annotation-only;
  no TIFF pixels, network, or stack. This reduces sampling gaps to under 1 m
  but does not prove exact area coverage or geolocation accuracy. The AOI gate
  remains OPEN. Evidence: `work/kyiv-pilot-2km-aoi-support-1m-20261012.json`.

- [x] **P1.1 approved January TIFF acquisition, 2026-10-12.** Acquired the
  16 missing burst TIFFs for the planned 22-file January layout and verified
  their local SHA-256 receipts offline. TIFF payloads total 2,405,875,872
  bytes; all acquisition response bodies total 2,405,905,136 bytes under the
  2,406,000,000-byte cap (94,864 bytes remain). The final file resumed from
  its validated checkpoint. Evidence: `work/p11-authorized-layout-tiff-acquisition-20261012-retry10.json`;
  closeout: `work/p11-closeout-ledger-20261012.json` (6 passed / 4 open).
  These TIFFs are cached, not assembled or independently validated for phase,
  coverage or scientific readiness.

- [x] **P1.1 common model ground to secondary radar mapping, 2026-10-10.**
  Mapped 30 retained reference ground-model points into the secondary radar grid
  using original EOF vectors and parent range/timing metadata. Median offsets
  from identical indices: -7.3935 rows / +99.5808 columns. 27/30 points have valid
  neighboring secondary samples; this sparse count is not an AOI coverage rate.
  Forward/inverse horizontal closure max 0.00212 m; zero-Doppler residual max
  1.54e-7 m. Evidence: `work/common-ground-radar-mapping-v2-20261010.json`.
  This diagnoses grid correspondence assumptions, not observed image registration,
  displacement, phase quality or independent accuracy. P1.1 remains OPEN.

- [x] **2026-10-10: original-parent overlap grid and range-time audit.**
  Inspected the retained full-parent IW2/VV annotation subtrees for all four
  selected burst sides (reference parent bursts 2/3; secondary parent products
  burst 8/0). Their grids contain 10/10/10/12 azimuth rows, respectively, but
  no node falls inside any selected overlap row interval. At the 631 compared
  range samples, start-node range-time corrections are identical between paired
  bursts at the stored 1 us annotation timestamp resolution; nominal row-time
  residuals are about 1.7 ns, below that resolution. This supports timing
  consistency in the metadata, not physical ground correspondence. No
  interpolation across the burst seam or processing settings was used.
  Evidence: `work/snap-windows-pair-20261009/parent-annotation-overlap-grid-20261010.json`,
  `parent-annotation-range-time-20261010.json` and their read-only scripts.

- [x] **2026-10-10: independent SAFE-grid overlap geolocation feasibility.**
  Parsed each date's annotation independently and compared nearest-time burst
  rows over the common range interval. The reference grid has only azimuth
  nodes at lines 0/1508/3016; the secondary has 0/1507/3016. Grid-node time
  offsets from a continuous line clock reach about -0.343 s at reference line
  1508 and -0.687 s at line 3016 (secondary: about -0.687 s at line 3016).
  Naive global-grid interpolation produces apparent 2.06–2.24 km separations,
  but those values are invalid because the sparse grid crosses burst timing
  structure and cannot resolve the overlap rows. SAFE annotations therefore
  do not provide an independent overlap correspondence check here. This is an
  evidence limitation, not a measured ground mismatch or processing defect.
  Evidence and reproducible script:
  `work/snap-windows-pair-20261009/annotation-overlap-geolocation-20261010.json`
  and `work/snap-windows-pair-20261009/audit_annotation_overlap_geolocation_20261010.py`.

- [x] **2026-10-10: cross-epoch duplicate-overlap FM control.** Compared
  `master * conjugate(slave)` at the same 74,374 common finite nonzero pairs
  in the retained crop before/after aligning reference FM records to parent
  indices 2/3. Normalized complex coherence between paired duplicate IFG
  samples changed 0.670396→0.638611; unit-phasor concentration changed
  0.149703→0.131036. Thus the FM-only control does not improve cross-epoch
  duplicate-overlap consistency either. This is a same-grid, reference-row
  diagnostic without independently validated ground correspondence or an
  acceptance threshold. Evidence:
  `work/fm-aligned-control-20261010/cross-epoch-overlap-comparison.json`;
  reproducible script: `scripts/compare_fm_control_interferogram_overlap.py`.


- [x] **2026-10-10: isolated SNAP reference FM alignment control.** Copied
  reference orbit DIMAP locally, retaining only original FM records 2/3 as
  cropped records 0/1; secondary, orbit, DEM, interpolation and crop settings
  stayed the same. All 16 copied data files passed SHA-256 equality checks.
  SNAP completed with exit 0 in 20.31 s after repairing DIMAP sibling-data/grid
  paths (two earlier initialization failures preserved). Original metadata
  and raster products are unchanged. On 74,445 common finite nonzero overlap
  pairs, baseline/control complex coherence is 0.05697357/0.05656260 and unit
  phasor concentration 0.00557382/0.00620646. Median/p99 wrapped master phase
  change is 0.45117/0.58105 rad; relative master amplitude L2 change is
  6.86e-8. Reference FM alignment alone does not restore coherent duplicate
  overlap in this crop. This is not cross-epoch or ground-geometry validation.
  Evidence: `work/fm-aligned-control-20261010/comparison.json`, prepared graph,
  execution-v3.json, input-copy-integrity.json and preserved logs. Reproducible
  comparison: `scripts/compare_fm_alignment_control.py` (bounded read_bytes;
  avoids unstable memory-mapped raster access in the current environment).
  Next unresolved direction: separate phase convention/model assumptions
  from independent pixel/ground correspondence; no new acceptance threshold.


- [x] **2026-10-10: parent-to-cropped SAFE metadata audit.** Retained reference
  parent XML has nine IW2/VV bursts; diagnostic SAFE retains parent indices
  2/3 as 0/1. Burst time and valid-sample arrays match exactly; only byteOffset
  differs among burst leaf fields. Lines/samples per burst, azimuth interval,
  slant-range time, range sampling rate and radar frequency match. The entire
  11-record FM list is preserved; its crop-index records 0/1 differ from
  parent-index records 2/3. The cropped DC list has four records instead of
  eleven; its first two records exactly match parent DC records 2/3 including
  nested coefficients. This identifies metadata indexing asymmetry, not an
  established phase defect: earlier FM 0/1 versus 2/3 experiments did not
  establish stable overlap coherence. No processing settings were changed.
  Offline evidence: `work/parent-burst-metadata-index-audit-20261010-v2.json`;
  reproducible script: `scripts/audit_parent_burst_metadata.py`.
  Absolute ground correspondence and cross-epoch phase remain open.


- [x] **2026-10-10: live exact parent-SLC equality for four selected bursts.**
  All three parent products completed live range comparison. A final aggregation
  KeyError (`lines` absent from catalogue records) was corrected; the final
  report was recovered offline from the preserved completed-product checkpoint.
  Reviewed burst identities, payload counts and retained TIFF SHA-256 were
  rechecked. Exactly 155,767,352 expected complex I/Q samples were compared;
  zero mismatches. Measurement responses: 4,165,749,316 bytes; all requested
  range responses/budget: 4,166,468,439 bytes, below the 5.59 GB cap.
  Evidence: `work/parent-slcs-two-pass-20261010-v3.json` and original
  `work/parent-slcs-two-pass-20261010-v3.partial.json` (preserved).
  Finalizer tests reject missing/duplicate bursts, wrong counts and changed
  source hashes. 34 direct offline checks passed (pytest unavailable):
  `work/parent-final-summary-checks-20261010.json`.
  This proves equality only for these four IW2/VV bursts. Geolocation, overlap
  correspondence, phase quality and InSAR readiness remain independently open.


- [x] **Parent-SLC bounded range retries (2026-10-10).** User v2 live run
  stopped with ConnectionError during metadata streaming (last checkpoint
  805,306,368 measurement bytes). Range GET/body reads now retry transient
  connection, timeout and chunked-body failures twice, after 2/4 seconds,
  without advancing or feeding incomplete bytes to DEFLATE. Responses are
  closed before retry; validation/security/budget failures are not retried.
  Each requested range reserves its full byte count before sending, including
  failed attempts, under the existing 5.59 GB total limit. 31 direct offline
  checks passed; evidence: `work/parent-range-retry-checks-20261010.json`.
  Existing partial reports remain diagnostic; a terminated run restarts with
  a fresh output path. No real parent-SLC equality result exists yet.

- [x] **Parent-SLC split I/Q samples (2026-10-10).** Live user run reached
  sample comparison, then exposed arbitrary DEFLATE block boundaries inside
  complex samples; no equality result was produced. The comparator now retains
  at most three pending bytes per burst, checks contiguous input and compares
  each complete four-byte I/Q sample exactly once. First-mismatch coordinates
  include carried bytes correctly. 26 direct offline checks passed, including
  all byte alignments, chunk sizes 1..9, split mismatches, gap rejection and
  an end-to-end two-pass case with unaligned output/range blocks. Evidence:
  `work/parent-two-pass-split-samples-checks-20261010.json`.
  Existing partial reports are preserved; retries require a new output path
  and restart both passes. Real parent equality remains open.

- [x] **Parent-SLC trailing TIFF directory: two-pass reader (2026-10-10).**
  User authorized up to 5,590,000,000 total response bytes. Measurement reads
  are additionally capped at twice the reviewed compressed members
  (5,587,927,536 bytes). First pass retains only a 16-byte header and a bounded
  16 MiB metadata window around the first TIFF directory; missing bytes are
  rejected, never fabricated. Second pass compares selected raw I/Q rows.
  No complete measurement TIFF or compressed member is written to disk.
  Separate metadata/sample progress is retained in diagnostic checkpoints.
  22 offline test functions passed by direct execution in burst2safe Python
  (pytest unavailable), including trailing directory, mismatch, ZIP CRC,
  annotation shape, authorization and transfer budgets. Evidence:
  `work/parent-two-pass-offline-checks-20261010.json`.
  Live sample equality remains open; run from the user's token-configured shell.

- [x] **Parent-SLC comparison: pinned CloudFront redirect (2026-10-10).**
  Allowed only `dy4owt9f80bz7.cloudfront.net`, observed in the user's ASF
  datapool redirect. HTTPS/default port and no URL credentials are required.
  Other CloudFront tenants remain rejected; authorization stripping and
  byte-range limits are preserved. All 12 test functions in
  `tests/test_parent_slc_burst_compare.py` passed via direct offline execution
  in `C:\Nick\envs\burst2safe\python.exe` (pytest unavailable). No live
  download or parent sample equality is established by this change.

- [x] **P1.1 follow-up: overlap geolocation evidence boundary.** Reference
  annotation contains 63 geolocation nodes at only stored rows 0, 1508, 3016
  (21 range nodes each). Compared overlap rows are first 1366..1483 and second
  1533..1650; no direct geolocation grid row occurs inside either interval.
  Range-dependent grid time span is about 0.000201 s and is explicitly retained.
  Shared interpolation/nearest burst-centre times cannot independently verify
  duplicate-overlap pixel correspondence. This absence is an evidence gap,
  not proof of invalid imagery or an ESD defect. Independent orbit/range-Doppler
  or separately justified source geometry remains open. Evidence:
  `work/snap-windows-pair-20261009/overlap-geolocation-evidence-20261009.json`.
  No scientific gate or processor setting changed.

- [x] **P1.1 follow-up: overlap scatter across processor stages.** Reused
  integrity-checked nearest-time mapping and compared back-geocoded, ESD-corrected
  raw reference*conjugate(secondary), and flat-Earth-subtracted IFG. On the
  same 74,374 common finite nonzero pairs, wrapped RMS differences are
  1.449507 / 1.445728 / 1.445505 rad, respectively. Broad scatter is already
  present before ESD; this diagnostic does not identify physical cause or
  establish that pair geometry/gauge is correct. Per-epoch phase and exclusions
  are also retained. Evidence: `work/snap-windows-pair-20261009/`
  `overlap-processing-stages-20261009.json` and read-only reproducible script.
  No processor settings, data arrays, acceptance thresholds or scientific
  readiness gates changed; further independent correspondence remains open.

- [x] **P1.1 follow-up: measured nearest-time burst-overlap IFG phase.**
  Reference annotation nearest-time pairs in range columns [10939,11570),
  overlapping valid rows: 74,374 finite nonzero pairs; 84 zero pairs excluded,
  no nonfinite pairs. Wrapped phase(second)-phase(first): circular mean
  +0.0404569 rad, RMS about zero 1.44550 rad, p99 absolute 3.07808 rad;
  unit-phasor concentration 0.324057 (not SAR coherence). Broad scatter is
  retained without scientific acceptance. Overlap is outside user AOI in
  azimuth; only range-column span matches. Pair geometry, secondary validity,
  deramp/resampling gauge and parent-SLC equality remain independently
  unvalidated. Evidence: `work/snap-windows-pair-20261009/burst-overlap-phase-20261009.json`.
  Windows phase/deburst tests: 28 passed.

- [x] **Windows launcher failure contracts and quick start.** Added
  root `START_WINDOWS_UK.md` with launch/stop, occupied-port and missing-Python
  instructions and actual feature boundaries. Launcher checks required source
  files and localhost port availability before starting. Three native Windows
  tests confirm missing Python, occupied port and out-of-range port fail
  explicitly. Evidence: `work/windows-launcher-errors-20261009.xml`.
  Port preflight does not remove the race before Uvicorn bind; Uvicorn failure
  still returns a nonzero exit. No system execution-policy changes or new
  dependency installations. Clean-machine setup remains unvalidated.

- [x] **Windows package isolation and launcher.** Installed the offline
  wheel into a separate work folder; explicit source-fallback prevention
  confirms API import from the installed package. Health/UI/report JS return
  200 and unfinished processing remains 501. Added `scripts/start_windows.cmd`
  and `.ps1`: choose local venv or explicit PythonPath, bind localhost only,
  validate dependencies and keep server in the terminal for Ctrl+C shutdown.
  CMD wrapper uses process-scoped execution policy; system policy unchanged.
  Actual launcher tested at 127.0.0.1:8057 then stopped. Evidence:
  `work/package-check-20261009/installed-package-validation.json` and
  `work/windows-launcher-validation-20261009.json`. Existing dependencies reused;
  clean-machine installation and scientific accuracy remain unvalidated.

- [x] **Accumulated Windows regression and package validation.** Full
  Python suite: 477 passed, 3 opt-in/unsupported checks skipped (17.17 s),
  evidence `work/full-regression-20261009.xml`. Wheel built offline with
  existing bundled setuptools/wheel because runtime venv lacks build backend;
  no runtime dependencies changed. New raster modules, CLI and report-viewer
  assets match source bytes inside wheel; direct wheel import and diagnostic
  CLI help pass. Evidence: `work/package-check-20261009/validation.json`.
  This is native Windows code/package validation, not clean-machine setup,
  independent SAR accuracy, Linux/macOS CI or deployment acceptance.

- [x] **P1.1 follow-up: bind UI integrity evidence to the loaded report.**
  Local viewer accepts an optional verify-raster-report JSON and compares its
  report_sha256 to SHA256 of the exact loaded report bytes using Web Crypto.
  Unknown statuses, mismatched digest and inconsistent checks fail. Changing
  the report clears verification state; async selections cannot attach stale
  results. UI labels verification as historical, not current file rehashing
  or scientific accuracy. Native Windows Chrome real paired reports pass,
  no page errors or HTTP requests. Evidence: `work/diagnostic-verification-view-20261009/`.
  JavaScript contracts: 16 assertions passed.

- [x] **P1.1 follow-up: local diagnostic report viewer.** Existing local UI
  now imports a bounded raster-support JSON file in the browser and displays
  AOI/signal/zero-amplitude/NoData counts with explicit grid and scientific
  limitations. Counts and raster dimensions must reconcile; unknown report
  types, invalid counts and unsupported grid status are rejected. Text is
  rendered using textContent; the report is not uploaded or interpreted as
  current-file integrity verification. Existing metadata search is preserved.
  Native Windows Chrome: real report rendered (40,995 signal / 7 zero / 0
  missing), invalid report rejected, no page errors or HTTP network requests.
  11 JS assertions passed. Screenshot and fresh browser validation:
  `work/diagnostic-view-20261009/`. Python SAR/API runtime remains unchanged.

- [x] **P1.1 follow-up: raster report input verification.** Added
  `verify-raster-report REPORT --input-root ROOT --output VERIFICATION`.
  Bounded raster diagnostic evidence (.img/.hdr/.json) is rehashed only inside
  explicitly supplied roots; changed/missing files get per-input reason codes
  and a nonzero CLI exit. Reports and evidence cannot be overwritten by the
  verification output. Hash matches do not authenticate an editable report or
  establish transitive processor/scientific validity. Real exported-mask
  diagnostic: all three input hashes match. Evidence: `work/snap-windows-pair-20261009/`
  `raster-report-verification-20261009.json`. Windows: 48 targeted tests passed.

- [x] **P1.1 follow-up: explicit raster NoData contract.** Raster command
  now honours ENVI `data ignore value` and optional `--signal-nodata` /
  `--phase-nodata`; conflicting declarations fail, signal flags 0/1 cannot be
  NoData, and undefined values still fail. Missing signal inside AOI produces
  an INCOMPLETE diagnostic and separate counts; finite phase sentinels are
  excluded from usable numeric support. NaN declarations serialize as strings.
  GDAL WGS-84 north-up UTM map info with implicit metre units is supported only
  with matching verified metric CRS. Exact affine checks remain unchanged.
  Real exported mask converted to float32 ENVI: 40,995 signal-present, 7 zero
  amplitude, 0 inside NoData, 2,882 outside NoData=255. The GDAL header rounds
  affine origins during serialization; its own explicitly declared grid is
  retained, rather than accepting a mismatch against the original SNAP grid.
  Evidence: `work/snap-windows-pair-20261009/cli-exported-mask-nodata-20261009.json`.
  42 native Windows raster/CLI tests passed; no scientific acceptance claim.

- [x] **P1.1 follow-up: ENVI metadata grid alignment.** Raster diagnostic
  command now checks available map info and WKT against the declared CRS and
  affine transform; optional `--require-georeferencing` rejects missing header
  georeferencing. Supported contract: north-up WGS84 UTM in metres, fractional
  one-based tiepoints. Pixel/half-pixel shifts, wrong zone/CRS, malformed or
  duplicate metadata, mixed missing/present metadata and unsupported rotation
  are rejected. Metadata-free legacy use remains explicitly labelled
  CALLER_DECLARED_NOT_VERIFIED. Real mask/phase headers pass strict mode:
  ENVI_HEADER_GRIDS_MATCH_DECLARATION, 40,995 signal-present / 7 zero amplitude.
  Evidence: `work/snap-windows-pair-20261009/cli-raster-grid-verified-20261009.json`.
  30 native Windows raster/CLI tests passed after UTF-8 fixture correction.
  Header consistency does not establish independent physical geolocation.

- [x] **P1.1 follow-up: reusable offline raster support CLI.** Added
  `raster_diagnostics.inspect_raster_aoi_support` and CLI
  `inspect-raster-aoi-support SIGNAL_ENVI GRID_JSON --phase-band PHASE_ENVI
  --output REPORT_JSON`. The declared grid requires exactly aoi/crs/geotransform;
  binary signal flags must be 0/1, input sizes are bounded and hashes retained.
  Phase zero and zero complex amplitude are counted separately. Optional phase
  dimensions must match; alignment/provenance is explicitly caller-declared.
  Real Windows CLI report reproduces 41,002 AOI centres, 40,995 signal-present
  and 7 zero amplitude. Evidence: `work/snap-windows-pair-20261009/`
  `cli-raster-aoi-support-20261009.json`. 20 raster/CLI tests passed.
  This is offline diagnostic access, not automatic processing or scientific
  acceptance; approved ISCE2 chain and P1.1 scientific boundary remain open.

- [x] **P1.1 follow-up: canonical raster AOI membership.** Added bounded
  `raster_support.aoi_pixel_centre_mask`: strict WGS84 polygon membership,
  hole exclusion, all six affine coefficients including rotation, validated
  CRS/geometry and a 16-million-cell allocation cap. It does not certify SAR
  phase validity or geographic accuracy. The real retained TIFF gives 41,002
  centres using both original GDAL rectangle logic and the canonical helper;
  membership differences are zero, including comparison to the exported
  signal mask. Historical 41,001 was assigned by finalize_aoi_quality.py from
  a coherence comparison; that comparison's upstream count remains unverified.
  Historical reports preserved. Evidence: `work/snap-windows-pair-20261009/`
  `aoi-membership-reconciliation-20261009.json`. Windows: 38 tests passed.

- [x] **P1.1 follow-up: propagated diagnostic complex-signal mask.** Native
  SNAP BandMaths -> nearest-neighbour Terrain-Correction -> AOI Subset ran
  successfully (exit 0, 17.813 s). Source I/Q is audited finite, so mask 1
  denotes nonzero complex amplitude, 0 zero amplitude. Repeated phase and
  coherence match the retained 212x207 TIFF exactly (0 component mismatches).
  Current AOI membership: 41,002 centres, 40,995 signal-present, 7 zero
  amplitude; 2,882 outside-AOI centres get explicit NoData. New immutable
  diagnostic exports: `user-aoi-complex-signal-mask.tif` (0/1/255 NoData)
  and `user-aoi-phase-coherence-signal-masked.tif` (NaN NoData), under
  `work/snap-windows-pair-20261009/`. Both were read back and checked.
  Evidence: `aoi-signal-mask-export-20261009.json`. Process freshness guard
  corrected to inspect files recursively, excluding the vector_data folder;
  original status preserved. This is signal presence, not a scientific
  quality/layover/shadow mask, geographic accuracy or deformation validation.

- [x] **P1.1 follow-up: AOI zero provenance and GeoTIFF semantics.** All 41,000
  annotation-grid sampled source/target I/Q components match. The 12 zero
  centres represent 10 unique pixels and are already zero before Deburst:
  six centres have zero corrected reference amplitude, six zero secondary
  amplitude; none has both inputs nonzero. Original acquisition/resampling
  cause remains open. Reports: `aoi-zero-provenance-20261009.json` and
  `geotiff-support-semantics-20261009.json` under `work/snap-windows-pair-20261009/`.
  The retained TIFF has no GDAL NoData tag and keeps finite values outside
  the AOI. Historical `phase_valid_fraction=1` means finite numeric support,
  not physical phase validity. Fresh UTM membership counts 41,002 centres
  versus historical 41,001 (explicit unresolved one-centre discrepancy);
  seven phase values and three coherence values are numeric zero. Numeric
  phase zero is not synonymous with zero complex amplitude or NoData.
  Terrain-corrected and annotation grids are not traced one-to-one.

- [x] **P1.1 follow-up: sampled AOI vs Deburst clipping.** The retained 2 km AOI
  was sampled at 10 m in local AEQD: all 41,000 centres lie inside the copy
  rectangle; none unlocated or outside the raster. Target rows 792..959,
  columns 10939..11569; minimum margins top/bottom/left/right 768/1865/9745/14016
  radar pixels. 40,988 sampled values are finite nonzero, 12 finite zero,
  none nonfinite; 34,631 unique target pixels. This sampled diagnostic does
  not certify full polygon coverage, geolocation accuracy or deformation.
  Evidence: `work/snap-windows-pair-20261009/aoi-deburst-support-20261009.json`;
  reproducible read-only script checks preceding evidence hashes first.

- [x] **P1.1 follow-up: повний облік Deburst copy/padding.** Перевірено всі
  73,561,180 target samples: metadata-derived copy rectangle [24,2825)×[1194,25586)
  містить 68,321,992 exact I/Q copies, 0 mismatches; поза ним 5,239,188 finite zeros.
  1,214,857 finite nonzero mapped source samples clipped поза цією областю явно
  записано; їхня фізична придатність незалежно не доведена. Це не означає
  перенесення всіх зразків джерела або science acceptance. Evidence:
  `work/snap-windows-pair-20261009/deburst-border-audit-20261009.json`.
  Native Windows: 57 numerical/IQ/ESD tests passed.

- [x] **P1.1 follow-up: точне перенесення IFG під час Deburst.** Перевірено
  interior rectangle target rows [26,2823), columns [1200,25580): **68,190,860**
  complex samples, 0 I/Q mismatches, 68,169,669 finite nonzero phase support.
  Один seam row 1424 має явну timestamp-precision ambiguity; він збігається
  з source row 1591 другого burst-а. Borders, фізична seam continuity та
  геометрична точність не приймаються цим результатом. Evidence:
  `work/snap-windows-pair-20261009/deburst-copy-audit-20261009.json`.
  Windows numerical/IQ/ESD tests: 49 passed; P1.1 scientific gate відкрита.

- [x] **P1.1 follow-up: алгебра та знак інтерферограми після ESD.** Окремий
  NumPy розрахунок `reference * conj(secondary) * exp(-i * flatEarth)` порівняно
  зі SNAP у фрагменті 128×1200, що охоплює обидва burst-и: 152,280 finite nonzero
  samples, повторна IFG має 0 component mismatches зі збереженою. Max circular
  difference 0.000122092 rad; flatEarth float32 half-ULP до 0.000122070 rad.
  Evidence `work/snap-windows-pair-20261009/interferogram-algebra-audit-20261009.json`.
  Це обмежена algebra/convention перевірка зі SNAP-supplied phase correction,
  не незалежна orbit/DEM/coregistration accuracy або original parent-SLC phase proof.
  Windows: 40 tests passed; незалежна scientific gate залишається відкритою.

- [x] **P1.1 follow-up: I/Q після Apply-Orbit-File.** Порівняно всі
  77,873,120 reference і 77,894,232 secondary samples із початковими SAFE:
  0 розбіжностей. CLI підтримує явний `--target-stage orbit`; мітка етапу не
  доводить provenance. Орбітні DIMAP мають по 25 скінченних послідовних векторів,
  що охоплюють acquisition interval; час знімків незмінний. POEORB filename labels
  також охоплюють дати, але original EOF authenticity/accuracy не перевірено.
  Evidence: `work/snap-windows-pair-20261009/*orbit-sample-equality-20261009.json`
  та `orbit-metadata-audit-20261009.json`. Windows: 80 passed, 1 skipped.

- [x] **P1.1 follow-up: точне збереження I/Q під час читання SNAP.**
  `compare-safe-snap-samples` порівнює всі complex-int16 зразки TIFF із split I/Q
  без допуску, масштабування чи перетворення фази. Реальні ref/sec: 77,873,120 і
  77,894,232 зразки, 0 розбіжностей. SHA256 evidence у
  `work/snap-windows-pair-20261009/{reference,secondary}-sample-equality-20261009.json`.
  Це тільки assembled SAFE -> SNAP split; original parent-SLC та downstream phase
  preservation залишаються відкритими. Windows regression: 78 passed, 1 skipped.

- [x] **P1.1 follow-up: захист статусу повторної ESD оцінки.** Код 0 без
  підтвердженої свіжості outputs і незмінного DIMAP більше не означає завершену
  діагностику. Тайм-аут, nonzero exit та неповні старі status files залишаються
  частковими; некоректні типи полів відхиляються. 21 Windows test passed,
  evidence `work/p11-esd-status-tests-20261009.xml`. Незалежна science gate відкрита.

- [x] **P1.1 follow-up, 2026-10-09: повторна ESD оцінка після корекції.**
  Реальний локальний SNAP 13 на `esd-corrected.dim`: exit 0, 73.94 s;
  range +0.00390625 pixel, azimuth +0.0000050839051961 pixel.
  Найбільший модуль надрукованої оцінки з 10 overlap blocks: 0.000528 pixel.
  Збережено граф, process log/status, сирі JSON/TXT та comparison із SHA256
  у `work/snap-windows-pair-20261009/`. Це повторна оцінка тим самим процесором,
  не незалежна перевірка геометрії, фази або фізичної точності; P1.1 відкритий.

- [x] **P1.1 follow-up, 2026-10-09: імпорт ESD діагностик SNAP.**
  `inspect-snap-esd` читає локальний DIMAP без растрів або мережі, зберігає
  підписані оцінки у пікселях для пари, bursts, overlap та blocks і SHA256 джерела.
  Реальна пара: range +0.0234375, azimuth +0.0017768152 pixel, 10 overlap blocks.
  Це оцінки процесора, не незалежні залишкові похибки після корекції; P1.1 відкритий.
  Native Windows: 96 passed, 1 skipped; evidence `work/p11-esd-tests-20261009.xml`.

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
  PASSED. CI run #11 підтвердив runner на Linux/Windows/macOS і Docker build.
  `doctor` додатково показує наявність `burst2safe` у PATH та факт локального налаштування
  Earthdata token, netrc або environment credentials, не розкриваючи їх; дев'ять цільових
  diagnostic/CLI тестів пройшли. Для цієї зміни CI ще не запускався.
  Live-data follow-up від 2026-10-09: користувач зібрав і структурно перевірив реальну
  пару двох burst-ів для одного ascending relative orbit та однакового ordered burst layout:
  Sentinel-1B (2021-01-01) -> Sentinel-1A (2021-01-07). Виправлено перевірку, щоб приймати
  пару A/B на тому самому треку та кінцеву geolocation-grid line останнього SLC burst-а.
  Звіт: `work/kyiv-pilot-2km-ascending-20210101-20210107-2burst-final-validation.json`.
  Діагностичний SNAP 13.0 прогін на Windows 10 збережено для точного AOI з request JSON
  (30.7918–30.8206° E, 50.37835–50.39635° N), 10 м: 41,001 AOI pixel centres, середня
  coherence 0.4744, медіана 0.4758, 71.1% значень >0.3; phase/coherence мають повне
  скінченне покриття цього AOI. GeoTIFF і JSON: `work/snap-windows-pair-20261009/`.
  Додатковий SNAP 3×3 прогін на тому самому AOI дав mean 0.5917, median 0.6166 та 87.0%
  пікселів >0.3; мале coherence-вікно має завищений estimator bias, тому напряму зіставляти
  ці числа з 10×10 не можна. Обидва вікна лишаються лише діагностичними.
  Попереднє тестове вікно в центрі Києва не збігалося з AOI запиту й замінене.
  Це структурний результат; continuity/AOI valid-sample thresholds, parent-SLC equality,
  незалежна перевірка SNAP phase/ESD та displacement/InSAR readiness залишаються відкритими.
  Наступний offline increment від 2026-10-09: SAFE validator записує
  `annotation.burst_overlap_diagnostics` для кожної сусідньої пари burst-ів. Він перетинає
  придатні рядки за azimuthTime/azimuthTimeInterval та firstValidSample/lastValidSample
  на спільній time/range сітці; непридатні рядки, розриви й торкання меж не дають overlap.
  Реальні reference/secondary SAFE мають приблизно 118/119 equivalent valid azimuth lines
  перекриття (0.242556/0.244611 с). Звіт:
  `work/kyiv-pilot-2km-2burst-overlap-validation-20261009.json`.
  Це annotation-support diagnostic без processor threshold і без phase/AOI/spatial proof;
  структурний статус та NOT_VALIDATED збережені. Windows/Python 3.12.14: 70 passed,
  1 skipped у SAFE/multi-burst/overlap тестах поза ACL-обмеженням sandbox.
  Наступний offline increment: `inspect-multiburst-aoi-support` спершу перевіряє обидві
  SAFE проти integrity-checked плану, потім оцінює підтримку `query.aoi` за анотаціями.
  Крок сітки задається явно; локальна метрична сітка виключає holes AOI. Інтерполяція
  ground -> azimuthTime/range sample використовує трикутники координатної сітки,
  а не concatenated line; екстраполяції немає. Пошкоджені, неповні чи складені сітки
  блокуються, обсяг роботи обмежений. Реальна пара: 10,200/10,200 спільно придатних
  центрів при 20 м і 41,000/41,000 при 10 м, без unlocated/invalid-support centres.
  Evidence: `work/kyiv-pilot-2km-aoi-support-{20,10}m-20261009.json` із hashes і версіями.
  Це sampled estimate, не exact AOI-area/processor gate; parent-SLC equality, геометрична
  точність, phase/ESD та readiness лишаються відкритими. Перевірки: 87 passed, 1 skipped
  у SAFE/multi-burst/overlap/AOI тестах на Windows/Python 3.12.14.
- [ ] **P1.2. SAR inputs (розпочато 2026-10-18).** `processing/preprocessing.py`
  реалізує fail-closed перевірку локальних assets/checksum, platform/time orbit
  coverage, явних DEM datum/geoid, mask semantics/grid declarations і deterministic
  master за caller-supplied вимірами/політикою. Повертає manifest із stable reason
  codes та content ID; SAR engine не запускається й raster payload не змінюється.
  Залишилось: перевірити фактичну внутрішню геометрію raster-форматів, закріпити
  engine-specific manifest contract, додати/виконати цільові перевірки та інтеграцію.
  Наукова готовність незмінна: `NOT_VALIDATED`.
- [ ] **P1.3. ISCE2.** `processing/isce2.py`: окремий pinned image, topsStack SLC/IFG,
  P04 adapter and offline tests are complete; historical native outputs are structurally audited in work/review-20261129/p13-existing-stack-structural-audit.json. Keep open until the new CLI is exercised in a pinned runtime and records observed engine identity.
  overlap/ESD diagnostics і незалежна перевірка співреєстрації. Спочатку малий test case.
- [ ] **P1.4. SBAS/MintPy.** `processing/sbas.py`, `processing/mintpy.py`: фактичні
  baselines, IFG/coherence/unwrapping, closure/component QA, інверсія LOS, corrections,
  artifacts/quality report і незалежне зіставлення. Не плутати graph QA з SBAS processing.

  P1.4 offline adapters and CLI are implemented; SBAS-to-IFG exact-set checks, graph policy, MintPy template binding, and output-contract recording have five passing direct contract checks. Evidence: `work/review-20261129/p14-sbas-mintpy-offline.json`. Keep open until pinned native ISCE2/MintPy execution, HDF5 dataset QA, per-pixel coherence/closure checks, and independent-control validation. Scientific readiness remains `NOT_VALIDATED`.

## P2: погоджені інфраструктура, геодезія та публікація

- [ ] **P2.1. Control plane/storage/jobs.** `projects.py`, `execution.py`, `artifacts.py`,
  `storage/`, `workers/`: PostgreSQL/PostGIS, durable Celery/RabbitMQ jobs, SQL leases,
  повторна доставка, idempotence, cancel/restart, S3-compatible artifacts/chunked arrays.
  Схеми/migrations та worker image digests ще не реалізовані.
- [ ] **P2.2. Geodetic product.** `controls.py`, `geodesy/`, `quality.py`: GNSS/leveling,
  reference validation, common datum/spatial/time support, E/U з явною north-моделлю,
  covariance scope, withheld controls і versioned products.
  Offline core цих модулів реалізовано 2026-11-29 з чисельними та негативними тестами.
  P2.2 залишається відкритим для raw-provider/native extraction, фактичних physical
  ties/independent controls, end-to-end integration і приймання реального продукту.
  Майбутній зовнішній демонстраційний набір: польська PRPOG/BDSOG після вибору
  AOI із сумісними пунктами та SAR-датами; план і обмеження: `docs/POLISH_GEODETIC_VALIDATION_PLAN_UK.md`.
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
- [x] Local orbit/geometry input audit (2026-10-09): both epochs have 25 finite
  ordered vectors bracketing 63 geolocation nodes each. Independent overlap
  correspondence remains unverified: vertical datum, bi-static timing and orbit
  provenance/frame need justification. Evidence: `work/snap-windows-pair-20261009/geometry-input-feasibility-20261009.json`.
- [x] Follow-up geometry convention inventory: cached SRTM/EGM96 archives pass
  CRC checks; installed modules report 13.0.0; both annotations retain range-dependent
  azimuth timing. Source-method review does not establish full timing/height conversion.
  Evidence: `work/snap-windows-pair-20261009/geometry-conventions-audit-20261009.json`.
- [x] Inspect installed geometry bytecode: SRTM adds EGM96 for non-NoData values;
  row conversion is conditional on a preference defaulting to true. Historical
  effective preference and independent geometry remain unverified. Evidence:
  `work/snap-windows-pair-20261009/installed-geometry-bytecode-20261009.json`.
- [x] Installed timing method audit (2026-10-10): two-way range time is halved;
  burst timing retains six-digit microsecond fractions. Inspected geometric
  methods contain no explicit extra bi-static correction call; reader/IPF and
  orbit interpolation remain unresolved. Evidence:
  `work/snap-windows-pair-20261009/installed-timing-bytecode-20261010.json`.
- [x] Reader/orbit follow-up: inspect installed Lagrange interpolation and reader
  methods; compare both SAFE annotations against four split/orbit products.
  First-burst time, line interval and c/2 range conversion agree. Independent
  physical overlap geometry remains open. Evidence:
  `work/snap-windows-pair-20261009/installed-reader-orbit-bytecode-20261010.json`.
- [x] Conditional numerical geometry at 126 annotation nodes: eight-point orbit
  interpolation, range/velocity-projection residuals and Hermite comparison;
  numerical reproduction/extrapolation checks pass. Height/frame assumptions
  remain unverified; overlap correspondence is not established. Evidence:
  `work/snap-windows-pair-20261009/conditional-grid-geometry-20261010.json`.
- [x] Conditional range/zero-Doppler solutions for nine selected overlap pairs:
  36 height-scenario solves converged. Pair agreement follows the shared model;
  actual sample correspondence and terrain support remain unverified. Evidence:
  `work/snap-windows-pair-20261009/conditional-overlap-geometry-20261010.json`.
- [x] Recompute nine selected overlap coordinates with cached SRTM 3Sec + EGM96;
  valid terrain samples and numerical solves obtained. Pair equality remains an
  imposed-model result, not independent sample validation. Evidence:
  `work/snap-windows-pair-20261009/srtm-overlap-geometry-20261010.json`.
- [x] Compare raw reference complex SLC at annotation-defined duplicate overlap:
  magnitude correlation peaks at the predicted zero-row shift over a ±3 search.
  This supports within-acquisition row correspondence, not cross-epoch phase or
  absolute geolocation. Evidence: `work/snap-windows-pair-20261009/raw-overlap-samples-20261010.json`.
- [x] TOPS phase-formula sensitivity on 2,877,659 duplicate raw sample pairs:
  compared SNAP 13 deramp/demod signs and two FM-record mappings. The sign and
  record hypotheses do not produce a stable high-coherence result; AOI-range
  coherence changes from 0.024 raw to about 0.057 for one sign, while whole-span
  coherence remains below 0.015. This is diagnostic sensitivity only; the
  SAFE-to-SNAP burst/FM/DC record mapping and phase validation remain unresolved.
  Evidence: `work/snap-windows-pair-20261009/tops-deramp-overlap-20261010.json`.
- [x] SNAP Split metadata follow-up: SAFE and retained `reference-split.dim`
  preserve identical IW2 lists (2 burst records, 11 azimuth FM records, 4 DC
  records). Tagged SNAP 13.0.0 `Sentinel1Utils` consumes FM by burst-list index;
  with this two-burst product that means records 0 and 1, while the DC list has
  at least two entries and its first two are used. Their timestamps are close to
  the selected bursts; FM records 2 and 3 are nearest the burst start times.
  Testing both FM mappings gave similarly low full-span coherence, so metadata
  indexing alone does not explain the mismatch. Historical runtime processing
  and corrected physical phase remain unvalidated. Evidence:
  `work/snap-windows-pair-20261009/split-doppler-metadata-20261010.json`.
- [x] SNAP optional phase-band diagnostic: processed the retained pair with
  `outputDerampDemodPhase=true` and `disableReramp=false`. The full-size master
  phase band is exactly zero at all 77,873,120 pixels; the slave band contains
  nonzero values. The formula-comparison report was corrected to mark master
  comparison not applicable. This is consistent with Back-Geocoding's master
  phase write being gated by `disableReramp`; it is not a phase validation.
  Evidence: `work/snap-windows-pair-20261009/snap-phase-band-reproduction-20261010.json`.
- [x] Cropped follow-up with `disableReramp=true` completed (350×631 region,
  SNAP exit 0). Correct ENVI decoding (`byte order=1`, big-endian) makes the
  phase rasters plausible and reproduces the local formula for FM records 0/1:
  median wrapped error ≈0.0104 rad, p99 ≈0.0125 rad on each burst. Nearest-time
  FM records 2/3 are substantially worse (median ≈0.44–0.45 rad). This supports
  burst-index mapping for this SNAP 13.0.0 diagnostic. SNAP output I/Q also
  matches raw I/Q × exp(+i·phase) at coherence 1.0; yet the deramped duplicate
  overlap remains low (normalized coherence ≈0.057, phasor concentration ≈0.0056).
  Formula reproduction is confirmed, but physical/cross-epoch phase validation
  remains open. Evidence:
  `work/snap-windows-pair-20261009/snap-phase-crop-formula-comparison-20261010.json`.
- [x] Spatially bin the corrected duplicate-overlap residual (6 azimuth × 7
  range cells; 74,445 supported samples): corrected amplitude-weighted
  coherence has median 0.115 across cells (raw 0.079), with six cells above
  0.20, but no consistent row/range trend. Unit-phasor concentration remains
  very low (median 0.032), so the modest complex-coherence gains do not amount
  to stable phase alignment. Diagnostic only; cross-epoch phase and physical
  correspondence remain open. Evidence:
  `work/snap-windows-pair-20261009/corrected-overlap-residuals-20261010.json`.
- [x] Local shift search on the same AOI (secondary burst ±3 azimuth rows,
  ±5 range pixels): the zero-shift annotation mapping gives the highest
  magnitude correlation (0.439) and highest corrected complex coherence
  (0.057). Nearby offsets do not improve phase concentration; its maximum is
  only 0.013. This makes a small row/range registration offset an unlikely
  explanation for the weak phase agreement, within the tested crop. Evidence:
  `work/snap-windows-pair-20261009/overlap-local-shift-search-20261010.json`.
- [x] Independently vary the two Doppler-centroid list indices while holding
  the SNAP-reproducing FM records fixed: DC pair 0/1 reproduces the output
  phase band (median ≈0.0104 rad, worst p99 ≈0.0125 rad). The other five
  ordered pairs tested have median error 0.89–2.34 rad. This identifies the
  list-order DC mapping in this SNAP 13.0.0 run but does not explain or validate
  the low duplicate-overlap phase concentration. Evidence:
  `work/snap-windows-pair-20261009/snap-phase-dc-record-mapping-20261010.json`.
- [x] Measure neighboring-pixel autocorrelation of duplicate-overlap phase.
  At one azimuth pixel, phasor concentration is ≈0.279 both before and after
  correction, while mean phase increment shifts from −1.79 to −0.10 rad/pixel.
  At two pixels it falls to ≈0.015; range lag-1 concentration is ≈0.180 and is
  essentially unchanged. Thus the correction removes a local azimuth phase
  slope but does not create broader phase coherence. Diagnostic only. Evidence:
  `work/snap-windows-pair-20261009/overlap-phase-spatial-correlation-20261010.json`.
- [x] Measure overlapping multilook coherence using 3×3 through 101×101 pixel
  windows (at least 80% valid samples per window). Median phase concentration
  improves after SNAP deramp/demod at every size: 0.298→0.385 (3×3),
  0.179→0.238 (5×5), 0.098→0.138 (9×9), 0.059→0.083 (15×15), and
  0.035→0.050 (25×25), 0.017→0.023 (51×51), 0.011→0.016 (75×75), and
  0.008→0.012 (101×101). The gain is consistent but concentration decays with
  scale; no acceptance threshold or physical validation is implied. Evidence:
  `work/snap-windows-pair-20261009/overlap-multilook-coherence-20261010.json`.
- [x] Stratify duplicate-overlap phase by paired-sample brightness. Complex
  coherence rises with brightness, but phase concentration stays low except in
  the brightest 1%: it rises from 0.016 raw to 0.078 after correction on 745
  samples. Strong returns may retain some phase, but low signal alone does not
  explain the full overlap result. Exploratory, uncalibrated brightness proxy;
  no SNR or scientific threshold is claimed. Evidence:
  `work/snap-windows-pair-20261009/overlap-brightness-phase-concentration-20261010.json`.
- [x] Render a spatial heatmap of unit-phasor concentration before and after
  correction for the 6×7 azimuth/range bins. The pattern shows spatially mixed
  local gains rather than a continuous coherent stripe; values and underlying
  metrics remain in the JSON diagnostics. Figure:
  `work/snap-windows-pair-20261009/overlap-coherence-map-20261010.png`.
- [x] Map the brightest 5% and 1% of paired samples across the same spatial
  bins. For the brightest 1%, 711 samples in 28 eligible bins have weighted
  within-bin phase concentration 0.154 raw→0.237 corrected, while the pooled
  concentration across those bins is 0.020→0.082. For the brightest 5%, the
  corresponding within-bin and pooled values are 0.097→0.111 and 0.033→0.038.
  This is consistent with phase cancellation between bins, but the sparse,
  brightness-selected samples make the result exploratory only. Evidence:
  `work/snap-windows-pair-20261009/overlap-bright-samples-spatial-distribution-20261010.json`.
- [x] Test whether a simple linear phase plane explains the bright-bin phase
  differences, with checkerboard holdout folds. A full-data plane raises top-1%
  corrected pooled concentration only 0.082→0.105; both held-out folds instead
  fall (0.072→0.043 and 0.099→0.062). The fitted plane therefore does not
  generalize as a simple spatial correction. Exploratory only; evidence:
  `work/snap-windows-pair-20261009/overlap-bright-phase-plane-20261010.json`.
- [x] Compare amplitude correspondence across the 6×7 overlap grid while
  searching the same ±3 azimuth-row / ±5 range-sample shifts. Zero shift has
  the best amplitude correlation in 31/42 cells and is within 0.01 of the best
  in 32/42; median correlation is unchanged by selecting each cell's best
  shift (0.417). This gives no evidence that a small integer shift explains
  the weak phase concentration, though amplitude correlation is only a
  geometric diagnostic. Evidence:
  `work/snap-windows-pair-20261009/overlap-local-shift-by-cell-20261010.json`.
- [x] Divide the overlap into 12 consecutive azimuth segments of 10 rows.
  Corrected phase concentration remains low throughout (median 0.018); its
  descriptive Spearman trend with azimuth row is weak (rho=-0.16, p=0.62).
  There is no clear edge-localized loss or azimuth trend in this crop. Evidence:
  `work/snap-windows-pair-20261009/overlap-phase-by-azimuth-segment-20261010.json`.
- [x] Estimate subpixel shifts from amplitude with checkerboard holdout. The
  range shift centers near +0.4 pixel and improves held-out amplitude
  correlation in 80/84 cell-folds, but applying these shifts to held-out SNAP
  complex data does not improve pooled phase concentration (0.0055→0.0053 and
  0.0059→0.0049 across the two folds). This suggests amplitude alignment alone
  does not explain the phase loss. The SAFE annotation pairs the rows within
  1.7 ns and defines a shared product-level range grid; it does not validate
  the estimated fractional shift as a burst-specific correction. Evidence:
  `work/snap-windows-pair-20261009/overlap-subpixel-shift-by-cell-20261010.json`
  and `work/snap-windows-pair-20261009/overlap-subpixel-phase-holdout-20261010.json`.
- [x] **P1.1 follow-up: audit exact SAFE sample-copy equality.** The two supplied
  TIFFs match across all 77,873,120 complex samples and share a SHA-256, but the
  supposed parent SAFE has the same two-burst annotation hash and dimensions as
  the assembled SAFE. This is copy equality, not independent parent-SLC proof;
  the current same-shape TIFF comparator cannot map selected bursts into a
  full-length parent SAFE, so parent-SLC equality remains open. `burst2safe`
  deletes its intermediate downloaded burst TIFF/XML by default; a future
  bounded rerun with `--keep-files` can retain just the selected burst inputs
  for independent assembly-preservation checks, without fetching a full scene.
  Evidence:
  `work/assembled-safe-copy-equality-20261010.json`.
- [x] **P1.1 follow-up: bounded burst-source sample comparator.** Added
  `compare-burst-source-samples` to compare an assembled SAFE measurement TIFF
  against an explicitly ordered list of retained burst TIFFs. It checks every
  complex signed-int16 sample in bounded strips and preserves mismatch/hash
  evidence. Synthetic checks cover cross-byte-order equality, mismatch location,
  source attribution and height rejection. In both epochs, all assembled
  complex samples match the two ordered source burst TIFFs exactly. The paired
  run initially failed before the reference SAFE manifest was written; its
  293-character output TIFF path suggests, but does not prove, a Windows
  path-length problem. Re-running only the secondary two-burst set to a short
  path succeeded. The standalone validator rejects burst2safe's Windows
  backslash manifest hrefs until the existing normalizer is run. This does not
  close parent-SLC equality or the scientific P1.1 gate. Evidence:
  `work/burst-source-comparison-reference-20261010.json` and
  `work/burst-source-comparison-secondary-20261010.json`.
- [x] **P1.1 follow-up: validate assembled two-epoch SAFE pair.** After
  normalizing the secondary manifest hrefs, both assembled SAFE products passed
  structural validation. The pair passed as
  `MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY` with ordered IW2/VV
  burst IDs in common and relative orbit 87; platforms differ (S1B reference,
  S1A secondary). This does not validate parent-SLC lineage, cross-epoch
  geometry, AOI coverage, phase overlap, ESD, coregistration, interferogram or
  deformation. Scientific readiness remains `NOT_VALIDATED`. Evidence:
  `work/secondary-safe-validation-20261010.json` and
  `work/multiburst-pair-validation-20261010.json`.
- [x] **Windows офлайн-перевірка пари SAFE.** Додано `scripts/validate_multiburst_pair_windows.ps1`: приймає шляхи до reference/secondary SAFE і підготовленого плану, пріоритезує `src` саме цього checkout навіть коли `.venv312` вказує на сусідню копію, та не перезаписує наявний звіт. Перевірено на реальній парі: `MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY`; синтаксис PowerShell і захист звіту пройшли, `scripts/check_project.py` PASSED. Звіт: `work/multiburst-pair-validation-20261010-windows-wrapper.json`. Це офлайн структурна перевірка, не InSAR readiness.
- [x] **P1.1 follow-up: ASF burst-to-parent lineage and range feasibility.** Saved ASF catalogue results map all four selected `BURST` products to their parent SLC granule, IW2/VV, and burst index; their retained TIFF samples already match the assembled SAFE samples exactly. The four local TIFF raster payload lengths also match the provider catalogue byte counts. The three parent archive measurement members are `ZIP_DEFLATED`. Their ZIP indexes were inspected using three honored range requests (196,608 bytes total); no TIFF payload was read. The full compressed measurement members total 2,793,963,768 bytes, so the archive does not support cheap random access to the parent pixels. No full parent SLC was downloaded. Evidence: `work/parent-slcs-lineage-review-20261010.json`, `work/parent-slcs-range-probe-20261010.json`, and `work/runs/6be2e6be30f84390b7f0e65f39e32f7d/response-0000.json`.
- [x] **P1.1 follow-up: direct parent-SLC sample equality.** Live range comparison completed for all four selected IW2/VV bursts from three parent SLCs. All 155,767,352 complex samples matched exactly, with zero mismatches. Final summary recovered offline after an aggregation KeyError; preserved live checkpoint and source hashes were verified. Evidence: `work/parent-slcs-two-pass-20261010-v3.json`. This closes the selected-burst parent-pixel equality gap only; overlap geometry and scientific readiness remain open.
- [x] **Exploratory duplicate-overlap wide shift holdout.** Expanded the same-acquisition reference SAFE amplitude search to ±16 azimuth rows and ±32 range samples, with coarse-to-fine candidates and reversed checkerboard holdout folds. Zero shift ranked first in both search folds and both reserved folds; no wider integer displacement explains the local amplitude correspondence. This does not validate geolocation, phase, cross-epoch registration or deformation. Evidence: `work/snap-windows-pair-20261009/overlap-wide-shift-holdout-20261010.json`.
- [x] **Cross-epoch duplicate-overlap phase structure.** Stratifying 74,374 paired cross-epoch IFG samples by an uncalibrated brightness proxy shows pooled unit-phasor concentration 0.150 overall and 0.400 in the brightest 5%; within-cell concentration for that bright subset is 0.826. A phase plane fit on one checkerboard half raises held-out bright-sample concentration about 0.413→0.830, with nearly matching slopes in the reversed fold. The baseline plane transfers to the FM-aligned processing control (about 0.37→0.83 on held-out bright samples), so the trend is not specific to that FM metadata intervention. Individual master/slave duplicate-phase planes do not show comparable holdout gain. This supports a structured cross-epoch phase trend but does not attribute it to topography, perpendicular baseline, temporal decorrelation or residual registration. Evidence: `work/cross-epoch-overlap-brightness-20261010.json` and `work/snap-windows-pair-20261009/audit_cross_epoch_overlap_brightness_20261010.py`.
- [x] **SNAP phase-band relation to duplicate IFG phase.** Across the same 74,374 pairs, subtracting the master duplicate-row phase-band delta minus the slave delta from the measured IFG phase raises unit-phasor concentration 0.150→0.324 overall and 0.400→0.836 for the baseline-selected brightest 5%; the opposite sign reduces it to 0.034 and 0.088. The same phase-band-derived result appears in the FM-aligned control. This is an internal relationship within one SNAP processing chain, not independent phase truth or justification for a correction. Evidence: `work/duplicate-ifg-phase-band-relation-20261010.json` and `work/snap-windows-pair-20261009/audit_duplicate_ifg_phase_band_relation_20261010.py`.
- [x] **Spatial holdout description of the phase-band relation.** Split the 74,374 paired samples into 42 spatial cells without fitting a phase model. In the baseline-selected brightest 5%, the pooled concentration rises 0.400→0.836, while the sample-weighted within-cell mean changes only 0.824→0.837; among 17 cells with at least 100 bright pairs, 14 improve (0.819→0.830 weighted mean). This indicates that the global gain mainly removes phase spread between cells, with only a modest within-cell increase. Since both quantities come from SNAP's same processing chain, it is not independent physical validation. Evidence: `work/duplicate-ifg-phase-band-strata-20261010.json` and `work/snap-windows-pair-20261009/audit_duplicate_ifg_phase_band_strata_20261010.py`.
- [x] **Modeled topographic-phase sensitivity on duplicate IFGs.** A separate SNAP Interferogram run with `subtractTopographicPhase=true` and `outputTopoPhase=true` emitted a nonzero topo band (0.729–0.912 rad across the crop). For the 74,374 duplicate-row pairs, the model's topographic phase difference is effectively zero (median absolute 5.96e-8 rad, p95 2.38e-7 rad); applying either sign leaves the observed concentration unchanged (0.149703) and bright-5% concentration unchanged (0.399907). Thus, under this same-grid pairing and SNAP geometry model, the topographic term does not account for the observed duplicate phase variation. This is not independent geometric truth; the separate `TopoPhaseRemoval` operator rejected the non-debursted TOPS input. Evidence: `work/topo-phase-duplicate-ifg-comparison-20261010.json`, `work/snap-windows-pair-20261009/interferogram-topo-phase-subtracted-20261010.json`, and `work/snap-windows-pair-20261009/audit_topo_phase_vs_duplicate_ifg.py`.
- [x] **Sparse cross-epoch range-Doppler model diagnostic.** Solved 60
  independent coordinates (30 same-local-row/column comparisons) using each
  date's own labelled SNAP precise-orbit DIMAP, full-parent IW2/VV annotation,
  cached SRTM 3Sec and EGM96. The model gives a median horizontal separation
  of 386.5 m (p95 389.5 m; max 391.6 m) between same-index coordinates across
  the sampled dates. The two
  duplicate sides within each date solve to the same coordinates for the
  selected mapped row pairs. Maximum absolute range/zero-Doppler residual is
  4.3e-7 m. These are model diagnostics only: no direct annotation node lies
  in the overlap rows, time correction is burst-start-only, EOF provenance and
  DEM accuracy/configuration are unverified, and this does not establish real
  ground displacement, geolocation accuracy, phase cause or InSAR readiness.
  Evidence: `work/snap-windows-pair-20261009/cross-epoch-range-doppler-20261010.json`
  and `work/snap-windows-pair-20261009/audit_cross_epoch_range_doppler_20261010.py`.
- [x] **P1.1 follow-up: range-Doppler terrain-height sensitivity.** A shared
  constant +/-100 m height offset moves individual solved coordinates by up to
  about 128–129 m but changes the median same-index separation by less than
  0.6 m (385.9–386.5 m). Artificial opposite per-epoch offsets yield medians
  159.1–631.9 m; this illustrates sensitivity to differential terrain error,
  not a plausible error bound for the shared DEM. No DEM or source raster was
  changed. This remains model sensitivity, not geolocation/science validation.
  Evidence: `work/snap-windows-pair-20261009/cross-epoch-range-doppler-height-sensitivity-20261010.json`
  and `work/snap-windows-pair-20261009/audit_cross_epoch_range_doppler_height_sensitivity_20261010.py`.
- [x] **P1.1 follow-up: SAFE-embedded orbit record cross-check.** Independently
  parsed the 16 Earth-Fixed orbit vectors labelled `Auxiliary` in each parent
  annotation and re-solved the 30 same-index points. At the sampled times,
  position vectors differ from SNAP DIMAP vectors labelled `AUX_POEORB` by
  median 3.6 cm (reference) and 1.4 cm (secondary); the alternative-orbit
  median same-index separation is 386.53 m versus 386.49 m for the SNAP orbit.
  This confirms numerical consistency of the records, not independent orbit
  truth: provenance archives are unavailable and the vector sets are nearly
  identical. Geometry/phase accuracy and InSAR readiness remain open. Evidence:
  `work/snap-windows-pair-20261009/cross-epoch-annotation-orbit-20261010.json`
  and `work/snap-windows-pair-20261009/audit_cross_epoch_annotation_orbit_20261010.py`.
- [x] **P1.1 follow-up: unresampled source-SAFE phase comparison.** Read only
  the mapped source-TIFF strips for the 74,359 common supported samples and
  formed a direct same-index raw IFG without secondary resampling or deramp/
  demod. Its unit-phasor concentration is 0.00572; the retained SNAP IFG on
  those indices is 0.32403, while raw-to-SNAP phase residual concentration is
  0.00239. The result confirms that unresampled same-index source phase cannot
  validate the processed IFG; it does not imply a processor defect because
  geometry mapping and phase processing are omitted. Evidence:
  `work/snap-windows-pair-20261009/unresampled-source-phase-20261010.json`
  and `work/snap-windows-pair-20261009/audit_unresampled_parent_phase_20261010.py`.
- [x] **P1.1 local check closeout review, 2026-10-10.** Re-ran the offline
  project checker (`work/p11-closeout-project-check-20261010.json`): PASSED.
  Current checkout tests: `tests/test_multiburst.py` 14 passed,
  `tests/test_burst_overlap_support.py` 7 passed and
  `tests/test_safe_support.py` 17 passed. The parent-SLC comparison
  helper suite ran 20 passed / 14 failed in the project venv because
  `requests` and `asf_search` are absent; borrowing the Python 3.14 SAR runtime's
  site-packages is incompatible with its compiled `regex` extension (30 passed,
  4 failed). SAFE/AOI tests requiring `tmp_path` cannot start because Windows
  denies enumeration of pytest temporary roots (`WinError 5`). Existing real
  reports remain internally consistent: both SAFE epochs are structurally
  validated, annotation overlap is about 118/119 equivalent lines, AOI support
  is sampled at 10 m/20 m, and all 155,767,352 selected parent-SLC complex
  samples match with zero mismatches. P1.1 stays open: the multi-burst runner
  has bounded time/transfer/output/disk quotas but no reusable/resumable
  multi-burst cache; spatial continuity across slices, independent phase/ESD
  acceptance and scientific readiness are not established by the available
  IW2/VV pair. No additional authenticated download was made. Full evidence
  boundaries are in `docs/IMPLEMENTATION_STATUS.md`.

- [x] **P1.1 follow-up, 2026-10-10: completion quota checks.** Fixed the
  exit-zero subprocess path to check deadline, output bytes and disk reserve
  before returning. Four new offline regression cases plus existing planning,
  overlap and SAFE support tests: 42 passed in `.venv312`. Evidence:
  `work/p11-completion-limits-20261010.json`. Actual HTTP transfer bytes are
  not metered by this adapter (`max_transfer_bytes` is a catalogue estimate
  gate); cache/resume and independent science acceptance remain open.
  P1.1 remains unfinished; scientific readiness is `NOT_VALIDATED`.

- [x] **P1.1 local completed-epoch restart, 2026-10-10.** Added explicit
  `assemble-multiburst-pair --resume`, plan/selection binding, streaming SHA-256
  inventory and repeated SAFE structural checks. Complete cache hits avoid
  invoking upstream; partial epochs, modified SAFE files/options and escaping
  paths are refused. Offline synthetic restart/reuse checks and related suite:
  43 passed. Evidence: `work/p11-epoch-resume-20261010.json`.
  Real-data cache reuse, byte-range resume/shared input cache, actual HTTP
  transfer metering and independent science acceptance remain open.

- [x] **P1.1 offline registration and real cache reuse, 2026-10-10.**
  Added `checkpoint-multiburst-pair` and strict `--resume --offline`; preflight
  checks all cached epochs before upstream may run. Real local SAFE copies:
  625,766,564 bytes, 2 cache hits, source hashes unchanged; direct and CLI
  offline reuse passed with no downloads. Targeted suite: 43 passed.
  Evidence: `work/p11-real-cache-verification-20261010.json`,
  `work/p11-real-cache-cli-20261010.json`. Partial-download resume/shared input
  cache, actual HTTP byte metering and independent science gates remain open.

- [x] **P1.1 interrupted-epoch restart, 2026-10-10.** Added explicit
  `--resume --retry-partial`: preserve failed attempt, create empty retry
  directory, reuse validated completed epochs, count retained files toward
  quota. Initial identity checkpoint enables restart after first-epoch failure.
  Simulated reference/secondary interruptions, quota refusal and offline reuse:
  targeted suite 47 passed. Evidence: `work/p11-partial-restart-tests-20261010.json`.
  Live retry and byte-range continuation remain untested/unimplemented;
  actual HTTP metering and independent science gates remain open.

- [x] **P1.1 shared HTTP response-body accounting, 2026-10-10.**
  Own BurstDownloader now supports a shared monotonic raw-body budget across
  auth/failed attempts/downloads, safe numerical receipts and exhaustion
  checks before new requests. Targeted suites, including original transfer
  regressions: 114 passed using workspace-local extended-path tmp_path.
  Evidence: `work/p11-response-body-budget-tests-20261010.json`.
  External burst2safe HTTP traffic is still unmetered: controlled TIFF/XML
  acquisition/local2safe integration is next. No live download was performed;
  P1.1 and independent scientific acceptance remain open.

- [x] **P1.1 controlled TIFF/XML and upstream offline SAFE assembly, 2026-10-10.**
  Canonical inputs, shared quotas, SHA-256 cache and strong-ETag range resume;
  network-disabled local2safe, same-parent XML deduplication and strict confined
  Windows manifest normalization. Real offline pair assembled/validated; all
  155,767,352 samples unchanged and source hashes match retained parent evidence.
  133 project tests and 39 isolated SAR tests passed. Broader extraction suite
  retains 6 Windows staging ACL failures; no private-staging rules relaxed.
  Evidence: `work/p11-controlled-offline-pair-v4-20261010.json`,
  `work/p11-controlled-sample-equality-20261010.json`.
- [ ] **P1.1 remaining closure gates.** Ledger:
  `work/p11-closeout-ledger-20261011.json` (5 passing / 4 open gates).
  Fresh authorized XML interruption/resume passed (8 requests / 6,253,957
  consumed body bytes; strong ETag, HTTP 206, retained SHA256 matches).
  Ledger now has 5 passing / 4 open gates. Full AOI acceptance, independent spatial continuity,
  phase/ESD acceptance and broader approved real layout remain open.
  Scientific readiness NOT_VALIDATED; do not advance to P1.2.

- [x] **P1.1 official precise-orbit provenance and direct EOF control, 2026-10-10.**
  Obtained the exact two public ESA EOF archives named in retained SNAP metadata,
  preserved SHA256 and verified identical duplicate ZIP entries without extraction.
  Each has 9,361 state vectors; 25 retained vectors per date agree with eight-node
  EOF interpolation within 1.9 mm per position component (diagnostic, no accuracy claim).
  Repeated 60 terrain/range-Doppler coordinate solutions using original EOFs.
  Maximum change in the prior cross-epoch same-index distance: 1.31 mm; original
  orbit provenance therefore does not explain the roughly 386 m model difference.
  Same indices across dates are not observed ground correspondence or displacement.
  Evidence: `work/precise-orbit-provenance-0df401101f3e4dc7beecc574b93805ae/result.json`,
  `work/snap-windows-pair-20261009/cross-epoch-official-eof-20261010.json`.
  Next science step: map a common model-derived ground coordinate to each date's
  distinct radar indices, then check observed correspondence; preserve the independent
  acceptance boundary. No new TIFF/SLC downloaded; no P1.2 advancement.


### 2026-10-11: same-platform local phase control

Jan-01/Jan-13 S1B/S1B local SNAP Read and Back-Geocoding completed.
All 77,873,120 Jan-13 assembled complex samples survived SNAP Read unchanged.
Nine deramped AOI patches: median log-intensity NCC 0.303086, complex coherence
0.143409 without geometric phase removal; no acceptance threshold or displacement.
See docs/P11_SAME_PLATFORM_CONTROL_20261011.md and retained snap-v4 evidence.
P1.1 remains open; scientific_readiness NOT_VALIDATED; production P1.2 not started.
31 targeted amplitude/phase/support tests passed.


### 2026-10-11: geometric phase and same-platform overlap

Native local phase controls v5/v6 completed without acquisition nodes. Nine AOI
patches: median reramped coherence 0.171408 before, 0.190706 flat-only,
0.193772 flat-plus-topographic. Exported phase algebra RMS 0.000141 rad.
74,411 candidate overlap pairs measured, corrected duplicate-IFG coherence
0.249322; no accepted correspondence or phase/ESD threshold. Direct EOF/terrain
centre model differs from SNAP by median 5.794647 unwrapped rad, unexplained.
See docs/P11_SAME_PLATFORM_CONTROL_20261011.md. P1.1 remains OPEN and
scientific_readiness NOT_VALIDATED; no new downloads or production P1.2.


### 2026-10-11: orbit phase discrepancy isolated

Native degree-5 and both-original-EOF controls confirm the main orbit-model
cause of the earlier 5.794647 rad disagreement. Final nine-point absolute
residual median 0.008505 rad, maximum 0.026335; no fitted phase or cycle shift.
Reference crop arrays unchanged, degree-only reference/secondary arrays identical.
See docs/P11_SAME_PLATFORM_CONTROL_20261011.md and
work/same-platform-control-20261011/native-orbit-phase-controls.json.
This resolves the large model discrepancy, not scientific phase/ESD or accepted
burst correspondence. P1.1 remains OPEN; no new downloads or production P1.2.


### 2026-10-11: within-epoch correspondence and native ESD

Raw same-ground intra-epoch searches: nine locations per date, two windows;
36/36 usable, zero row shifts and at most one column shift; reciprocal
returns 8-9/9. Native local ESD completed on Jan-01/Jan-13 pair in 84.578s.
Estimated range 0.015625 and azimuth -0.004170606463 pixels; reference crop
arrays unchanged. Common-support AOI corrected coherence median
0.197111 -> 0.197923; amplitude NCC 0.303086 -> 0.302991.
Native settings are estimator thresholds, not independent acceptance.
See docs/P11_SAME_PLATFORM_CONTROL_20261011.md and snap-v10 esd-audit.json.
P1.1 remains OPEN / NOT_VALIDATED; ESD execution is now evidenced,
independent subpixel/ESD precision and broader continuity remain open.
No new downloads or production P1.2.


### P1.1 increment 2026-10-11: ESD estimator sensitivity

- [x] Run native Average ESD against the retained Periodogram control with identical inputs and other settings; preserve separate reports and verify AOI support masks.
- [x] Record measured azimuth method difference (-0.002989152010 pixels) and zero reference sample changes in the evidence ledger.
- [ ] Independent phase/ESD accuracy and continuity acceptance remains open; agreement between two estimators does not close this gate.


### P1.1 increment 2026-10-11: detailed ESD diagnostics

- [x] Add signed native-block weighted aggregation, weight concentration, spread, and block-deletion diagnostics; explicitly distinguish these from independent accuracy or confidence intervals.
- [x] Fix ESD runner false completion after missing-output errors; verify a zero native exit cannot hide a missing required output.
- [x] Validate diagnostics and output guard with 36 passing targeted tests; preserve unsuccessful export experiments.
- [x] Prepare separate pinned Python–Java bridge for installed SNAP, with bounded wheel acquisition and SHA256 provenance.
- [ ] Independent phase/ESD accuracy remains open; native block diagnostics alone cannot establish scientific acceptance.


- [x] Execute and verify direct capture of ten native ESD block weights/shifts
  for both estimators (143.375 s, exit 0); reproduce retained overall estimates
  exactly and record block-deletion sensitivity. Failed export, locale, memory
  and reordered-source attempts remain retained. No independent accuracy gate
  is closed by this diagnostic. Evidence: `snap-v19-direct-blocks-ordered-sources/block-audit.json`.

### P1.1 increment 2026-10-11: approved processor runtime preflight

- [x] Add read-only `scripts/check_isce2_runtime.py`; run it against the current Windows environment and retain `work/isce2-runtime-preflight-20261011.json`.
- [ ] Prepare and validate a separate Linux ISCE2 processor environment. Current discovery: no Docker, no ISCE2 modules or topsStack executable; WSL status exits 50 and listing distributions exits 1. Do not treat the WSL launcher as an installed working Linux runtime.
- [ ] Execute independent processor comparison only after runtime and input contracts are verified. This preflight closes no scientific gate. No network acquisition, installation, production processing or restart was performed.

### Windows processor setup (2026-10-11)

- [x] Preserve Windows application requirement; prepare separate WSL2 processor prerequisites script and Ukrainian setup instructions in docs/WINDOWS_ISCE2_SETUP_UK.md.
- [x] Verify PowerShell script syntax without executing system changes.
- [ ] Enable firmware CPU virtualization and then Windows prerequisites with administrator rights. Live hardware report: work/wsl2-hardware-readiness-20261011.json; virtualization disabled, SLAT supported, no hypervisor. Linux/ISCE2 installation is not completed. No automatic reboot or data download performed.

### P1.1 increment 2026-10-11: WSL1 без BIOS

- [x] Користувач увімкнув компонент Windows Subsystem for Linux через адміністративний DISM і перезапустив Windows.
- [x] `wsl --set-default-version 1` завершився успішно; WSL повідомив `Default Version: 1`.
- [x] Встановлення Ubuntu завершилося повідомленням `Ubuntu has been installed`; `wsl --list --verbose` показав Ubuntu у стані `Installing`, версія 1.
- [x] Перша ініціалізація Ubuntu завершена; ISCE2 2.6.5 / Python 3.12.15 встановлено, імпорти та довідку `stackSentinel.py` перевірено.
- [ ] Реальна сумісність процесора WSL1 з Sentinel SAFE та незалежна наукова перевірка залишаються відкритими; SAR-обробка ще не запускалась. P1.1 залишається OPEN / NOT_VALIDATED.

### P1.1 increment 2026-10-11: TIFF windows inside SAFE valid-sample support

- [x] Check the previously selected windows against each SAFE annotation mask; all six were outside valid-sample support, so their nonzero values are not interpreted as SAR evidence.
- [x] Read one bounded 32x8 window inside the annotation-supported interval of each burst in both retained TIFFs; all 1,024 requested values were finite and all 1,024 positions were annotation-supported.
- [ ] Do not infer AOI coverage, phase quality, continuity, or scientific readiness from these four local windows. P1.1 remains OPEN / NOT_VALIDATED.

### P1.1 increment 2026-10-12: denser AOI valid-sample support estimate

- [x] Repeat the retained annotation-based AOI support estimate at 5 m spacing for the structurally validated Jan-01/Jan-13 pair. All 164,000 sampled centres are located and supported in both dates; no SAR pixels were read.
- [ ] Exact AOI-area coverage, interpolation accuracy and scientific acceptance remain open. The 5 m grid can still miss narrower gaps; P1.1 remains OPEN / NOT_VALIDATED.

### P1.1 increment 2026-10-12: one-metre AOI support audit

- [x] Evaluate 4,100,550 AOI grid centres at 1 m spacing on the structurally validated Jan-01/Jan-13 pair. Both annotations locate and support all centres; all map to burst 0. No measurement pixels were read.
- [ ] Exact geographic-area coverage and independent geolocation/interpolation acceptance remain open; the 1 m grid is still a sampled model estimate. P1.1 remains OPEN / NOT_VALIDATED.

### P1.1 increment 2026-10-12: January layout acquisition inventory

- [x] Reconcile the metadata-only 11-date plan against retained TIFF evidence. Six of 22 burst payloads cover Jan-01, Jan-07 and Jan-13; eight dates remain: Jan-05, Jan-11, Jan-17, Jan-19, Jan-23, Jan-25, Jan-29 and Jan-31.
- [x] Record nominal missing TIFF payload size as 2,405,510,720 bytes. This is the plan's sum of product sizes and excludes XML/orbit files; it is not an observed transfer size. No acquisition was run for this inventory.
- [ ] Keep the broader-layout gate open until the remaining approved inputs are available and validated. Scientific continuity and independent phase/ESD acceptance remain separate open gates. Evidence: `work/p11-closeout-ledger-20261011.json` (`diagnostics.approved_layout_inventory`).

### P1.1 increment 2026-10-12: authorized-layout size preflight

- [x] ASF returned exact Content-Range sizes for all 16 missing TIFFs using one-byte range probes. Combined TIFF payload is 2,405,875,872 bytes; cumulative response bodies across the bounded preflight attempts are 8,056 bytes.
- [x] Stop before full TIFF transfer: the lower bound is 2,405,883,928 bytes, 373,208 bytes over the authorized 2,405,510,720-byte cap. Zero full TIFFs were downloaded; the 16 source objects remain available in ASF. Evidence: `work/p11-authorized-layout-tiff-acquisition-20261012-retry6.json` and `work/p11-closeout-ledger-20261011.json`.
- [ ] Resume this exact 16-TIFF scope only after the response-body cap is raised to cover the measured payload and bounded auth/retry overhead. A 2,406,000,000-byte total cap leaves 116,072 bytes above the current measured lower bound; XML/orbits remain outside this TIFF-only scope.

### P1.1 increment 2026-10-11: ISCE2 runtime in Windows WSL1

- [x] Initialize Ubuntu 26.04.1 LTS on WSL1; Windows application remains the primary program environment.
- [x] Install micromamba 2.9.0 and conda-forge ISCE2 2.6.5 / Python 3.12.15 (222 packages; planned package metadata size 272,774,378 bytes).
- [x] Import `isce`, `isceobj`, `iscesys` and run `stackSentinel.py --help` successfully with package `PATH` and `PYTHONPATH` configured.
- [x] Validate real Sentinel SAFE processing on one local Jan-01/Jan-13 IW2 VV pair: ISCE2 geometry coregistration, geo2rdr/resampling, merged IFG and coherence completed offline. Evidence: `work/isce2-independent-pair-aoi-diagnostic-20261012.json`.
- [ ] Extend beyond this one-pair runtime check and close independent scientific comparisons. The WSL1 run proves this bounded processing path works, not all-stack compatibility or science acceptance. P1.1 remains OPEN / NOT_VALIDATED.


### P1.1 increment 2026-10-12: complete January metadata and SAFE structure

- [x] After the separately authorized six-endpoint follow-on, reconcile all exact burst annotations: 22/22 XML endpoints verified; 11/11 precise-orbit archives verified. The two approved acquisition stages used 57 requests and 112,000,646 response-body bytes combined. Details: `work/p11-metadata-acquisition-20261012.json`, `work/p11-remaining-burst-xml-20261012.json`, `work/p11-burst-xml-inventory-20261012.json`.
- [x] Assemble all 11 January epochs locally/offline: 22/22 bursts, 11/11 SAFEs passed structural validation, 3,354,421,845 output bytes, zero assembly network requests. Evidence: `work/p11-january-epoch-safes-20261012-rerun3.json`.
- [ ] Close exact-area AOI/geolocation acceptance, independently verify cross-burst/cross-slice spatial continuity, and close independent phase/ESD acceptance. The 5 m support estimate is complete for all 11 epochs but does not establish scientific readiness. Ledger: `work/p11-closeout-ledger-20261012.json`; P1.1 remains OPEN / NOT_VALIDATED.
- [x] ISCE2 2.6.5 parsed annotation, manifest and retained precise orbit metadata for all 11 January SAFEs. No measurement TIFFs were opened; no stack processing or network access. Evidence: `work/p11-isce2-january-safe-metadata-20261012-retry4.json`.
- [x] Extend annotation-based AOI support estimate to all 11 assembled epochs at 5 m spacing: all 164,000 sampled centres are supported in every epoch; baseline-common estimate is 100%. No TIFF pixels were read. Evidence: `work/p11-aoi-support-5m-all-january-20261012.json`.
- [x] Exact polygon-area support within the sparse annotation tie-point interpolation model: all 11 epochs have zero positive-area AOI gap. This does not independently validate geolocation/terrain accuracy or boundary inclusion. Evidence: `work/p11-exact-area-support-interpolation-model-20261012.json`.
- [ ] The AOI gate remains OPEN pending independent geolocation/terrain accuracy; observed cross-burst continuity and independent phase/ESD acceptance also remain open. Do not mark P1.1 ready from the interpolation model.
- [x] Bounded ISCE2/GDAL payload check: read two 8x32 annotation-supported complex windows from each of 22 bursts (5,632 requested samples); all windows are finite and supported. Full TIFF scans were not performed. Evidence: `work/p11-isce2-valid-windows-11-safes-20261012.json`.
- [x] Run one ISCE2 geometry-coregistered Jan-01/Jan-13 IW2 VV pair through merged IFG and coherence. AOI diagnostics cover 2,917 geolocation cells; median band-2 coherence is 0.363. The nine-control SNAP comparison is inconclusive and does not close phase/ESD acceptance. Evidence: `work/isce2-independent-pair-aoi-diagnostic-20261012.json`, `work/snap-isce2-same-ground-phase-diagnostic-20261012.json`.
- [x] Audit ISCE2 TOPS resampling carrier/flatten settings and rehash the four output rasters: the zero range-carrier message is the installed processor's expected default; azimuth carrier was estimated; SLC flattening was enabled; all product hashes match. This is processing provenance only, not phase acceptance. Evidence: `work/isce2-resampling-carrier-audit-20261012.json`.
- [ ] Obtain independent geolocation/terrain validation, an AOI-intersecting spatial-continuity control, and predeclared external phase/ESD acceptance criteria. The current single-pair processor comparison is inconclusive; all three gates remain OPEN.
- [x] Refine GNSS archive feasibility: MAO station metadata was verified, then the public EPN HDC API confirmed and two daily GLSV RINEX3 files for 2021-01-01 and 2021-01-13 were downloaded. Their headers show full-day 30-second coverage and consistent receiver/antenna metadata. No coordinate solution was processed; GLSV remains outside the AOI and this does not close geolocation or phase/ESD gates. Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json`.
- [x] Extract independent published station-context products for GLSV: NGL's IGS20 24-hour final `tenv3` series contains daily coordinates on 2021-01-01 and 2021-01-13 with E/N/U uncertainties. The 12-day coordinate difference is only a difference between station solutions, not AOI deformation truth; no P1.1 gate closes. The RINEX files are still not independently PPP-processed. Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json` and `docs/P11_SAME_PLATFORM_CONTROL_20261011.md`.
- [x] Identify historical State Geodetic Network point extract supplied by user: matched all 10 table rows to an official 2017 Geodetic Data Bank extract in UA_UCS_2000/LCS_32 and Baltic 1977 heights. EPSG:9821 projection places the closest listed point about 17 km from the AOI bbox; the CRS operation has no stated transformation accuracy, and current monument status is unknown. The extract validity ended 2018-03-31, and no gate closes. Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json`.
- [x] Document all six user GNSS points and confirmed horizontal CRS UA_UCS_2000/LCS_32. Available materials do not identify survey date, GNSS processing, uncertainties, or vertical datum; user confirms no additional metadata is available. EPSG:9821 projection places the point cluster about 22.5 km west of the AOI bbox and 2.73 km from the historical Самбурки DGM point. Treat as regional horizontal context only; do not use its Z values as validated heights or AOI control. Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json`.
- [x] Review published TOPS ESD accuracy references: ESA material describes <0.001 azimuth pixels as the stringent TOPS requirement and warns that ESD depends on overlap coherence; generic SNAP 0.05-pixel complex registration guidance is not a TOPS acceptance threshold. Existing estimator spread is not residual error or independent truth, so no gate is closed and no project threshold is inferred. Evidence: `work/p11-esd-literature-reference-audit-20261012.json`.
- [x] Check Kyiv Municipal Geodetic Network access/price: the current published agreement states the service is free, but coordinates are issued by application to legally entitled entities, not as an open download. It may be changed by administrator notice; the agreement requires post-work material and point-condition reporting. No specific wartime suspension notice was located, but approval is not guaranteed. No AOI was transmitted and no request/agreement was submitted. Evidence: `work/p11-kyiv-municipal-control-feasibility-20261012.json`.
- [x] Sample same-time, same-range overlap for adjacent bursts in all 11 epochs using annotation valid-sample intersections. 118–125 supported line pairs per epoch; 45,018–46,125 amplitude pairs sampled per epoch; log-power NCC median 0.255 (range 0.207–0.335). Diagnostic only; no independent registration or phase/ESD acceptance. Evidence: `work/p11-within-epoch-overlap-11-epochs-20261012.json`.
- [ ] Cross-slice spatial continuity and independent phase/ESD thresholds remain unresolved; the current 22-burst plan contains only one swath per epoch. Do not treat same-index amplitude correlation as spatial or phase acceptance.
- [x] Characterize raw complex phase on the same 11 within-epoch overlap samples: 497,161 finite nonzero pairs; uncorrected unit-phasor concentration ranges 0.0011–0.0076. This is expected to require geometric/TOPS correction and is not phase/ESD acceptance. Evidence: `work/p11-within-epoch-overlap-phase-11-epochs-20261012.json`.
- [x] Same-epoch cross-slice metadata preflight used 13 successful ASF GETs and 1,314,778 response-body bytes; this exceeded the stated 10-GET maximum by 3 because 11 epochs contain 14 parent scenes. The 2 MiB aggregate body limit was respected; no TIFF/XML/EOF was requested. Do not repeat without an explicit corrected cap.
- [x] Same-epoch cross-slice metadata preflight found adjacent-swath counterparts for all 22 current bursts; their footprints intersect the current bursts outside the AOI. The extra TIFF candidates total 3,095,165,544 advertised bytes; no payload was acquired. Evidence: `work/p11-cross-slice-candidate-analysis-20261012.json`.
- [x] Bounded ASF catalogue-only preflight identified one same-parent adjacent-swath counterpart for each of the 22 current bursts: 22 candidate TIFFs (3,095,165,544 advertised bytes) plus 22 XML endpoints. Their metadata footprints overlap the current bursts but none intersects the target AOI, so these inputs would test only an off-AOI seam. No payload was acquired. Evidence: `work/p11-cross-slice-candidate-analysis-20261012.json`.
- [x] Record acquisition-scope deviation: 13 successful catalogue GETs and 1,314,778 response-body bytes; the stated 10-GET cap was exceeded by 3 because the 11 dates contained 14 distinct parent scenes. Aggregate 2 MiB body limit remained respected; no TIFF/XML/EOF payload was requested. Do not repeat metadata requests without a corrected explicit cap.
- [ ] Keep cross-slice and independent phase/ESD gates OPEN / NOT_VALIDATED. The catalog candidates do not intersect the AOI, and their footprints do not establish valid-pixel or phase continuity. Any future payload scope needs explicit authorization.

- [x] Check public independent GNSS-reference feasibility without downloading files: the official station inventory exposes daily RINEX v3 from 2021, but the closest verified candidate location (KVDA, older reference position) is about 9.1 km from the AOI bbox; GLSV is about 21.1 km away. No station/day 2021 observations or in-AOI control were verified. This does not close geolocation or phase/ESD gates. Evidence: `work/p11-independent-geodetic-reference-feasibility-20261012.json`.

### 2026-10-12: closeout update after user's available control data

The six user-supplied GNSS points are recorded with the confirmed horizontal
CRS (UA_UCS_2000/LCS_32). A pyproj EPSG:9821 conversion places their cluster
about 22.5 km west of the pilot AOI bbox; the nearest point in the user's
historical DGM extract is Самбурки, about 2.73 km from the cluster. The CRS
operation does not publish a transformation accuracy, and the survey date,
processing, uncertainties, and vertical reference are unavailable. These
points provide regional horizontal context only; they do not validate AOI
geolocation, heights, or deformation. User has supplied all currently
available material, so no further DGM/GNSS metadata is pending from them.

The P1.1 gates remain OPEN for independent AOI geolocation/terrain accuracy,
observed cross-slice spatial continuity, and independent phase/ESD acceptance.
`scientific_readiness` remains `NOT_VALIDATED`; production P1.2 remains not
started. Do not acquire more SAR payload without a new bounded scope and
explicit authorization.

- [x] Characterize the 13 consecutive published NGL GLSV IGS20 daily final
  solutions for 2021-01-01 through 2021-01-13. Daily scatter is 0.851 mm E,
  1.193 mm N, 3.386 mm U; endpoint formal-sigma ratios are reported with their
  independence limitation. This is remote-station context (~21 km from AOI),
  not PPP or AOI deformation truth; no gate closes. Evidence:
  `work/gnss-glsv-jan2021-timeseries-context-20261012.json`.

- [x] Offline repository verification (2026-10-12): checker passed (159 Python
  files compiled, 13 documents and 196 manifest paths checked). Fixed the
  workspace pytest wrapper's missing repository-root import path. Full rerun: 552
  passed, 23 failed, 4 skipped; failures are environment blockers (optional
  `requests`/`asf_search` absent for 14 parent-comparison tests; WinError 5 on 9
  ACL-limited temporary-directory operations). Full suite is not clean. Evidence:
  `work/p11-project-check-20261012.json`, `work/p11-verification-audit-20261012.json`.

### 2026-10-12: P1.2 contract preparation only

- [x] Document the bounded preprocessing contract in
  `docs/P1.2_PREPROCESSING_CONTRACT_UK.md`: provenance/checksums, orbit
  coverage, DEM vertical datum, masks, master-selection evidence, engine
  boundary and reproducibility.
- [ ] Production P1.2 remains gated. The P1.1 independent AOI geolocation/
  terrain, observed cross-slice continuity, and independent phase/ESD gates
  are still open. `src/insar_monitor/processing/preprocessing.py` remains a
  placeholder; do not implement processing or claim scientific readiness
  until the gate is satisfied. No SAR payload was acquired for this work.

### 2026-10-12: P1.1 closeout evidence integrity

- [x] Rechecked every declared artifact hash in
  `work/p11-closeout-ledger-20261012.json`. All 57/57 resolve to the retained
  report/source artifacts and match SHA-256; zero missing or mismatched.
  Audit: `work/p11-closeout-ledger-evidence-integrity-20261012.json`.
  This verifies ledger integrity only. Full AOI geolocation/terrain,
  observed cross-burst/cross-slice continuity, and independent phase/ESD
  acceptance remain OPEN; `scientific_readiness` remains `NOT_VALIDATED`.

- [x] Check an official alternative to the unavailable Kyiv MGN extract:
  National Geospatial Portal documentation describes a metadata catalogue and
  geospatial services, but currently states that access during martial law is
  limited to local self-government and central authorities. No public
  coordinate/elevation control-point extract in the AOI was verified or
  downloaded; catalogue metadata and the 2010 ortho basemap do not establish
  independent geolocation accuracy. Sources:
  [National Geoportal access](https://nsdi.gov.ua/docs/about/index.html),
  [metadata catalogue](https://nsdi.gov.ua/docs/portal/3nabory_geodanykh/metadata_catalog.html).
  The geolocation gate remains OPEN.

- [x] Record user confirmation (2026-10-12) that no official Kyiv MGN
  coordinate/elevation extract source is available. No AOI-local independent
  survey/control source has been identified; the geolocation/terrain gate
  remains OPEN. Observed cross-slice continuity and independent phase/ESD
  acceptance also remain OPEN, so P1.1 cannot be scientifically closed on
  current evidence.

### 2026-10-13: Paris IGN external point-response exploration

- [x] Reused already-cached Sentinel-1A IW2/VV bursts from 2021-01-09 and
  2021-01-21 against three IGN Paris control coordinates. All three fall in
  annotation-valid sample support in both scenes. The 2023-08 ETAD pair was
  also checked, but these controls lie outside its valid SLC sample interval.
  No network requests or SAR payload downloads were made.
- [x] Extended the 3D POEORB comparison to all three IGN Paris controls in both
  2021 scenes. Zero-Doppler predictions at IGN ellipsoidal heights shift the
  range samples by ~11–22 pixels from the sparse annotation-grid coordinates.
  A local maximum exists in a ±2-pixel square around each predicted location,
  but these peaks are only 0.097–0.258 of the wider-window 99.9th-percentile
  amplitude. Stronger features can be displaced substantially (up to 70 range
  samples or 37 azimuth pixels). The tower's strongest feature is 18–19 range
  samples from the 3D prediction and shifts ~21 azimuth pixels between dates.
  Thus no mark is an unambiguous radar target, and no absolute accuracy
  estimate follows from the matches.
- [x] Rejected the earlier 2.4 m repeatability interpretation for the tower:
  it used the annotation-grid 2D coordinate and ignored the IGN tower-apex
  ellipsoidal height (139.1 m versus ~80 m interpolated by the grid). It was
  not target-point repeatability.
- [x] Repeated the POEORB check for the two La Villette brass survey marks at
  their IGN ellipsoidal heights. Across all six point/date combinations, the
  strongest point-local peaks remain below 0.26 of the local-search 99.9th
  percentile; the stronger scene peaks are spatially displaced. The IGN points
  therefore provide useful geometry/parser diagnostics, but this Paris set does
  not supply an unambiguous SAR point target. Evidence:
  `work/paris-validation/paris-ign-three-controls-poeorb-2021.json`.
- [x] Record limitations: controls are survey marks rather than corner
  reflectors; the tower apex/phase centre may not coincide with the IGN point;
  the POEORB diagnostic uses zero Doppler and omits TOPS steering/Doppler
  centroid; scenes predate ETAD; no calibrated point-target fit or scientific
  acceptance was established. `scientific_readiness` remains `NOT_VALIDATED`.
  Evidence: `work/paris-validation/paris-ign-iw2-point-response-exploration.json`,
  `work/paris-validation/paris-ign-ar-two-date-local-repeatability.json`, and
  `work/paris-validation/paris-ign-ar-poeorb-range-doppler-2021.json`,
  `work/paris-validation/paris-ign-three-controls-poeorb-2021.json`.

### 2026-10-13: DUNQ corner-reflector catalog feasibility

- [x] Read-only ASF Vertex query at the published DUNQ GNSS coordinate
  (rounded by the UI to 4 decimals), for Sentinel-1 SLC IW scenes from
  2026-03-16 through 2026-10-13, returned 162 scenes / 164 files. No archive
  was queued or downloaded.
- [x] Identified a same-platform candidate pair on relative path 110 / frame
  424: `S1A_IW_SLC__1SDV_20260320T055852_20260320T055919_063707_08024A_E73D`
  and `S1A_IW_SLC__1SDV_20260425T055852_20260425T055920_064232_0815EB_0C07`
  (36 days apart). This establishes catalog availability only.
- [x] Downloaded exactly those two S1A SLC archives after approval of their
  exact combined payload size, 9,118,090,115 bytes. Both byte counts matched
  the no-body Range probes; both SHA-256 hashes were recorded, ZIP CRC checks
  passed, and each archive contains a SAFE manifest, annotation XML, and
  measurement TIFF. Detailed evidence:
  `work/paris-validation/dunq-slc-pair/download-report.json`.
- [x] Acquired and coverage-checked the two matching official ESA POEORB files
  (1,218,180 response bytes total; no SAR payload) in
  `work/paris-validation/precise-orbits-dunq-20261013/result.json`.
- [x] Ran the repository's production SAFE support mapper at the exact DUNQ
  coordinate: both dates locate one valid sample in IW3/VV burst index 1, with
  no ambiguity or unsupported sample. This checks app behavior on real SAFE
  annotations but does not locate a reflector. Evidence:
  `work/paris-validation/dunq-safe-support-check-20261013.json`.
- [x] Ran a bounded IW3/VV image-feature diagnostic around the DUNQ coordinate
  for both dates using the POEORB orbit and burst-validity arrays. The first
  exploratory report used full-grid Delaunay interpolation and is superseded
  for annotation coordinates by the production burst-aware inverse below. The
  original 100-line difference was a burst-boundary interpolation ambiguity,
  not evidence of a physical 1.5 km error. Brightest-peak offsets from the
  orbit prediction change by about 52 azimuth lines and 44 range samples
  between dates, so they are not confirmed as the reflector. Original bounded
  image-feature report:
  `work/paris-validation/dunq-image-feature-diagnostic-20261013.json`.
  Node audit: `work/paris-validation/dunq-annotation-time-line-audit-20261013.json`.
- [x] Re-audited the apparent ~100-line annotation/orbit discrepancy against
  the production SAFE support mapper and annotation grid nodes. DUNQ is
  supported in burst index 1 on both dates; all 210 geolocation-grid nodes per
  date agree with burst timing within 0.14 px. The larger line value came from
  the exploratory diagnostic's full-grid Delaunay interpolation across an
  overlapping-burst boundary, not from the production mapper or a measured
  geolocation error. Keep the diagnostic caveat; no code defect was established.
- [x] Recomputed the station mark coordinate with the production mapper's
  burst-aware rectangular-grid inverse. Both scenes map to supported samples in
  burst index 1. Annotation and POEORB times differ by 128–131 microseconds,
  while annotation sample coordinates differ from the simplified orbit
  prediction by 13.52–13.54 pixels. This range difference is not an accepted
  geolocation residual: the station mark is not the reflector phase centre,
  height references are unresolved, and the orbit model omits TOPS/ETAD and
  terrain corrections. Reproducible script/report:
  `work/paris-validation/check_dunq_burst_aware_coordinates.py` and
  `work/paris-validation/dunq-burst-aware-coordinate-check-20261013.json`.
- [x] Audited the DUNQ coordinate's physical reference point on the live IGN
  RGP page. IGN defines published coordinates as the survey mark beneath the
  antenna when a mark exists; DUNQ is RGF93 v2b with ellipsoidal height
  51.086 m, and the tabulated antenna-reference-point height is 2.1841 m above
  that mark. The location diagnostic therefore samples the published mark;
  2.1841 m is not a SAR reflector tie and must not be added to the mark height
  when comparing ground coordinates. IGN requires antenna/phase-centre offsets
  to be handled for antenna-coordinate calculations. This clarifies the
  reference point but does not reconcile the SAFE terrain height (7.52–7.62 m)
  to the mark's vertical datum. Source: https://rgp.ign.fr/STATIONS/coordonnees.php.
- [x] Compared amplitude-texture repeatability in fixed 49 x 49 IW3/VV windows
  centered on the two production burst-aware annotation coordinates. The
  log-amplitude, clipped normalized cross-correlation is 0.419 at zero shift,
  the best result over +/-24 pixels is also zero shift, and it exceeds the next
  nonadjacent peak by 0.034. This is evidence of moderate repeatable local
  texture at the mark's predicted location, not proof that the texture is the
  reflector. Reproducible script/report:
  `work/paris-validation/compare_dunq_pair_amplitude_repeatability.py` and
  `work/paris-validation/dunq-amplitude-repeatability-fixed49-20261013.json`.
- [x] Checked the official SONEL DUNQ logbook: IGN installed an `INSAR CR/I`
  corner reflector on 2026-03-16, four days before the first tested scene. M3G
  defines `I` as integrated/mechanically coupled to the GNSS monument or
  antenna, so the pair is a valid post-installation target-feasibility sample
  and the reflector should share GNSS motion. This does not give the static
  phase-centre-to-ARP tie or prove that the repeated texture above is the CR.
  The M3G site-log filename is publicly listed, but its contents are not
  accessible in this runtime. Sources:
  https://www.sonel.org/spip.php?idStation=3415&page=gps and
  https://gnss-metadata.eu/site/faq?page=EPOSProcedure.
- [x] Inverted the two brightest local IW3/VV feature pixels through the
  production SAFE burst-aware annotation triangles. Both peaks fall on valid
  burst-1 samples, and a forward/inverse round trip of the published GNSS mark
  returns 0 m numerical error. The inferred peak locations are about 212 m and
  568 m from the GNSS mark and about 743 m apart between dates. This confirms
  that the brightest local peak is not a repeatably identified reflector
  feature in this pair; the inversion uses the same SAFE annotation grid and
  is not independent geolocation truth. Evidence:
  `work/paris-validation/map_dunq_peaks_to_ground.py` and
  `work/paris-validation/dunq-peak-ground-coordinate-check-20261013.json`.
- [x] Found IGN levelling benchmark RN 144 (`DUNKERQUE - P`) about 3.22 m
  horizontally from the published DUNQ GNSS mark. Its published altitude is
  5.361 m in NGF-IGN69, with 5 mm stated precision; it was last determined and
  seen in place in 2008 and is described at the threshold of the tide-gauge
  shelter. The RAF20 correction required to convert the GNSS ellipsoidal
  height (51.086 m) to that benchmark value is 45.725 m, but that is only a
  consistency target, not a measured RAF20 value or a surveyed tie between the
  points. The benchmark's age and distinct physical point mean stability and
  levelling ties must be checked before it can constrain the reflector. Source:
  https://fiches-geodesie.ign.fr/fiches/index.php?action=fichepdf&canex=true&geo_cid=0&lambda=2.36668126&module=e&phi=51.04808688&rn_cid=144&source=carte.
- [ ] For an absolute residual, identify the radar feature as the DUNQ
  corner-reflector phase centre, obtain its tie to the GNSS ARP, and reconcile
  the vertical datums. IGN's general procedure ties CR phase
  centres to the GNSS ARP by precise levelling, but this does not supply the
  DUNQ-specific offset. The official logsheet is listed publicly, but its
  contents could not be retrieved in this runtime because outbound shell
  networking is blocked; its indexed listing does not expose a CR tie.
  Their raw height differences are 43.46 m and 43.57 m on the two dates,
  consistent with unlike vertical references but not themselves geoid
  corrections; do not use them as accuracy residuals.
- [ ] No identified reflector peak or accepted absolute geolocation residual
  has yet been established. These diagnostics are not an accuracy estimate;
  P1.1 remains OPEN / `scientific_readiness: NOT_VALIDATED`.
  Evidence: `work/paris-validation/dunq-asf-candidate-search-20261013.json`;
  official references: SONEL DUNQ station logbook and IGN RGP coordinates.


### 2026-10-14: bounded Calern adjacent-burst overlap diagnostic

Six local archives checked; four adjacent overlaps have 119–122 supported row pairs.
Sparse amplitude diagnostics completed offline; no TOPS deramp/coregistration or ESD
acceptance is claimed. ASF/CDSE common complex sample equivalence remains open.
Evidence: `work/paris-validation/calern-metadata-search/calern-adjacent-overlap-20261014.json`;
review and remaining steps: `work/paris-validation/calern-metadata-search/calern-adjacent-overlap-review-20261014.md`.
Scientific readiness remains `NOT_VALIDATED`.


### 2026-10-14: Calern TOPS deramp preflight

Six single-burst 800 x 1498 crops processed by installed SNAP. Six amplitude
preservation and float32 deramp-equation checks passed. No geometric
back-geocoding, cross-date coregistration or ESD was performed. Local Calern
DEM is missing; a separate one-tile acquisition plan awaits authorization.
ASF/CDSE same-burst complex equivalence remains unverified. Evidence/review:
`work/paris-validation/calern-metadata-search/calern-tops-deramp-review-20261014.md`.
Scientific readiness: `NOT_VALIDATED`.


### 2026-10-14: Calern native ESD diagnostic completed

This supersedes the earlier same-day missing-DEM dependency note. The explicitly
authorized DEM and two ASF parent XMLs were acquired (28,806,100 selected
response bytes total; zero new SAR bytes). Two CDSE bursts per date were
assembled offline by upstream burst2safe. All 131,392,576 complex samples
matched source bursts after assembly and again after SNAP read. Retained
precise EOF vectors, geometric back-geocoding, native Periodogram ESD and
flat-earth/topographic phase correction completed. Native corrections: range
+0.109375 px, azimuth +0.005709931783844678 px; these are estimates, not
independent residuals. Scientific readiness remains NOT_VALIDATED. Native
block weights, independent post-correction phase residuals and mixed-provider
complex equivalence remain open. Full evidence and limits:
`work/paris-validation/calern-metadata-search/calern-tops-esd-review-20261014.md`.


### 2026-10-14: Calern native ESD block evidence captured

Supersedes the earlier missing-block-evidence note. Native Periodogram and
Average each yielded ten positive-weight blocks. Periodogram exactly matched
the retained +0.005709931783844678 px correction. Deleting one block gives
0.005599669349..0.005764062605 px; Average gives +0.010191627159 px overall.
These are influence diagnostics, not independent residual accuracy or confidence
intervals. Native run exit 0 (109.078 s); provenance and summary recomputation
audit passed. No new downloads or production algorithm changes. Scientific
readiness remains NOT_VALIDATED; independent residual/phase acceptance and
ASF/CDSE same-burst complex equivalence remain open. Evidence: work/cd14a;
review: work/paris-validation/calern-metadata-search/calern-esd-block-review-20261014.md.


### 2026-10-14: Calern provider phase and held-out residual checks

One explicitly authorized ASF 2019-08-22 IW1/VV burst 187128 acquired:
132,429,604 bytes (160,000,000-byte cap). All 32,848,144 complex samples
exactly match retained CDSE; 29,868,621 valid nonzero phase samples have
zero difference. Direct original SAFE native deramp FAILED equivalence;
Doppler table lengths and native first-line-time context differ. Through
upstream offline burst2safe with the original parent XML/index 7, both
providers preserve every source sample and give exactly equal I/Q and
deramp phase on the 800x1498 crop. This supersedes the blanket untested
provider note for this pair only; original SAFE reader paths are not
interchangeable. Agreement does not prove physical common phase correctness.

A different masked amplitude-only estimator on 9 interior centers x 3
window sizes gave median correction [-0.04,-0.02] output pixels; spatial,
window and signal sensitivity remain substantial. It is independent of the
ESD statistic, not independent physical truth or demonstrated 0.005-pixel
precision. Numerical and provenance audits passed. Scientific readiness
remains NOT_VALIDATED; independent phase/geodetic accuracy acceptance and
whole mixed-provider multiburst validation remain open. No production
algorithm changed. Review and evidence:
work/paris-validation/calern-metadata-search/calern-phase-residual-review-20261014.md
work/paris-validation/calern-metadata-search/calern-phase-residual-closeout-20261014.json


### 2026-10-14: Calern DC-table effect isolated; before-control matched

Three controlled copies isolate DC-list composition as sufficient to reproduce
the direct ASF/CDSE native deramp difference for the tested burst. Acquisition
start/stop alone changes no output sample. Original archives remain untouched.
Audited ce14/cf14 dependencies use canonical burst2safe sources, not ct14
deramped rasters. Old cg14 before-control had a different metadata context.
New cmg14 omits only ESD from the retained graph; master I/Q exactly match
ce14 (2,396,800 samples per channel). Matched amplitude medians [azimuth,range]
change [-0.04,+0.05] to [-0.04,-0.02] px; all after-estimates equal prior cr14b.
Spatial/window sensitivity remains; no physical phase precision accepted.
Native controls and provenance/numerical audits passed. No downloads or
production algorithms changed. Scientific readiness remains NOT_VALIDATED.
Evidence: work/cx14, work/cmg14, work/cr14c. Review:
work/paris-validation/calern-metadata-search/calern-metadata-isolation-review-20261014.md


### 2026-10-14: Calern mixed-provider three-burst / two-overlap control

Offline canonical assembly and SNAP reading preserve all 197,088,864 complex
source samples exactly. Both native ESD estimators expose 20 positive-weight
blocks across two overlaps. Periodogram overlap corrections +0.0057099364 and
+0.0055402650 px; Average +0.0101915520 and +0.0143088065 px. Estimator disagreement
remains; block stability is not independent accuracy. Native range corrections
+0.125, +0.09375, 0 px include no independent confidence flag for the last value.
Separate amplitude check accepts 26/27 fixed patches; range medians +0.02,
-0.01, +0.03 px. Provenance/hash/native-metadata audit passed. No downloads.
Scientific readiness remains NOT_VALIDATED. Review:
work/paris-validation/calern-metadata-search/calern-three-burst-review-20261014.md


### 2026-10-14: external phase-reference preparation

Independent complex arithmetic verified on 27 fixed patches of ce314 I/Q;
raw spatial phase dispersion is not physical phase error. Downloaded bounded
public NGL IGS20 GRAS series and format specification (no SAR/authentication).
Both 2019-08-10/22 daily estimates exist: delta ENU [+2.147,-0.730,-3.806] mm,
formal sigma [1.052,1.300,4.281] mm assuming zero cross-epoch covariance.
No SAR/GNSS accuracy comparison yet: 2019 GRAS/GRCC local tie stability,
phase-center suitability, reference/LOS/atmospheric/ambiguity treatment remain
required. Scientific readiness NOT_VALIDATED. Evidence work/cphase14/review-uk.md.


### 2026-10-14: Calern external LOS feasibility and target extraction

Projected retained GRAS daily ENU delta onto orbit-derived secondary LOS at
GRAS: -4.2579 mm (positive toward satellite), formal sigma 3.5700 mm assuming
zero cross-epoch covariance; excludes atmosphere, sampling and GRAS/GRCC tie.
This daily reference alone cannot establish sub-mm phase accuracy. Audited
corrected cf14 target extraction across 45 fixed center/window variants; central
1-to-11-pixel window phase change 0.048509 rad is sensitivity, not error.
No SAR-minus-GNSS residual fitted; reference/atmosphere/height/tie unresolved.
No new payloads. Scientific readiness NOT_VALIDATED. Evidence work/cbudget14/review-uk.md.


### 2026-10-14: observed GRAS troposphere at SAR epochs

Bounded public NGL 2019 trop archive acquired (4 MiB cap), two retained days
verified at 288 records/day, 300-second spacing. Zenith delay delta +13.541 mm
(UTC-label scenario), +13.475 mm (GPS/UTC+18 scenario). Secant slant sensitivity
+16.365/+16.285 mm; NOT applied to SAR (time scale, VMF1/gradients/height/spatial
transfer and differential phase reference remain unresolved). Published
March 2019/2021 leveling is not an August 10/22 local-tie motion measurement.
Physical accuracy remains NOT_VALIDATED; no fitted SAR-minus-GNSS residual.
Evidence work/catmo14/review-uk.md. No new SAR payloads.


### 2026-10-14: Calern surveyed height and angular transfer sensitivity

Retained epoch-propagated apex WGS84 height 1320.36187 m; local bilinear
SRTM+EGM96 1314.08491 m, difference 6.27696 m. Fixed-lat/lon zero-Doppler
geometric phase sensitivity -0.00019555 rad/m, survey-minus-DEM effect
-0.00122462 rad (diagnostic sign; NOT applied to native SAR). Checked ECEF
roundtrip, geoid grid poles/seams, finite differences and source hashes.
GRAS/GRCC separation 111.62 m; identical-ZTD secant angular transfer changes
the two-date difference by +0.001254 mm, not a spatial-atmosphere estimate.
No new downloads or raster changes. Physical accuracy NOT_VALIDATED:
external differential reference and atmosphere/local-tie uncertainty absent.
Evidence work/chgeo14/review-uk.md.


### 2026-10-14: independent Calern reference dataset identified

EEA CIS2 UID 829 lists Calern corner-reflector time series/positioning
(levelling/GNSS), originator IGN UID 130, temporal coverage from 2018, Excel,
Restricted policy. Anonymous catalogue HTTP 200 archived with SHA-256; no
measurement payload accessed. Open search found no suitable August 10/22
2019 external series. Exact data request prepared, NOT sent. Physical accuracy
NOT_VALIDATED pending suitable external measurements and datum/uncertainty
contracts. No new SAR. Evidence work/cexternal14/review-uk.md.


### 2026-10-14: open Calern manuscript data extracted

HAL full manuscript retrieved and read (19 pages, PDF SHA-256 retained).
Table 2 GRAS-to-CR ECEF tie [13.184,107.821,-25.713] m and frame/epoch-specific
apex coordinates extracted. Section 3.4 gives 18-image SNAP-StaMPS study and
reflector temporal spread 0.46-0.76 mm for five lowest-spread PS after local
referencing, not independent physical accuracy. No August 10/22 ground-truth
table or covariance found in manuscript; plotted SAR series is not external
truth. No correspondence or SAR acquisition. NOT_VALIDATED.
Evidence work/carticles14/review-uk.md and extracted-calern-data.json.


### Calern independent ISCE2 diagnostic (2026-10-14)
Native ISCE2 topo/geo2rdr/resamp_withCarrier/generateIgram completed for retained 2019-08-10/22 IW1/VV, three bursts, range AOI 11000:12800. Three numerical complex IFGs exported; 119 file hashes verified. First SNAP comparison: 27 patches, median amplitude correlation 0.9979294, raw wrapped RMS 1.4631714 rad, locally constant-centered RMS 0.1844346 rad. ISCE2 ESD not applied; phase datum/geometry differences remain unresolved. Scientific readiness remains NOT_VALIDATED. Evidence: work/cifg-reference14/isce2-review-uk.md. No production processor integration or new SAR acquisition.


### Calern ISCE2 raw phase and native ESD diagnostic (2026-10-15)
Raw no-flattening comparison median wrapped RMS 0.2008332 rad; native ESD (-0.00168552 pixels, 143 multilooked points from only one overlap at default coherence 0.95) applied independently, comparison RMS 0.1892260 rad on non-overlap patches. Native ISCE geometric correction agrees with direct EOF zero-Doppler/8-state Lagrange ranges to max 0.00219145 rad at 27 native geometry points. SNAP geometric correction differences remain unresolved; no external physical accuracy acceptance. Evidence: work/cifg-reference15/review-uk.md. Scientific readiness NOT_VALIDATED.


### Calern geometric phase diagnostic correction (2026-10-15)
Earlier SNAP geometric-phase results from early-subset graphs are excluded from accuracy evidence: native coordinates were displaced 49–51 km. Original data and historical artifacts retained. Diagnostic original-grid restoration verifies all available I/Q samples exactly; missing outside support remains zero. Native SNAP correction-before-subset completed. Orbit polynomial degree 3 remains unsuitable in this diagnostic; degree 5 gives median SNAP/ISCE2 ESD+flattened wrapped RMS 0.188429 rad over 27 patches (one patch only 67 valid pairs). At 26 nonzero native SNAP geometry points, direct EOF/Lagrange zero-Doppler correction agrees within 0.004168082 rad; one zero-amplitude point excluded explicitly. Degree selection is diagnostic, not blind validation. Physical displacement accuracy remains NOT_VALIDATED. Evidence: work/cifg-reference16/review-uk.md and historical-result-exclusions.json. Old cf14/cifg14/cifg15 SNAP geometry interpretations must not be used as physical accuracy evidence. No new SAR download or production processor integration.


### Calern physical validation feasibility (2026-10-15)
Corrected target-window SNAP/ISCE2 phase differences 0.01762–0.02145 rad remain processor diagnostics. GRAS LOS -4.258 mm, formal sigma 3.570 mm rechecked from retained GNSS hashes; no SAR-minus-GNSS residual because reflector tie, datum, instantaneous epochs and atmosphere remain unresolved. Open ground-truth candidate DOI 10.17632/gtxcgbz789.1 identified (levelling/GNSS, 2018–2019, CC-BY-4.0); file inventory/content not acquired due HTTP403 and unavailable browser runtime. No new SAR or ground-truth files. Need verify actual benchmark files before planning bounded SAR acquisition. Physical status NOT_VALIDATED. Evidence work/cphysical17/review-uk.md.


### Polish ground-control workbook received (2026-10-15)
User supplied niwelacja_reflektory_SAR.xlsx (SHA256 1db80901375cb47ad6861929c9b5734f107fd29878531472679213d51f1a05c0). Five CRs, 2018/2019 PL-ETRF2000 GRS80h and PL-KRON86-NH; 30 arithmetic formulas independently reconciled to cached values. Vertical changes CR01 -457.1, CR02 -215.9, CR03 -49.9, CR04 -20.5, CR06 -15.3 mm. Both height differences identical with constant height anomaly; do not count as independent measurements. Exact dates/covariance absent, 2020 empty. Article campaign dates remain separate external context. Ground-control candidate available; no SAR processing/accuracy acceptance or downloads yet. Evidence work/cgroundtruth18/review-uk.md, ground-control.json. NOT_VALIDATED.


### Bounded cleanup and Polish SAR metadata feasibility (2026-10-15)
User-authorized cleanup removed 39 reproducible/failed derived numerical files (6,914,612,208 bytes), retaining source SAR, EOF/DEM, successful outputs, reports/logs/headers and pre-deletion SHA256 manifest. Free C: increased from 8.64 to 15.56 GB. Remaining 60 reference16 manifest artifacts rehashed successfully; 4 restored-grid rasters intentionally removed and tombstoned. Evidence work/cleanup-20261015/review-uk.md.
Article explicitly links DOI ground truth. Two ASF metadata-only queries (38,508 bytes, 16 records) confirm ASC175 2018-07-04/2019-06-29 full five-point scene-footprint coverage; adjacent slices are partial coverage, not separate epochs. DESC51/124 alternatives exist. Burst coverage, time-network, reference and uncertainty remain unresolved; no SAR acquisition or physical acceptance. Evidence work/cgroundtruth18/sar-feasibility-uk.md. NOT_VALIDATED.


### Polish burst-network metadata audit (2026-10-15)
ASC175 one burst 175_374035_IW2: 61 dates, all five catalogue points covered, ~9.808 GB TIFF. DESC124: 122 records are 61 dates of two adjacent bursts; main 124_264971_IW1 alone covers all five each date, ~8.141 GB TIFF. Six-day metadata spacing does not establish phase connectivity. Proposed two-date DESC124 visibility-only pilot 2019-06-20/26, 180,000,000-byte archive cap, 360,000,000-byte aggregate including bounded XML and retry traffic; awaiting bounded download authorization. No SAR downloaded, no ESD/physical validation. Evidence work/cburst19/review-uk.md and pilot-plan.json. NOT_VALIDATED.

### Polish two-date pilot acquisition completed (2026-10-15)
User authorized increased bounded downloads. DESC124/264971 IW1 VV 2019-06-20/26: two TIFF and two XML, 280,952,854 source bytes. Limits 250 MB/TIFF, 8 MB/XML, 520 MB total; conservative transfer accounting 493,407,400 including interrupted overlapping attempts. Single-process file lock and progress receipts added. SHA256 rechecked; XML satellite/swath/polarization/index7/time checked; both TIFF fully decoded to complex64, 1504x22284/22285. Three nonzero finite 32x32 reader windows per date. No physical accuracy, reflector visibility, annual phase continuity or ESD acceptance. NOT_VALIDATED. Evidence work/cburst19/download-review-uk.md, downloads/receipt.json, reader-validation.json. Next: locate five reflectors and assess usable phase support.

### Polish pilot reflector-window diagnostic (2026-10-15)
Offline annotation-orbit zero-Doppler projection of five 2019 GRS80 controls into each June burst: all 10 predictions inside first/last valid sample support. Four targets have strong local peaks within <1 row and ~1-2 range pixels of predictions on both dates. CR03 June26 has a stronger competing neighbor; a closer local peak is 8.228 dB below that maximum, so independent peak picking is unsafe. Hermite vs 8-state Lagrange same-orbit projections differ by <=0.000582 row / 0.000089 range pixel: numerical agreement only. Peak/median is not SCR/coherence; no raw TOPS phase comparison, no physical validation. NOT_VALIDATED. Evidence work/cburst19/control-windows-review-uk.md, control-windows.json, locate_controls.py. Next: reader/SAFE adaptation and small native-geometry coregistration; preserve CR03 ambiguity.

### Polish coregistration preflight (2026-10-15)
Upstream local2safe assembled both June epochs offline; every complex source sample compared exactly, zero mismatches. Native WSL ISCE2 Sentinel1 parse and virtual extraction passed for both, one burst each, embedded annotation orbit only (not InSAR grade). Amplitude-only log-power diagnostic excluding central 11x11 target: 65x65/97x97 windows at all five controls select integer residual [0,0] around predicted orbit shift; NCC 0.202-0.530, no boundary hits. No complex resampling, phase comparison, DEM topo, deramp/reramp, precise orbit processing or ESD performed. Additional one DEM and two precise EOF downloads <=80 MB requested, awaiting explicit answer; no new downloads. Evidence work/cburst19/coreg-preflight-review-uk.md, safe-inputs/execution.json, isce-inputs/execution.json, amplitude-alignment.json. Scientific readiness NOT_VALIDATED.

### Polish precise-orbit DEM geometric coregistration (2026-10-15)
Authorized one DEM + two ESA precise orbits <=80 MB: 19,945,389 bytes incl. ESA listings; ZIP CRC, hashes, orbit coverage/units and five-point DEM support passed. SRTM40_02 EGM96 heights converted using retained local EGM96 grid, h=H+N (40.377-42.671 m over crop). Native WSL ISCE2 precise-orbit reader -> 1504x1000 range crop -> topo -> geo2rdr -> resamp_withCarrier -> generateIgram completed offline. First Windows-backed shelve chmod failure retained; r2 native /tmp success copied to workspace. Unflattened IFG, no ESD or physical accuracy acceptance. 1,410,555 common valid IFG/pair pixels agree with master*conj(secondary), max relative error 1.142e-7; 6769 nonzero pairs excluded by IFG mask. 5x5 complex local correlation 0.900-0.958; CR03 declines to .407 at9x9 and .235 at17x17, target ambiguity persists. NOT_VALIDATED. Evidence work/cburst19/coregistration-review-uk.md, auxiliary/receipt.json, coregistration-r2/execution.json and output-qc.json. Next: geometry phase correction and residual subpixel/target-isolation checks. VRTs still reference native /tmp paths; preserve/rebase before cleanup.

### Polish native flattening and residual estimator sensitivity (2026-10-15)
Native generateIgram -f completed offline in separate output. 1,410,555 valid pixels match float64 offset-phase formula: max wrapped 5.750e-8 rad, RMS1.266e-8. Recomputed secondary orbit.geo2rdr at five topo coordinates differs from native float32 offset correction <=0.000467 rad (same-orbit numerical check, not independent truth). Secondary-master startingRange=+0.107300052885 m: native pixel-offset flatten leaves a constant full-range geometry term +24.309992895 rad; explicit additional exp(-i*term) needed for full range difference, no phase fitting applied. Bilinear log-power residual estimator yields ~0.24-0.39px, but padded Fourier shifts mostly ~0.00-0.085px; CR04 row .219/.095 for65/97 windows, method/window sensitivity retained. No residual shifts applied, no ESD/phase accuracy acceptance. CR03 phase changes .057rad between5x5/9x9 and nearby competing bright target remains ambiguous. NOT_VALIDATED. Evidence work/cburst19/phase-check-review-uk.md, phase-check/results.json, residual-fourier.json. Next: fixed reflector identification/isolation and TOPS azimuth phase-sensitivity/residual check; not annual physical validation.

### CORRECTION: Polish flatten ownership and measured TOPS sensitivity (2026-10-15)
Native resamp_withCarrier default flatten=True: original coregistration-r2/ifg already once corrected. Later phase-check/ifg-flat is DOUBLE corrected and excluded; previous unflattened wording, phase interpretation and extra constant-range correction recommendation withdrawn. Controlled --noflat resampling + generateIgram -f vs default resampling + IFG agrees over1,410,555 pixels RMS4.696e-8 rad/max2.840e-7 (implementation consistency only). Actual offset perturbations +/-0.001,+/-0.01px produce5x5 phase response ~21-27rad/azimuth px. First perturbation series excluded because copied offset XML referenced baseline; r2 rebinds headers and asserts changed complex output. Fixed master-peak3x3/9x9 power fraction CR03 falls72.0%->7.5%, secondary competing maximum [+1,+4]px and central pixel -9.663dB; exclude CR03 from reliable phase control. Other targets fractions75-88%. No ESD, measured real azimuth error, physical or annual validation. NOT_VALIDATED. Current evidence work/cburst19/tops-sensitivity-review-uk.md, flatten-ownership/results.json, tops-sensitivity-r2/results.json, tops-sensitivity/fixed-target-support.json. Adjacent burst/overlap needed for ESD, not yet authorized or downloaded.

### Four Polish candidates retained; adjacent ESD scope concretized (2026-10-15)
User agreed to proceed without CR03. Retain CR01/02/04/06 as candidates only, no stable reference or physical acceptance. Reuse correct once-flattened fixed-master phases in four-control-selection.json. Existing original parent XML and ASF catalogue establish exact264972 IW1 VV index8 on both June20/26 dates, same parents as existingindex7. Annotation-only nearest-line support withinrange18000:19000 gives123/124rows (~123k/124kpixels), not coherence or ESD acceptance. Local neighbor TIFF absent. Requested explicit two-new-TIFF authorization <=250MB each/520MB aggregate, reuse XML/EOF; no payload downloaded pending answer. Native overlap_withDEM and estimateAzimuthMisreg available. Existing DEM coverage must be assessed for overlap; full neighbor extends below50N, not silently assumed covered. Evidence work/cburst19/four-controls-esd-review-uk.md, esd-overlap-plan.json. NOT_VALIDATED.


### Polish native ESD overlap and failed scale gate (2026-10-15)
Authorized adjacent264972 IW1/VV TIFFs June20/26 downloaded:268172092 source bytes,268213688 network body bytes <=520MB. SHA256 rechecked, dual-burst SAFE134063552 complex samples exact. Native overlap topo/geo2rdr/resampling/IFGs/ESD completed offline inside DEM; once flatten only. 5x15 looks ->24x66; threshold.95 has0 eligible samples. Lower-threshold medians -.000676 to-.001036px are diagnostic and NOT accepted: controlled +.001px perturbation in BOTH maps recovers -.000329264px median/118886pixels, scale gate unresolved. First partial-map perturbation excluded, retained. No real correction applied. Next: audit offset temporal coordinates vs full-source carrier/frequency formula; do not fit arbitrary factor or claim mm accuracy. CR03 excluded, four candidates retained. Evidence work/cburst19/esd-review-uk.md, esd-estimate/results.json and known-offset-response-r2.json. NOT_VALIDATED. Preserve native /tmp VRT targets.


### Polish ESD coordinate scale localized; quality gate still open (2026-10-15)
Analytical secondary carrier derivative at actual source_row=local_row+geo2rdr_offset gives ~-60.783rad/px. Native factor ~+182.355 combines master60.815 and secondary121.540 with topStart/botStart added to source-referenced offsets; conventions differ from secondary-only perturbation. Not a universal upstream bug claim. Separate analytical factor recovers imposed+.001,+.01,-.01 as+.000987826,+.010003200,-.010003165px; actual float32 deltas explain small-probe median deviation. Observed/predicted phase median ratios .99978-.99982; same-source numerical consistency only. Offline width4000 overlap native processing completed inside existing DEM,24x266 multilooked. Threshold.95 yields only4 spatially correlated points; native estimate retained EXCLUDED, exploratory analytical estimates NOT_ACCEPTED. No correction/downloads, no independent physical or annual accuracy. Current work/cburst19/esd-scale-review-uk.md, esd-coordinate-audit/scale-response.json and wide-exploratory-estimate.json. NOT_VALIDATED. Preserve /tmp VRT targets. Next scientific gate requires adequate coherent support and independent processor/physical comparison.


### Polish independent SNAP processor comparison completed (2026-10-15)
Offline SNAP read both dual-burst SAFE:134063552 complex source samples exact. Local precise EOF vectors injected into separate metadata copies. Native Back-Geocoding -> Interferogram flat+topo (orbitDegree5) -> final4000x3008 crop completed, no ESD/no early subset. At4 fixed controls, SNAP/ISCE master coordinates differ0.67-2.78m (cross-model, not geolocation truth). 5x5 amplitude correlations.9964-.9993; raw mean phase differences+.6991..+.8774rad, not phase acceptance. Real raw --noflat vs once ISCE audit over1410555pixels matches offset-only correction RMS4.375e-8rad. Separate metadata-only starting-range term+.107300052885m implies diagnostic rotation+.822748334rad; arithmetic variant means become-.12369..+.05461rad, centered RMS.1105-.4498rad. No phase fitting, second full flatten, baseline mutation or new download. Historical double-flat products remain excluded; previous production advice not reinstated. Work/cburst19/snap-independent/review-uk.md, comparison.json and range-origin-diagnostic.json. NOT_VALIDATED. Next separate geometric-model phase from complex resampling on each native coordinate grid; real azimuth/physical/annual gates remain open.


### Polish geometry vs resampling comparison separated (2026-10-15)
Independent numerical 8-state EOF Lagrange zero-Doppler at4 own-coordinate points: SNAP fep+topo agrees with direct geometry <=.002869rad; ISCE offset+metadata-origin <=.001020rad. Shared orbit/DEM, not independent physical reference. Reconstruct raw SNAP IFG via exp(i*(output float32 fep+topo)) and compare true ISCE --noflat. Fixed5x5 cross-amplitude-weighted mean phase differences -.004158,-.003630,+.003386,-.001710rad; weighted RMS .004939-.017384rad, normalized complex correlation .996959-.999385. Unit-weighted RMS .1175-.4711rad retained; bright-target weighting not a universal phase bound. Reconstruction includes float32 correction quantization. No empirical phase fitting or correction applied, no download. Current work/cburst19/snap-independent/review-uk.md, own-coordinate-geometry.json and resampling-phase-comparison.json. Local numerical compatibility improved; real ESD/physical/annual gates NOT_VALIDATED.


### Polish physical-validation stage1 2018 completed, annual gate open (2026-10-15)
User authorized4 burst TIFF,2XML,2precise EOF and larger than1.1GB; executor retained1.1GB cap. Network551575110bytes. Full identity/SHA256/complex decode passed; dual-burst SAFE134060544 complex samples exact. Main short pair native precise-orbit/DEM topo/coreg/once IFG and4000-column overlap completed offline. Fixed master target maxima remain[0,0]secondary forCR01/02/04/06,5x5 correlation .951515-.975075,3x3/9x9 power .814-.916. CR03 excluded. ESD.95 has17samples(16first quarter,1third), nativefactor excluded (~3x coordinate mismatch); analytical+.01px probe recovers+.010012763px/478743pixels. No real ESD correction/annual physical acceptance. Ground annual LOS preliminary -437.315,-128.711,+.841,+1.873mm includes horizontal components, no ground-guided cycle choice.57dates/114newTIFF(~15.210GB) remain for annual network, proposed20GB transfer/5GB staged cache; full network and disposal of only new verified temporary full inputs not yet explicitly authorized. Current work/cburst19/physical-validation/stage1-review-uk.md, protocol-uk.md, annual-network-plan.json. NOT_VALIDATED. Native /tmp links retained.


### Zegveld physical validation: April STWK–ZEGV GNSS/ZTD cross-check (2026-10-17)
Using only retained same-burst April ISCE2 SLC/IFG samples, SAFE-derived per-station zero-Doppler LOS, local NGL TENV3 and retained station ZTD archives: measured STWK−ZEGV phase is −0.8740 rad in local amplitude-peak 3x3 windows and −0.8192 rad at official-coordinate 3x3 windows. GNSS+station-ZTD prediction is −0.9899 rad; wrapped residuals are +0.512 and +0.754 mm LOS. Rough GNSS/ZTD formal RSS is 7.78 mm under independent epoch/station assumptions only. Seasonal counterpart Sept 2025 residual is −8.55 mm; April-Sept difference ~9.06 mm, insufficiently bounded for repeatability with present systematics. This is positive phase compatibility, not acceptance: wrapped cycle, residual orbital/spatial atmospheric phase, and CR-apex-to-ARP survey tie remain open. No new SAR acquisition/products. Reproducible files work/stwk-2025-04-stwk-zegv-relative-check.py and .json. SCIENTIFIC_ACCEPTANCE NOT_VALIDATED. Next: request station geodetic tie data or bound orbit/spatial phase independently; do not infer exact phase-center height from monument height.

### Фінальна матриця наукової валідації STWK–ZEGV (2026-10-17)
Третій незалежний локальний 12-денний інтервал знайдений: 2025-01-22→02-03. За GNSS/ZTD прогнозом залишок STWK–ZEGV +0.92 mm LOS (формальний RSS ~7.58 mm); порівняно з квітнем +0.51 mm/~7.78 mm і вереснем −8.55 mm/~6.84 mm. Це три незалежні часові пари, але січнева — зимова, а оцінювачі phase window не повністю гармонізовані. Критерій майбутнього прийняття записаний як повний residual ≤2σ_total, mean bias 95% CI сумісний з нулем і repeatability у тому ж повному budget; жодного циклу не вибирати за GNSS. Відсутні: surveyed CR-apex-to-ARP tie, незалежна межа залишкової орбіти (потрібен 4-й незалежний неколінеарний геодезичний target або зовнішня межа), SAR-only cycle resolution. Стан лишається SCIENTIFIC_ACCEPTANCE NOT_VALIDATED. Повна матриця: work/STWK_ZEGV_FINAL_CLOSEOUT_20261017_UK.md; January sampler/check: work/stwk-2025-01-22-02-03-stwk-zegv-sample.py, work/stwk-2025-01-22-02-03-stwk-zegv-gnss-check.py.

### STWK–ZEGV: спільний phase estimator і перевірка ідентифікованості (2026-10-17)
Повторно обчислено три задані 12-денні пари з наявних ISCE2 IFG/SLC тим самим амплітудно-зваженим круговим 3×3 estimator і маскою finite/nonzero IFG + master/secondary SLC: спостережені STWK−ZEGV фази +1.0292, −0.8740, −2.1499 rad (січень, квітень, вересень). Після раніше незалежно обчислених GNSS+station-ZTD прогнозів wrapped залишки +0.1839, +0.1159, −1.5955 rad; у конвенції toward-platform це −0.81, −0.51, +7.04 mm modulo 27.73288 mm. Вереснева фаза змінилася на +0.3405 rad від попереднього window/sample через узгоджений full-resolution estimator.

Повні міжкомпонентні та міжпарні коваріації не доступні: формальні GNSS+station-ZTD RSS 7.58/7.78/6.85 mm — лише діагностичні припущення незалежності. SAR temporal graph із заданих пар має 6 дат, 3 компоненти та cycle rank 0; кожне ціле фазове число лишається вільним. У вересні площина на трьох станціях має 0 residual dof, а орбітальна й атмосферна площини дають однакові стовпці дизайну й не розділяються. Поточний абсолютний результат лишається SCIENTIFIC_ACCEPTANCE NOT_VALIDATED.

Найменший локальний SAR-only шлях — перевірити когерентність додаткових ребер між уже збереженими SAFE/SLC датами, побудувати замкнуту/зв’язну мережу та виконати SAR-only unwrap/closure; потрібні щонайменше 3 додаткові ребра для з’єднання теперішніх трьох компонентів і одного циклу, але перехресезонна когерентність не підтверджена. Для orbit/atmosphere separation потрібне незалежне просторове атмосферне обмеження або межа похибки орбіти; додаткова неколінеарна геодезична ціль дасть перевірку сумарного ramp, але сама по собі не зніме аліасування.

Відтворення й математична діагностика: `work/stwk-harmonized-phase-3pairs.py`, `work/stwk-harmonized-phase-3pairs-20261017.json`, `work/stwk-covariance-observability-report.py`, `work/stwk-covariance-observability-20261017.json`, `work/STWK_ZEGV_HARMONIZED_ANALYSIS_20261017_UK.md`. Нові SAR дані не завантажувалися; нові тести не запускалися.

- [ ] **P4.3. AQUA-InSAR (майбутній окремий напрям).** Розробити адаптивний,
  пояснюваний метод автоматичного контролю якості InSAR, вибору параметрів та
  пропонування корекцій помилок. Не починати реалізацію до завершення основного
  P1 processing path і базових geodesy/quality контрактів P2.2; не змінювати
  чинний ланцюжок заради AQUA. Передбачити ізольовану межу `processing/aqua.py`:
  на вході — immutable маніфест запуску й виміряні diagnostics/quality report;
  на виході — версійовані рекомендації, причини/показники та окремі candidate
  corrections, без перезапису сирих даних або прийнятих продуктів. Кожну
  рекомендацію перевіряти на frozen real-data cases із held-out датами/ділянками,
  порівнянням із фіксованою базовою процедурою та незалежними геодезичними
  вимірюваннями; до такого експерименту не називати метод науково підтвердженим.
  Це перспективна ціль, окрема від незавершеної обов'язкової наукової валідації
  основного вимірювального ланцюжка на ZEGV/CBW1.


### Review increment 2A — 2026-11-24

D01-D03: added CLI output/read-set protection and write-once reports, required
DIMAP/ENVI artifact checks before completion in the three reviewed runners,
and nonzero verification exits for mismatch/incomplete evidence.
This is a bounded safety increment, not completion of P2.1 or scientific admission.
Actual tests, environment limits and remaining blockers: [REVIEW_PROGRESS.md](docs/REVIEW_PROGRESS.md).

### Review increment 2B — 2026-11-24

D04-D07 are unit verified for selected-product coverage, downstream threshold enforcement,
exact selected-plan binding and actual GeoTIFF grid metadata. This does not close native
engine integration or scientific acceptance. See `docs/REVIEW_PROGRESS.md`.

### Review increment 2C - 2026-11-24

D08 and D27 have regression coverage for recursive package identity and unbound test counts.
Hidden ignored helper execution is fail-closed for the cited diagnostics; exact unavailable
helpers were not reconstructed. The stale tracked wheel was removed because it differed from
source. A new wheel build/install smoke and the full diagnostics dependency profile remain
blocked in this offline environment. Pair-review ambiguity and scientific-promotion rejection
are unit verified. Stop before 2D.

### Review increment 2D - 2026-11-24

D11-D13 are unit verified in the bounded local scope. The multiburst native adapter now owns
a process tree, retains bounded stdout/stderr logs, and prevents child writes after success,
deadline or cancellation on the tested Windows host. The reviewed ESD control uses an
attempt-owned SNAP home and freshness/graph binding for required sidecars. Local TIFF/XML
imports recover safely after invalid staging or a crash between asset publication and receipt.
This does not complete G01 durable multiworker execution or native SNAP integration. Stop
before 2E.

### Review increment 2F - 2026-11-26

D18-D22 now have scoped regression coverage for circular statistics, explicit deburst terminal
policy, timezone-aware orbit inputs, optimized-mode data guards and complex-integer SAFE I/Q
identity. Two cached SAFE TIFF headers pass the strict complex-integer contract. Native deburst
endpoint/time-scale acceptance remains unresolved. See `docs/REVIEW_PROGRESS.md`; continue with
D25/D26/D28 under the user's current instruction.

### Review increment 2E - 2026-11-26

D14-D17 now have strict CDSE identity/time validation, streaming response and end-to-end deadline
limits, exclusive staging with atomic no-clobber publication, and ASF physical-attempt accounting.
Targeted regression tests pass. See `docs/REVIEW_PROGRESS.md`; mocked provider tests do not establish
live-provider or scientific readiness. Continue with D18-D22 under the user's current instruction.

### Review increment 2J - 2026-11-26

G02: added a read-only evidence-ledger evaluator with bounded inputs, path/hash integrity,
uncertainty-scope and held-out evidence checks. Gate PASS never changes scientific readiness,
which remains NOT_VALIDATED. This does not complete P2.2, geodetic quality metrics, or integration
with the historical closeout ledger. See `docs/REVIEW_PROGRESS.md` and
`work/review-20261126/g02-ledger-core.json`.

### ASF multi-date stack integration — 2026-12-06

- [x] Add metadata-only full-stack selection validation, GeoJSON/BBOX/control-point
  inputs, exact selected TIFF/XML
  acquisition through the existing bounded transport/cache, checkpointed SAFE
  assembly through pinned offline `burst2safe 2.0.3 burst2stack`, explicit download
  confirmation, CLI/Native Desktop queue entry points, and Desktop GeoJSON/BBOX/
  control-point plus date/direction metadata search that produces the same plan.
- [x] Run upstream `burst2stack` once for each batch of missing planned epochs in
  an isolated worker. Bind its search/grouping/download adapters to exact verified
  plan assets; keep upstream `Safe.check_group_validity` and SAFE construction.
  Verify scene identities, asset inventory/hashes, output paths and per-epoch
  completion evidence; no worker-side ASF search/network access.
- [x] Add a hash-bound SAFE-path handoff from completed ASF stack reports into the
  existing `safe_ps`/`safe_sbas` form without copying the products. Master, precise
  orbit, DEM and ESD/support remain explicit user inputs and preflight gates.
- [x] Keep SAFE status structural only (`NOT_VALIDATED`); record ASF upstream commit,
  license discrepancy, asset hashes, quotas, and per-epoch runtime manifest identity
  across checkpointed SAFE reuse.
- [x] Make the pinned private ASF/GDAL/PROJ runtime mandatory for portable/Setup;
  fail the builder and payload acceptance instead of emitting a package with ASF
  stack support disabled. The Windows smoke gate checks both upstream entry points,
  GDAL and PROJ.
- [x] `check_project.py` passes in `.venv312` (Python 3.12.16; 318 Python files
  compiled; declared dependency pins match). Report: `work/project-check-asf-burst2stack-final-20261206.json`.
- [x] Release-source preflight passes 27/27 with no missing inputs or stale
  references: `work/native-release-inputs-burst2stack-final-20261206.json`.
- [x] Current ASF worker and resume suite: **11 passed**. JUnit:
  `work/asf-burst2stack-targeted-final-20261206.xml`. Synthetic transport/runtime/
  Safe doubles only; zero provider requests.
- [x] Full repository suite: **2,000 passed, 21 skipped, 23 subtests passed** in
  450.39 seconds. JUnit: `work/asf-integration-full-suite-final-20261206.xml`.
- [x] Portable/Setup was built and Windows-accepted in [run #49](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47640606415) on source `0e20a10401957f01dddfcc1cf88d88f9eca6c1c7`. Portable SHA-256: `c10755c1870de7d9ce990d3daef3960d3283c6f22a832e71307c2c476b645ae4`; Setup: `c4492553354d7395a6c8bc9c58ebc186ba6b1974b215a6405f24df27aaf271a0`; acceptance artifact: `85a6a2355e2eea6aeebf97ac2c6b3bfb6131e7c89be824dedbe1c34afa22bc64`. No Sentinel assets were downloaded.
- [ ] Numerical pilot remains blocked on campaign input, a complete independent
  MintPy 1.6.2 export, candidate/provenance receipt, geometry/time assets, and
  owner-frozen policy plus selected observation support. MintPy is the independent
  reference route, not the candidate engine. The metadata-only fixture is not a
  reference product; no comparison was run and scientific readiness remains
  `NOT_VALIDATED`.

### SARVEX design-kit continuation — 2026-12-13

- [x] Add ArcGIS World Imagery and hybrid-with-labels map modes through the local
  backend proxy; persist the selected map mode with its project.
- [x] Apply the requested design-kit workflow and keep local project data isolated.
- [x] Focused desktop/service/project suite: **16 passed**; JavaScript syntax and
  `git diff --check` pass. UI smoke used local tile fixtures only.
- [ ] Implement and validate the scientific recommender for guided mode. Until then,
  the UI states that scientific parameters are not chosen automatically and stores
  no generated `automatic_decisions` record.
- [ ] Configure Earthdata OAuth app registration/redirect URI and verify the required
  `asf-urs` cookie flow with the private ASF runtime.
- [ ] Build and accept Portable/Setup for the current source revision. This checkout
  currently has a wheel only; local installer/compiler tools were unavailable.
- [ ] Scientific acceptance remains `NOT_VALIDATED`; no real SAR data were processed.
  Details: `reports/sarvex-design-kit-resume-2026-12-13/SARVEX_DESIGN_KIT_CLOSEOUT_20261213_UK.md`.

### SARVEX satellite basemap — 2026-12-16

- [x] Add NASA GIBS Landsat WELD as the default satellite source and retain
  Sentinel-2 and OSM selection. Local browser overview and zoom checked.
- [ ] Verify the updated installed Windows package and the user's network.
  See [local evidence](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-16_UK.md).

### SARVEX map access and startup — 2026-12-17

- [x] Add an external Google Maps satellite link with the current map center and zoom.
- [x] Separate the startup status from the full engine inspection and retry lost local connections.
- [ ] Verify the current Windows package and network on the user's computer.
- [ ] Consider embedded Google imagery only after reviewing API credentials, billing and permitted use.
  See [local evidence](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-17_UK.md).

### SARVEX Viewer і PS DEM — 2026-12-18

- [x] Додати локальний перегляд, імпорт маніфестів і чергу побудови DEM з абсолютних висот PS.
- [ ] Перевірити незалежну точність на реальних висотах і валідувати встановлену Windows-збірку.
  Див. [межі підтримки](docs/SARVEX_VIEWER_PS_DEM_UK.md).


### Windows regression · 2026-12-27

- Повна регресія — 2467 пройшли, 27 пропущено, 0 помилок.
- Приватний Windows runtime — 35 цільових тестів пройшли. Desktop Launcher перевірено на Windows.
- Portable і Setup зібрано у _s5. Інсталяцію Setup на чистій машині не перевірено.
- Наукова готовність NOT_VALIDATED. Звіт — reports/sarvex-v3-regression-20261227/REGRESSION_UK.md.

### SARVEX automatic ESD prior · 2026-12-29

- [x] Додати автоматичну амплітудну оцінку prior для підготовки IW у Desktop та сховати технічні поля до F5.
- [x] Зберігати перевірюваний SHA-256 звіт оцінки та залишити чинні перевірки ESD.
- [ ] Незалежно перевірити оцінку на реальних Sentinel-1 сценах і встановити межі застосовності. Науковий статус `NOT_VALIDATED`.
  Див. [опис методу](docs/SARVEX_ESD_AUTO_PRIOR_UK.md).

### Повторна перевірка ESD · 2026-12-29

- [x] Додати одну повторну спробу зі зміщеною сіткою та журнал причин відмови.
- [x] Зберегти чинні пороги й блокувати публікацію неповного стеку.
- [ ] Незалежна перевірка на реальних сценах залишається `NOT_VALIDATED`.

### Фонова постановка AOI та інструменти карти · 2026-12-29

- [x] Виконувати перевірку й постановку AOI у фоні з відновлюваним статусом і захистом від повторного запуску.
- [x] Залишити одну кнопку закриття прогресу. Показувати розмір і спільні точки в контекстних панелях інструментів карти.
- [x] Перевірити фонову чергу, синтетичну постановку та інтерфейс у Chrome. `pytest tests/test_aoi_submissions.py tests/test_multi_iw_browser.py -q` — 7 пройшли.
- [ ] Перевірити обробку реальних SLC. Наукова готовність залишається `NOT_VALIDATED`.

### Навігація та карта · 2026-12-29

- [x] У Desktop вжито написання «проект». Кнопка «Назад» відкриває батьківську теку.
- [x] Контекстні панелі карти накладаються поверх карти. Обробка всіх IW у межах AOI запускається одним способом.
- [x] Перевірено навігацію та режими PS/SBAS у Chrome українською й англійською.

### Виконавці GitHub Actions · 2026-12-30

- [x] Перевести звичайну перевірку macOS на `macos-15-intel` після повторних відмов виділення ARM64-виконавця.
- [x] Actions №123 пройшов на Windows, Ubuntu, macOS Intel і Docker. ARM64 доступна через ручний запуск `macos-latest`.

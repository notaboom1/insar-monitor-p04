# Усі prompts: довідковий збірник

Не виконувати як одну мегазадачу. Порядок і зупинки визначені master prompt та module matrix.

---

Файл: `00_MASTER_FIX_SEQUENCE_UK.md`

# Головний послідовний prompt для Codex

Ти продовжуєш вже погоджений InSAR Monitor, а не створюєш нову архітектуру. Працюй з канонічним checkout і не підмінюй p04 пізнішою робочою копією без diff. Прочитай AGENTS.md, README.md, docs/ARCHITECTURE_APPROVED_UK.md, docs/CURRENT_CAPABILITIES_UK.md, docs/P1.2_PREPROCESSING_CONTRACT_UK.md. Потім прочитай AUDIT_UK.md, FINDINGS.json, SOURCE_EXCERPTS.md і правила `01_RUN_ADMISSION_RULES_UK.md` цього пакета. Код аудиту - negative contract probes, не наукові дані.

Мета цього завдання: послідовно усунути підтверджені дефекти, після чого завершувати існуючі модулі до перевірюваних acceptance criteria. Не починай з PS/SBAS, нового frontend або чергового all-pairs run.

## Крок 0. Зафіксуй, що саме ти змінюєш

1. Покажи canonical path, branch/commit, dirty diff, Python executable, module.__file__, installed package/engine identities. Не перезаписуй незакомічені зміни користувача.
2. Зістав архів цього аудиту (SHA256 `31e6d7ea814f4824425bd5084911878f508bec50f42ef94a70a7d870f00ac0d0`) із поточним кодом. Якщо код уже змінився, перевір кожне finding і познач APPLIES/FIXED/NOT_REPRODUCED/BLOCKED із доказом. Не застосовуй старі line numbers як patch.
3. Збережи existing raw data/cache/results. Дані не переносити в Git. Виконувані missing helpers і actual run scripts мають бути tracked або explicit verified external dependency.
4. Запиши свіжий baseline suite. Орієнтир аудиту:581 passed,5 failed,5 skipped на його Linux/Python3.13 середовищі. Це не очікуваний результат для кожної ОС і не мета підгонки.

## Крок 1. Регресійні тести перед виправленням

Запусти `evidence/reproduce_deep_review.py` та `evidence/reproduce_previous_findings.py` на ізольованій копії. Прочитай usage у headers; не всі standalone probes мають --help. Вони не потребують SAR/network. Для кожного актуального дефекту перенеси мінімальний negative case в repository tests. Після fix перевіряй очікувану правильну поведінку, а не те, що старий probe усе ще відтворюється.

Синтетичні SAFE/metadata і mock HTTP дозволені тільки в чітко позначених tests. Не використовуй їх для робочих discovery, science validation або UI, коли provider не відповідає.

## Крок 2. Виправлення у порядку ризику

A. D01, D02, D03: захист входів від output alias; truthfulness execution/exit codes; required artifacts перед success. Негативні тести мають підтвердити незмінність inputs і відсутність помилкового completed.

B. D04, D05, D06, D07: один accepted product set; coverage саме вибраних bursts; незмінність stack/plan binding до preprocessing; strict grid/CRS/metadata completeness. Не приймай problems=[] і hash як доказ правильності геометрії.

C. D08, D09, D10, D23, D24, D27: відтворюване середовище, recursive source identity, installable helpers, current wheel, diagnostic dependencies, module coverage і свіжі test receipts. Відсутній executable helper не відтворюй по пам’яті.

D. D11, D12, D13: process-tree supervision, isolated writable SNAP homes, bounded native logs, cache import recovery, semantic checkpoints. Перевір restart і cancellation без важкого SAR.

E. D14-D17: provider contract parity, strict metadata, реальні attempt/body/deadline/disk caps, no-clobber output. CDSE можна лишити capability-disabled до його acceptance; це не блокує явно ASF-only profile. Не маскуй неготовий CDSE fallback.

F. D18-D22: circular statistics, deburst time-domain contract, UTC, explicit runtime guards, complex I/Q contract. Не виправляй LOS знак чи unwrap branches навмання. D19 і D20 спочатку уточнити за фактичними входами/native contracts, бо аудит чесно відділяє умовні ризики від доведеного дефекту.

G. D25, D26, D28: work-budget, Windows canonical paths, UI stale-request binding. Windows/browser acceptance виконуй на відповідному середовищі; не записуй PASS без нього.

Після кожної групи: мінімальний diff, нові тести, повна локальна regression suite, актуальний список решти defects. Не змішуй ці зміни з великим refactor. Наявні сильні SAFE/transfer/NoData/uncertainty checks не послаблювати.

## Крок 3. Реалізуй правила допуску, а не документ-обіцянку

В існуючих execution.py, quality.py, artifacts.py, CLI/API boundaries реалізуй версійований admission check за `01_RUN_ADMISSION_RULES_UK.md`. MODULE_READY не є ручним bool і не випливає з IMPORTED чи кількості тестів. Рішення обчислюється зі свіжих test/artifact/provider/engine evidence, прив’язаних до поточного code+inputs+scope.

Локальні тести не повинні вимагати готовності всієї production інфраструктури. Bounded pilot може створити відсутні science evidence, але не може обійти structural/resource gates. Full-run і publication мають різні вимоги. Missing required evidence = BLOCKED; ambiguous science = INCONCLUSIVE; blocked не перетворювати на PASS через --force.

## Крок 4. Завершуй модулі окремими інкрементами

Використовуй prompts 02-19 та MODULE_COMPLETION_MATRIX.md. Не запускай усі prompts одночасно. Спочатку environment/contracts/execution і data path, потім quality protocol, preprocessing і реальний ISCE2 pilot. Після acceptance common frontend - обрана гілка SBAS або PS, reference/controls, за потреби ASC/DESC E/U, publication/application integration. AUTO і forecasting не є прихованою передумовою SBAS.

Кожен модуль завершений тільки коли існують реальні функції, wired entry point, negative tests, integration evidence у потрібному environment і задокументовані межі. `IMPLEMENTED=True`, порожня функція, mock wrapper або README не означають завершення. За браку фізичних даних модуль може бути software-ready, але scientific acceptance залишається BLOCKED/INCONCLUSIVE.

## Крок 5. Звіт і зупинка

Поверни Completed / Validation / Problems / Next step; changed files; findings IDs з доказами; exact test commands і passed/failed/skipped; code/engine/environment identities; resource measurements; scopes NOT_VALIDATED. Не називай історичні counts новим прогоном.

На першій ітерації виконай тільки Кроки0-2A, додай початкову machine-readable readiness matrix і зупинись. Повний прогін, великі завантаження й наступний модуль - лише за окремою командою користувача та позитивним admission report. Не видаляй raw/results і не запускай дводенний job заради перевірки orchestration.

---

Файл: `01_RUN_ADMISSION_RULES_UK.md`

# Обов’язковий контракт допуску до тестів, пілота і повного запуску

Це завдання на завершення погоджених execution/quality/artifacts boundaries, не нова архітектура. Сам цей документ НЕ реалізує admission. Codex має інтегрувати правила в backend/CLI; UI лише відображає рішення. До реалізації повний run залишається заблокованим.

## 1. Три незалежні виміри стану

**Execution:** NOT_STARTED / RUNNING / SUCCEEDED / FAILED / CANCELLED / BLOCKED. SUCCEEDED означає, що виконаний artifact contract, а не лише exit0.

**Software capability:** UNIMPLEMENTED / IMPLEMENTED_UNTESTED / UNIT_VERIFIED / INTEGRATION_VERIFIED. Імпорт або зміна IMPLEMENTED не підвищує readiness. INTEGRATION_VERIFIED завжди має scope: OS, Python, engine build, input/product family.

**Scientific decision:** NOT_EVALUATED / PASS / FAIL / INCONCLUSIVE / BLOCKED / NOT_APPLICABLE. PASS має конкретний observable і scope. Ні exit0, ні perfect sample equality, ні processor agreement не встановлюють science PASS.

Не вводь одно загальне READY, що змішує ці поняття. Збережи чинні status names через явну mapping/migration, не змінюй існуючі публічні контракти непомітно.

## 2. Матриця профілів

| Профіль | Обов’язкові передумови | Що не потрібно вимагати |
|---|---|---|
| LOCAL_TEST_SUITE | clean supported env; deterministic bounded fixtures; write protection; tests не запускають network/SAR неявно | Credentials, всі physical datasets, PS/forecasting/PostGIS deployment |
| METADATA_LIVE | provider/schema/UTC/AOI contracts; actual attempt/deadline/body caps; provenance | SLC download, engine, GNSS |
| ACQUIRE_ONE_OR_BOUNDED_LAYOUT | verified selected plan; accepted-product coverage; auth/host limits; disk/bytes/deadline; cache locks; SAFE contract | Повний phase accuracy/PS/SBAS |
| PILOT_COMMON_FRONTEND | real structurally accepted inputs; EOF/DEM/masks; defined master; installed/pinned engine; supervisor/output/cancel; predeclared finite pilot | Повне незалежне science PASS, яке має створити цей пілот |
| FULL_LOS_SBAS_DIAGNOSTIC | попередні gates; integration-verified IFG/unwrapping/MintPy; pilot geometry/support/ESD verdict; declared ambiguity policy; checkpoints; resources | StaMPS, CDSE при ASF-only, forecast, готовий map UI |
| FULL_LOS_PS_DIAGNOSTIC | common frontend; verified merged SLC→StaMPS bridge; actual licensed/available tools; pilot phase/support evidence; resources/checkpoints | MintPy SBAS, forecasting |
| FULL_EU_DIAGNOSTIC | відповідні A/D LOS гілки; common physical support і datum; actual acquisition times; declared north model; covariance/conditioning | Literal один фазовий центр; вигадані одночасні SAR дати |
| SCIENTIFIC_RELEASE | actual science evaluator PASS для claimed scope; independent validation/uncertainty; frozen SAR decisions; immutable artifacts | Автоматичного PASS всіх непотрібних optional modules |
| FULL_APPLICATION | gates обраної science/diagnostic гілки + PostGIS/artifacts/jobs/object-store integration/restart, API/UI publication status consistency | Необрані PS/SBAS/forecast branches |
| AUTO | real bounded selection pilot, supported implemented candidate adapters, пояснення вибору/відмови | Вибору PS/SBAS за одним land-cover label |

`DIAGNOSTIC` не є евфемізмом для accepted product. Результат з FAIL/INCONCLUSIVE не публікується як валідовані зміщення. Якщо вже є нерозрізнювані phase branches, стандартний full processing не запускається просто для повторення того самого evidence. Окремий research experiment дозволяється лише з явною гіпотезою, новою інформацією, обсягом і дозволом користувача.

## 3. Mandatory deny rules перед expensive stage

1. Невідповідність source/engine/input/config/policy hash або невідомий виконуваний helper.
2. Відсутній/неповний/застарілий required artifact; одного існування `.dim` чи `manifest.safe` недостатньо.
3. Втрата stack identity, mixture incompatible orbit/polarization/layout, неповний actual selected AOI support.
4. Неприпустимий CRS/grid/datum/timescale/NoData/units або unknown поле, необхідне саме цьому stage.
5. Required integration test пропущений через missing package, credentials, unavailable engine або dataset. Такий skip не закриває gate; для LOCAL_TEST_SUITE optional live skip допустимий і явно показаний.
6. Немає достатнього диска, заявленого CPU/RAM/time/download budget, cancellable supervisor або очікуваного output schema.
7. Stage output/input alias, non-owned partial, concurrent writer без lease/lock, неузгоджений checkpoint.
8. GNSS validation data вже використані для вибору SAR branch/reference/masks, а результат названий independent validation без розділення estimation/validation.
9. Потрібний science result є FAIL/INCONCLUSIVE, але plan вимагає SCIENTIFIC_RELEASE. NOT_APPLICABLE можливе тільки за явним documented reason і scope, не як обхід failure.

## 4. Readiness evidence contract

Для кожного module/stage зберігати: capability/version; exact source snapshot/dirty diff hash; package/engine/container identity; OS/Python/dependency identity; request/plan/input hashes; scope (provider, layout, sensor, поляризація, CRS, AOI, dates); required tests та їх фактичні outcomes; artifact schema+hashes; policy/version; timestamps; valid/invalidated reason; execution і scientific states окремо.

Створює receipt тільки код, що виконав перевірку. Ручне додавання `ready:true` не приймається. Навіть коректний self-hash receipt не робить його науковою істиною: потрібні перевірені evidence references і відповідність scope. Для локальної роботи hash - перевірка цілісності, не криптографічний підпис провайдера.

Зміна dependency invalidates тільки залежні stages. Зміна GNSS comparison/report не перераховує незмінні raw SLC/IFG. Зміна DEM/орбіти інвалідовує geometry-derived stages. Зміна display filters не змінює native signed arrays. Повторне використання checkpoint можливе тільки після validation outputs і exact semantic key match.

## 5. Fail-fast і late-failure behavior

Admission виконується до бронювання великих ресурсів і повторно перед stage transition. Якщо stage зламався після native exit0, він FAILED. Якщо policy/inputs змінилися між check та launch, запуск BLOCKED. CANCELLED означає, що процесне дерево припинило роботу і більше не пише продукти. Crash-після-publish/до-receipt не трактується як готовий продукт без recovery verification.

Execution має зберігати bounded redacted native stdout/stderr і structured events, але не tokens/presigned URLs. Worker у shell=False; isolated writable home/scratch; shared input caches read-only де можливо. Network-off на Python рівні не називати мережевою ізоляцією native Java/WSL child.

## 6. Acceptance tests для самого admission

Табличні tests всіх профілів і deny rules; required skip; stale receipt; wrong branch; source hash mutation; engine version mutation; input swap; partial artifact; valid diagnostic без final science; denied publication при ambiguous phase; NOT_APPLICABLE із/без аргументації; cancellation; checkpoint collision. API/CLI і worker мають однаково відмовляти, навіть якщо UI надіслав forged ready/status.

Після реалізації покажи machine-readable admission report для одного blocked і одного дозволеного bounded case. Не запускати full run автоматично.

---

Файл: `02_ENVIRONMENT_PROVENANCE_UK.md`

# 02. Канонічне середовище, dependencies, helpers і provenance

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

Немає попередньої code prerequisite; це перший окремий модуль після початкового safety fix.

## Основні файли

pyproject.toml; requirements-*.lock; scripts/check_project.py; provenance.py; installable helper boundaries; CI і відповідні tests.

Пов’язані findings: D08, D09, D10, D23, D24, D27. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Встанови canonical checkout, exact source snapshot і supported environment profiles: API/test та окремі SAR tools. Перевір оголошені requests/asf_search/remotezip та фактичні imports, додай лише потрібні extras. Не встановлюй ISCE2/MATLAB/GDAL в FastAPI environment без підстав.
Замінити top-level-only code_hash на детерміновану версійну identity з relative paths, nested package/scripts/resources, commit+dirty diff. Відокреми runtime source hash від generated reports і великих даних. Не хешуй secrets.
Перенеси наявний helper executable code з work/ у tracked installable modules; source, якого немає, лишити explicit BLOCKED, не синтезувати алгоритм. Main guards, жодних data writes/network на import. Package helpers не залежать від Path(__file__).parents до checkout.
Збудуй новий однозначний wheel, прибери active ambiguity старого 0.3.0. Історичні build/report files познач як historical, не переписуй їх. Smoke поза checkout без PYTHONPATH. Runtime report містить module.__file__, source/build/engine identity.
CI виконує supported test extras і записує JUnit/test IDs, skip reasons, environment і source hash. Нові чисельники беруться лише зі свіжого run. Окремо inventory supported diagnostic scripts і їх side effects.

## Обов’язкові негативні й регресійні перевірки

Nested code change; missing helper; import side effect; installed missing resource; incompatible dependency; changed code з historical test count; unsupported platform; normal/optimized import parity.

## Реальний acceptance

Clean install у задекларованому Python environment, build/install wheel у fresh directory, API/CLI smoke; фактично перевірена Windows/WSL матриця тільки за доступності, інше познач not tested.

## Definition of done

Source/wheel виконують одну реалізацію; жодних прихованих work-code dependencies у підтримуваному шляху; локальна suite відтворюється; build/provenance mutation tests проходять.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `03_EXECUTION_ARTIFACTS_UK.md`

# 03. Execution supervisor, артефакти, cancellation і checkpoints

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02_ENVIRONMENT_PROVENANCE та початковий input/output safety fix; native heavy engine не потрібен для unit fault tests.

## Основні файли

execution.py; artifacts.py; workers/sar.py; workers/scheduler.py; multiburst_runner.py; existing native control runners; CLI/API run boundary.

Пов’язані findings: D01, D02, D03, D11, D12; G01. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Заверши існуючі execution/artifacts модулі, не створи паралельний runner framework. Визнач staged execution contract: immutable inputs+argv+engine identity, owned scratch, очікувані outputs і validators. Status transition SUCCEEDED тільки після перевірених outputs. Науковий статус незалежний.
Для кожного stage використовуй semantic key inputs/config/source/engine/DEM/orbit/scope. Resume знаходить тільки validated matching checkpoint; changed downstream reporting не перераховує raw/coreg stages. Підключи existing local transfer caches без змішування їх із compute checkpoints.
Process tree supervisor: bounded stdout/stderr, startup timeout, total deadline, disk/CPU/RAM admission, cancel TERM/grace/KILL, wait descendants. Windows Job/контейнер і POSIX process group перевіряються окремо. Shared readonly DEM/cache не змішувати з per-run writable SNAP home/logs.
Atomic no-clobber artifact publication+receipt, lock/lease/idempotency. Закрий crash windows before/after rename, before receipt, after broker redelivery. У multiworker profile статус/lease зберігай у погодженому PostgreSQL, не в новому SQLite/Redis. Локальний bounded diagnostic може користуватися existing manifests з чіткою межею durable guarantees.
Онови підтримувані standalone runners використовувати цей контракт мінімальними adapters. Непідтримувані historical scripts не позначай production-ready. Failure reason/output logs зберігаються й при error after native exit0.

## Обов’язкові негативні й регресійні перевірки

exit0/no files; stale/partial DIMAP; wrong dtype/grid/bands; missing sidecar; callback exception after output; concurrent same stage; parent exits child lives; ignores TERM; cancellation; crash/restart; wrong checkpoint key; alias output=input.

## Реальний acceptance

Короткий реально встановлений engine command плюс один обмежений existing data pilot: перевірити artifacts, logs, повторний reuse без нового heavy compute і interruption recovery. Без engine звіт software-only, не INTEGRATION_VERIFIED.

## Definition of done

Реальний stage має truthful terminal state і usable validated outputs; failed/cancelled не продовжують DAG; fresh matching checkpoint економить повтор; evidence містить resource measurements та identities.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `04_CATALOGUE_STACK_SUBSET_UK.md`

# 04. Каталог, stack selection і subset plan як єдиний контракт

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02; source tests запускаються без download. Для live proof потрібен bounded provider access.

## Основні файли

aoi.py; models.py; catalogue.py; http_source.py; stacks.py; planning.py; subset.py; multiburst.py; relevant API/CLI.

Пов’язані findings: D04, D07, D17; частково D05. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Збережи вже правильні UTC/date-only semantics, AOI validation, окремі напрямки/relative orbits і acquisition-vs-slices counting. Не переписуй пошук без потреби.
Після dedup/processing-version selection створи один canonical accepted set. Усі downstream calculations - footprints, AOI coverage, parents, sizes, fullBurstID layout, contiguity - повинні використовувати саме selected IDs. Rejected versions лишаються lineage, не геометричною підмогою.
План містить версії schema/policy, acquisition identities, selected SLC/bursts, query і processing AOI, target/reference scope, explicit unknowns. Preflight перераховує потрібні інваріанти й не довіряє problems=[]/selected=true від клієнта. Повторний check min coverage у multiburst boundary.
Request counters рахують actual HTTP attempts, redirects/retries де релевантно; logical pages/windows окремі. Неповний/invalid catalogue блокує final selection, не повертає fake empty success.
Provider metadata availability, payload-accessible, structure-validated і scientifically accepted - різні поля. Якщо BOTH requested і напрям відсутній, відобрази incomplete scope; не видавай single LOS за combined E/U.

## Обов’язкові негативні й регресійні перевірки

OLD full/NEW partial footprint; duplicate processing versions і reorder; parent rejected version; swapped orbit; slices same pass; time boundary; max request retries; missing acquisition; forged ready plan; antimeridian/invalid rings за чинним supported scope.

## Реальний acceptance

Невеликий новий SLC/BURST metadata query або exact captured live response з provenance; independently recalculate selected coverage/epoch IDs; replay produces equivalent selection. Captured historical fixture не є live completeness proof.

## Definition of done

Canonical plan internally consistent, selected actual support відповідає reports; downstream preparation не може його обійти; real metadata pipeline і replay verified у визначеному scope.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `05_ASF_CACHE_MULTIBURST_UK.md`

# 05. ASF acquisition, local import, cache/resume і multi-burst assembly

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02-04; structural SAFE validators; для отримання payload окремо дозволений byte budget і локальні credentials.

## Основні файли

transfer.py; burst_assets.py; ingestion.py; multiburst.py; multiburst_runner.py; controlled_pair.py; safe_manifest_paths helper; corresponding tests.

Пов’язані findings: D01, D07, D11, D13; G01. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Не ламай наявні strong-ETag resume, host-scoped credentials, payload hashes і source identity. Об’єднай local import/fetch concurrency під per-key lock. Incomplete/corrupt entries мають explicit recovery/quarantine, а не root.exists→permanent failure. Owned staging publish only after payload validation і receipt.
Для selected bounded layout отримай рівно потрібні TIFF/XML/metadata, без автоматичного full-scene fallback. Порахуй known/unknown bytes і conservative disk needs; actual transferred/cached/disk bytes окремо. Orphan partial cleanup тільки за ownership і documented recovery.
Складання через погоджений burst2safe/local2safe виконується в окремому environment, offline після acquisition; explicit argv/version, no shell. Використай supervisor з03, не власний неспостережуваний Popen.
Multi-burst success потребує semantic order/identity/layout checks, cross-burst metadata consistency, CRC/hash, primary annotation mapping і selected-sample equality. Тотожність samples не означає наукову точність або прийняте повне AOI.
Pair assembly може reuse epoch за exact identity, але не перезаписувати reference чи результат іншої задачі. При cache hit журнал показує відсутність нової мережі, а не вигадану економію за estimates.

## Обов’язкові негативні й регресійні перевірки

Invalid XML then valid retry; corrupt completed cache; no ETag/weak ETag; 200 vs206; content-range mismatch; full disk; interruption; two importers; wrong parent/epoch; assembly no outputs; file aliases; stale receipt.

## Реальний acceptance

Один дозволений реальний layout із мінімально потрібними adjacent bursts: fresh assemble, validate, compare bounded/all samples за заданим budget; повтор без мережі; контрольований обрив і resume. Не завантажувати весь стек автоматично.

## Definition of done

Acquisition/assembly repeatable, payloads real, saved artifacts verified, budgets measured, retry/reuse works. Непідтверджена native compatibility не позначається complete.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `06_CDSE_PROVIDER_UK.md`

# 06. Завершення CDSE як окремої optional capability

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02 і03; загальні schema/budget conventions з04/05. Не вмикати автоматичний fallback.

## Основні файли

providers/cdse.py; CLI CDSE commands; provider contract tests; provider-specific docs.

Пов’язані findings: D14, D15, D16. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Збережи документований CDSE endpoint contract; перед будь-якою зміною звірити актуальну первинну документацію та real response. Не переносити ASF fullBurstID/burstIndex semantics на CDSE UUID.
Strict metadata schema: integers без truncation/bool, bounds, timezone-aware acquisition times, start<end, required identity fields та explicit unknowns. Canonical mapping до загальної Scene без вигаданих полів.
Замість eager response.content обмежуй JSON/token bodies під час streaming. Один end-to-end deadline, actual request counter, total byte/disk budget включно з paired downloads/polling/auth там, де scope вимагає. Секрети й presigned redirects не зберігати.
No-clobber publication з ownership і lock; не unlink чужий .part. Не оголошувати Range/resume support без його provider-specific тесту. Якщо шлях не підтримує resume, явно повідомити й залишити bounded restart policy.
CDSE capability-disabled доки потрібні integration checks не пройшли. ASF-only profile працює без CDSE. Немає fallback, який мовчки змінює джерело/дані/вартість.

## Обов’язкові негативні й регресійні перевірки

Fractional/negative IDs, inverted/naive dates; huge chunked JSON; slow stream; redirect auth boundary; deadline; two outputs racing; foreign partial; cancellation; unavailable provider.

## Реальний acceptance

Окремий bounded metadata live case і за дозволом один real payload з exact identity/SAFE validation. Без credentials/live evidence статус не вище software verified.

## Definition of done

CDSE contract і budgets реально виконуються, namespace відмінності явні, data no-clobber; тільки тоді activation у capability registry.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `07_SAFE_SAMPLES_UK.md`

# 07. SAFE/annotation/raster/sample-preservation validation

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02,04,05; typed existing SAFE status не змінювати на беззмістовне SAFE_VALIDATED.

## Основні файли

safe_validation.py; safe_support.py; sample_equality.py; raster_support.py; raster_diagnostics.py; scripts/compare_parent_slc_bursts.py; related tests.

Пов’язані findings: D03, D06, D19, D21, D22. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Підтримуваний SAFE scope описати явно: single/multiburst, exact primary annotation association, accepted raster encodings. Вибирай primary XML через manifest/measurement/header binding, не перший glob чи noise/calibration XML.
Перевір complex I/Q SampleFormat, dimensions, endian/strips/block bounds, masks first/last valid samples, timing/burst order. Detected raster не приймається навіть коли два arrays рівні. Units/NoData/valid zero samples розділяй явно.
Порівняння parent/derived samples фіксує mapping/source identity і містить counts, mismatches, supported windows/full-scan scope. Exit/report decision однозначні. Блоковий read не втягує весь SLC в RAM; metadata/decompression budgets реальні.
Boundary deburst last-row case спочатку звір з actual processor domain. Structural support, exact sample equality, observed registration і deformation accuracy мають різні statuses.
Replace external-input assert checks явними exceptions. Keep corruption detection, CRC, safe paths, XML limits і science NOT_VALIDATED. Не знімати checks для одного легітимного provider variant: додати precise supported case і regression fixture.

## Обов’язкові негативні й регресійні перевірки

real float32 masquerades SLC; swapped IQ/conjugation; malformed XML/manifest links; repeated ./ path normalization; corrupt strips; wrong annotation; NoData zero; terminal rows/seams; normal vs-O; source/output alias.

## Реальний acceptance

Один retained real SAFE і parent comparison з bounded proof, окремий multiburst assembly preservation. Відсутність повного parent може обмежити proof scope; це не автоматично source equality PASS.

## Definition of done

Валідатор приймає задокументовані real formats і правильно відхиляє bad cases; reports неможливо сприйняти як загальну scientific certification.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `08_QUALITY_ADMISSION_UK.md`

# 08. Виконуваний quality protocol і admission evaluator

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02-04,03; можна реалізувати протокол до real SAR, science tests тоді BLOCKED, не фіктивний PASS.

## Основні файли

quality.py; execution.py; artifacts.py; pair_review.py; CLI/API readiness boundary; historical closeout ledger integration.

Пов’язані findings: D02,D03,D08,D24,D27; G02. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Реалізуй01_RUN_ADMISSION_RULES в існуючих boundaries. Typed validation protocol: observable/unit/sign/temporal-spatial contrast; target/reference support; input hashes; processor scope; estimation vs held-out validation roles; uncertainty model; predeclared acceptance rule/policy version.
Evidence evaluator повертає PASS, FAIL, INCONCLUSIVE, BLOCKED, NOT_APPLICABLE із метриками, reasons, dependencies. Unknown uncertainty не нуль; absence data неPASS; comparison processors неindependenttruth.
Історичний check_p11_closeout лишається ledger, але не authoritative gate. Новий evaluator читає actual bound artifacts, а не copied flags. Для quality metrics з branch-cut circular statistics використай corrected D18 semantics.
Separate software execution admission і scientific release. Pilot, який створює missing phase evidence, не повинен чекати самого цього evidence; але structural/resource/data contracts обов’язкові. Full ambiguous repeated run потребує явно іншого hypothesis experiment.
Test receipts і module readiness invalidation прив’язані до currentsource/config/input/engine. API/CLI/worker перевіряють однаковий evaluator, UI не може override. Не створюй --force-science-pass.

## Обов’язкові негативні й регресійні перевірки

Missing evidence; zero valid samples; insufficient covariance; ambiguous branches; invalid policy; stale source; wrong AOI/epoch; manually forged ready; required skipped tests; appropriate NOT_APPLICABLE; successful diagnostic with denied publication.

## Реальний acceptance

На одному real bounded artifact bundle отримай відтворюваний verdict і reason chain. Правильний FAIL/INCONCLUSIVE є проходженням software test evaluator, не science acceptance даних.

## Definition of done

Рішення обчислюється, explainable і repeatable; module readiness machine-enforced; historical/new proofs не змішані; branch-specific admission не вимагає optional forecasting.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `09_PREPROCESSING_UK.md`

# 09. Повне preprocessing: EOF, DEM, masks, master і engine inputs

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02-05, 07, 08 та execution supervisor. Existing prepare_inputs не вважати готовим до engine integration до цих перевірок.

## Основні файли

processing/preprocessing.py; raster_support.py; models.py; artifacts.py; preprocessing CLI/worker integration; tests.

Пов’язані findings: D05,D06,D20,D21,D24. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Прив’яжи preprocessing request до selected immutable plan і фактичних SAFE receipts. Повторно перевір direction, relative orbit, polarization, swath, layout і явну policy сумісності платформ. Правильний hash довільних bytes не замінює перевірку типу та вмісту asset.
Прочитай фактичні EOF metadata/state vectors: mission, UTC validity, монотонність часу, одиниці, часовий span та потрібний interpolation halo. Missing precise orbit не підміняй predicted orbit без явної policy.
Для DEM і masks прочитай фактичні CRS, affine, dimensions, NoData, spatial support, vertical units і datum. Якщо engine потребує ellipsoidal heights, реально виконай погоджене перетворення H + N з конкретною моделлю геоїда, її версією та невизначеністю. Запис поля expected_height_reference не є перетворенням даних. Не заповнюй NoData нулями.
Master selection має бути детермінованим за задокументованими measured criteria. Сформуй справжній native input manifest для ISCE2 із hashes, параметрами і lineage без секретів.
Підключи prepare_inputs до підтримуваного CLI/worker path. INPUTS_VERIFIED означає проходження чітко визначених input checks, а не завершену наукову валідацію.

## Обов’язкові негативні й регресійні перевірки

Змішані stacks; відсутні annotations; EOF не покриває час; naive або немонотонний час; fake CRS; singular affine; grid у JSON не збігається з raster header; немає геоїда; m/cm; неузгоджені masks; NoData; stale plan; source changed.

## Реальний acceptance

Одна реальна pair/layout із перевіреними EOF, DEM та masks. Перевір координати/висоти на кількох названих контрольних точках і native input-reader smoke без повного стека.

## Definition of done

Працюють content checks, CLI/worker integration і фактичне читання inputs рушієм. Відсутній height conversion або support дає BLOCKED. Однієї Pydantic JSON validation недостатньо.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `10_ISCE2_COREG_ESD_UK.md`

# 10. ISCE2 common frontend і незалежна перевірка coregistration/ESD

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02-05, 07-09; явний bounded real-pair plan та engine environment.

## Основні файли

processing/isce2.py; workers/sar.py; phase_diagnostics.py; esd_block_diagnostics.py; deburst_diagnostics.py; snap_diagnostics.py як diagnostics, не заміна engine.

Пов’язані findings: D02,D11,D12,D18,D19,D20,D25; G03. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Заверши реальний ISCE2 topsStack adapter. Команди і параметри перевіряй за встановленою версією, її help і первинною документацією; не вигадуй CLI flags. Збережи окреме processor environment і explicit container/WSL paths. Heavy SAR не виконується в HTTP handler.
Пілот використовує перевірену multi-burst pair та потрібні overlaps. Зберігай full-resolution coregistered complex SLC для PS, geometry, valid support і QA. TOPS deramp/resample/reramp виконує SAR engine, не звичайний image resize.
До оцінювання корекції визнач estimation windows і окремі held-out validation windows. Оцінити shift, зафіксувати його, застосувати один раз і виміряти post-correction residual на відкладеній підтримці. Block spread або deletion sensitivity не називати confidence interval. Урахувати залежність блоків і обґрунтувати перенесення overlap shift на target AOI.
Pair order, signs, units, pixel-center convention і burst time domain мають бути явними. Узгодженість процесорів є додатковою software-перевіркою, не ground truth. Непридатний overlap дає BLOCKED/INCONCLUSIVE, а не shift=0 із success.
Підготуй checkpoints для inputs/coregistration/geometry. Повторний запит з незмінними inputs не перераховує ці stages. Повний PS/SBAS на цьому етапі не запускати.

## Обов’язкові негативні й регресійні перевірки

Missing overlap; відсутні valid samples; NaN/zero weights; stale shifts; swapped reference/secondary; ±π statistics; exit0 без outputs; wrong native bands; cancellation; перевищений work budget; stale checkpoint.

## Реальний acceptance

Одна реальна pair з обмеженим AOI та overlap. Перевір читання artifacts, збереження reference samples, held-out residuals і uncertainty budget. Не підганяй пороги під GNSS.

## Definition of done

Coregistration adapter реально працює в задекларованому scope. Scientific registration/ESD verdict окремий. Неоднозначний verdict не дозволяє автоматичний повний run.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `11_IFG_UNWRAP_UK.md`

# 11. IFG, мережа, unwrapping і ідентифікованість циклів

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

10 common frontend; 08 quality; геометрія та support прийняті в потрібному scope.

## Основні файли

processing/isce2.py; processing/sbas.py boundaries; network.py; phase_diagnostics.py; pair_review.py; quality.py.

Пов’язані findings: D18,D21,D24; G02,G03. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Заверши native IFG, filtering, coherence, masks і unwrapping на справжніх coregistered inputs. Baselines обчислюються з actual geometry, не нульових defaults. Temporal network має потрібну redundancy; після masks перевір connectivity на pixel/component level.
Збережи wrapped/unwrapped phases, connected components, valid support, looks/filter resolution, pair order і model corrections. Ізольовані components не з’єднуються довільними offsets; missing values не стають нулями.
Для цілих циклів зафіксуй SAR-only inference, припущення і candidate branches. Temporal closure сама не розрізняє y та y + 2πBk. Назви додаткову незалежну просторову або часову SAR-інформацію, яка справді відрізняє кандидати. Без неї результат AMBIGUOUS/INCONCLUSIVE. GNSS displacement не є входом branch selector.
Зберігай відхилені/неоднозначні branches та причини, а не тільки переможця. Score не називай probability без калібрування. Held-out checks визначити до tuning.
Поверни actual verified IFG stack для MintPy та phase-quality artifacts. Кожен stage працює через execution supervisor.

## Обов’язкові негативні й регресійні перевірки

Disconnected network; bridge-only зв’язок; ізольовані pixel components; ±1 cycle; node-wise gauge ambiguity; degrees/radians; conjugation/pair-order error; missing wavelength; NaN→0; GNSS-selected candidate.

## Реальний acceptance

Обмежена реальна мережа з достатньою кількістю epochs для заявленого тесту. Зберегти wrapped/unwrapped/components, closures та незалежні SAR constraints. Не заявляти унікальність, якої ці спостереження не визначають.

## Definition of done

IFG products фактично придатні до інверсії. Ambiguity зберігається явно; unit closure test не замінює доказ правильної гілки на даних.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `12_SBAS_MINTPY_UK.md`

# 12. Завершена SBAS гілка через MintPy

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

10, 11, 08 та підтримуване MintPy environment. PS/StaMPS не є передумовою.

## Основні файли

processing/mintpy.py; processing/sbas.py; workers/sar.py; artifacts.py; network.py; quality.py.

Пов’язані findings: G01,G02,G03. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Підключи реальний MintPy adapter для підготовлених unwrapped IFGs, coherence і geometry. Він не приймає raw SLC замість цього набору. Перевір native formats/versions/commands і відхиляй mixed grids, units та epochs до запуску.
Виконай справжню inversion, quality metrics, masks і погоджені corrections. Reference усередині engine є computational datum, не незалежною фізичною опорою. Зберігай native outputs і окремі derived versions.
LOS arrays мають actual UTC dates, units/sign, reference epoch/area, valid masks/components, velocity time basis та uncertainty scope. Розділяй zero, NaN і NoData. Output grid не створює незалежної роздільності, вищої за effective looks/filter support.
APS/DEM/ramp corrections мають окремі inputs, versions, pre/post products та QA. Не прибирай регіональний сигнал заради пласкої карти. Recompute лише залежні stages.
Підключи bounded CLI/worker і FULL_LOS_SBAS_DIAGNOSTIC profile. Жодних random LOS, fixture fallback або порожньої успішної HDF5.

## Обов’язкові негативні й регресійні перевірки

Wrong/missing epochs, units чи geometry; isolated components; low coherence; exit0 із порожньою HDF5; відсутня reference epoch; corruption; зміна checkpoint inputs; неготовий PS не блокує SBAS.

## Реальний acceptance

Невеликий реальний IFG stack дає читабельні LOS time series і QA. Порівняй adapter із прямою native command для software parity. Це не заміна незалежної physical validation.

## Definition of done

Програмний SBAS path від перевірених IFGs до LOS працює. Scientific acceptance окремо залежить від reference і незалежної QA.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `13_PS_STAMPS_UK.md`

# 13. Завершена classic PS гілка через StaMPS

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

10 common frontend, 08 і релевантні phase contracts з 11; доступний StaMPS/MATLAB/compiled toolchain. SBAS не обов’язковий.

## Основні файли

processing/stamps.py; processing/ps.py; workers/sar.py; quality.py; native conversion helper packaging.

Пов’язані findings: G03. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Реалізуй погоджений merged full-resolution coregistered SLC → StaMPS input → classic PS workflow. Не передавай raw bursts до незавершеної slc_stack_burst гілки. Перевір supported slc_stack bridge разом із geometry, baseline grids і sidecars.
Зафіксуй StaMPS, MATLAB, compiled dependencies та умови ліцензійного розгортання. Відсутній toolchain дає BLOCKED, не імітацію і не автоматичну заміну Dolphin/MintPy.
Справжні amplitude-dispersion candidates, phase stability, selection/weeding, corrections, unwrapping та time series виконує engine. Кандидат не обов’язково стає PS; стабільна фаза не доводить нерухомість ґрунту.
Зберігай ordered steps/config, masks, discarded reasons, native outputs, LOS conventions, actual dates, spatial support і uncertainty. PS density не є суцільним area coverage. За відсутності придатних PS не генеруй points.
Checkpoint/resume прив’язаний до engine/input identity. Bridge має довести коректність actual consumed bytes і metadata. Підключи FULL_LOS_PS_DIAGNOSTIC без залежності від MintPy.

## Обов’язкові негативні й регресійні перевірки

Bridge missing fields; wrong raw-burst mode; invalid geometry/baseline; відсутній MATLAB; no PS selected; disconnected components; stale output; candidate vs accepted PS; changed engine version.

## Реальний acceptance

Обмежений реальний case з actual coregistered SLC проходить bridge і StaMPS steps. Runtime/license constraints записані. Без незалежної фізичної QA science залишається NOT_VALIDATED.

## Definition of done

Реальний PS workflow, не TODO-wrapper; читабельні LOS artifacts, перевірений bridge/toolchain, чесний count та scientific scope.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `14_REFERENCE_DATUM_UK.md`

# 14. Reference network, datum і propagation uncertainty

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

08; реальні LOS з 12 або 13 для integration. Existing reference.py/geometry.py не переписувати без відтвореної помилки.

## Основні файли

reference.py; geodesy/reference_validation.py; geodesy/datum.py; workers/geodesy.py; quality.py; artifacts.py.

Пов’язані findings: G04. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Заверши reference workflow на actual LOS. Internal consensus не доводить фізичної нерухомості; статуси INTERNAL_CONSENSUS_ONLY, EXTERNALLY_TIED та UNRESOLVED мають залишатися явними.
Policy визначає candidate areas, exclusions, support/coverage, phase quality і temporal completeness. Membership та weights фіксуються на версію; missing epoch не спричиняє прихованої зміни reference. Не підбирай reference за validation GNSS.
Виконай temporal/spatial hold-out, leave-cluster-out і comparison альтернативних областей до їх окремого обнулення. Спільний рух мережі не видимий у внутрішніх різницях. Нуль після re-reference не є доказом стабільності.
Covariance d-R містить reference variance, cross-covariance і спільні atmospheric/time errors. Розкид PS не дорівнює повній похибці. Unknown terms не нулі. Новий reference створює derived version, а не змінює raw LOS.
External datum estimation та independent validation використовують розділені controls. Master image і geodetic reference є різними сутностями.

## Обов’язкові негативні й регресійні перевірки

Спільний drift; anomalous dominant PS; cluster dependence; membership change; missing epochs; alternative area offset; double-count reference uncertainty; signed uplift; held-out leakage.

## Реальний acceptance

Невелика real LOS area із незалежною reference evidence або чесним internal-relative результатом. Аналітичні covariance tests доповнюють, а не замінюють physical evidence.

## Definition of done

Reference repeatable/versioned, datum і uncertainty явні. Фізична стабільність не приписується без належного незалежного доказу.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `15_GNSS_CONTROLS_UK.md`

# 15. GNSS/нівелювання, колокація і незалежна валідація

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

08, 14, frozen SAR candidate з 12/13 та actual control metadata для real acceptance.

## Основні файли

controls.py; geodesy/collocation.py; geodesy/datum.py; geodesy/reference_validation.py; quality.py; storage models.

Пов’язані findings: D20,D21; G04. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Імпорт controls містить dates/timescale/frame/coordinates/units/covariance/quality/physical identity, не просто три стовпці CSV. Origin і processing version зберігаються. UTC/GPS/TAI conversions явні.
Association ARP/monument/apex/radar target потребує ties, спільної кінематики та uncertainty. Найближчий pixel не автоматично відповідає GNSS. Постійний offset не автоматично є displacement error, але його вплив на geometry та relative motion має бути оцінений. Unknown tie залишається unresolved.
Заморозь SAR branch, masks, reference і policy до GNSS validation. Controls для datum fitting не можна видати за незалежні validation observations. GNSS displacement не використовувати для вибору циклів.
Порівнюй same observable: LOS projection з actual geometry, common reference epoch, узгоджені dates/intervals і target-minus-reference contrast, де він є в SAR. Interpolation має uncertainty; daily GNSS не є точним SAR instant без моделі.
У residual covariance включи GNSS, SAR, reference, ties, interpolation та відомі кореляції. Unknown term не прирівнюй до нуля. Не збільшуй sigma до досягнення PASS.

## Обов’язкові негативні й регресійні перевірки

Wrong station/frame/sign/units; time offset; missing ties; correlated epochs; validation leakage; GNSS-selected cycle; missing reference contrast; insufficient DOF; indefinite covariance; unmatched dates.

## Реальний acceptance

Один фізично обґрунтований real SAR↔GNSS case із held-out controls. Якщо потрібних ties/covariance немає, BLOCKED/INCONCLUSIVE та точний список відсутніх даних.

## Definition of done

Import, association, contrasts і metrics працюють; independent claim можливий тільки за фактичної незалежності та обґрунтованої колокації.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `16_ASC_DESC_EU_UK.md`

# 16. ASC/DESC → East/Up на спільній підтримці

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

12 або 13 для обох треків; 14/15 для datum і physical support; 08 quality.

## Основні файли

geometry.py; geodesy/collocation.py; geodesy/datum.py; workers/geodesy.py; products/publicationcontracts.

Пов’язані findings: G04. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Збережи перевірений SVD/covariance primitive geometry.py. Заверши binding actual A/D LOS до сумісного physical support, per-pixel geometry і спільного datum.
Спочатку реалізуй E/U velocity за спільний interval і trend model. Displacement time series потребують явної temporal model за фактичними A/D timestamps. Не роби прихований nearest-date matching або gap filling; model-evaluated dates маркуй.
ENU, LOS sign, flight heading vs look azimuth, incidence та vertical definition явні і перевіряються adapter tests. Один LOS не стає vertical без припущення про горизонтальний рух. North model і її uncertainty/sensitivity обов’язкові; unknown N не є доведеним нулем.
Контролюй rank/conditioning та covariance, включно з A/D correlations, reference/datum і common-support error. Нульовий residual системи 2×2 не є доказом точності.
Два різні targets можуть представляти один рух лише з обґрунтованою кінематичною моделлю. Близькість координат не доводить цього.

## Обов’язкові негативні й регресійні перевірки

Parallel LOS; heading/azimuth swap; polarity flip; E-only/U-only/N sensitivity; unmatched targets; gaps; correlated A/D; incompatible references; singular geometry.

## Реальний acceptance

Real A/D LOS case із підтвердженим common support/datum. Окремо зберегти LOS, East і Up з lineage. Необґрунтована фізична відповідність блокує combined claim.

## Definition of done

Combined product формують тільки compatible inputs; raw LOS незмінні; model assumptions, dates і uncertainty повністю видимі.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `17_STORAGE_PUBLICATION_APP_UK.md`

# 17. Persistence, jobs, API/UI і immutable publication

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02,03,08 і actual LOS/EU output contract. Diagnostic branch допустима, але її статуси мають бути точними.

## Основні файли

storage/postgres.py; storage/object_store.py; storage/timeseries.py; projects.py; artifacts.py; publication.py; workers/scheduler.py; api.py; existingweb; frontend/ у межах окремого frontend increment.

Пов’язані findings: D01,D09,D26,D28; G01,G05. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Реалізуй погоджені PostgreSQL/PostGIS, S3-compatible artifacts і Celery/RabbitMQ. Не підмінюй їх SQLite/Redis чи новим framework. Спочатку schema/migrations/integration fixtures, потім workflow. OLTP база зберігає metadata/status/index, а не обов’язково всі point×epoch arrays.
Native arrays і artifacts immutable, lineage/versioned hashes. Time-series storage має explicit format version. Diagnostic products відділені від accepted publication; новий reference не перезаписує старий LOS.
Jobs/redelivery/leases/restart використовують execution contract03. Heavy work запускається після admission у workers. API відхиляє forged ready flags.
Виправ stale-response race у чинному UI через request/discovery identity. Повноцінний React/Next.js map frontend роби окремим обмеженим інкрементом, без random PS. Кожний layer має units, sign, reference, time-axis kind, masks і uncertainty; NoData не stable zero.
Exports успадковують quality scope і provenance. Access control, retention та secret handling потрібні перед public deploy; localhost UI не означає production security.

## Обов’язкові негативні й регресійні перевірки

DB rollback; broker redelivery; worker restart; object без receipt; stale artifact; concurrent writer; reference version; NoData/zero; stale UI response; authorization; export without quality; path alias.

## Реальний acceptance

Інтеграція зі справжніми ephemeral PostGIS, broker і object store: API→job→worker→artifact→UI на bounded case. Synthetic fixtures тільки в tests, не runtime fallback.

## Definition of done

FULL_APPLICATION перевірений у вибраній гілці з restart/publication controls. CLI pilot не чекає frontend, production delivery не оголошується без infra/security checks.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `18_AUTO_OPTIONAL_UK.md`

# 18. AUTO selection за реальним обмеженим pilot

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

08,10; реально реалізовані й оголошені candidate adapters. Для порівняння PS і SBAS обидва мають працювати.

## Основні файли

processing/auto.py; quality.py; execution.py; UI/API choice report.

Пов’язані findings: G06. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

AUTO спочатку оцінює metadata/resource feasibility, далі виконує дозволений bounded real pilot. Metrics: amplitude dispersion, фактично виміряна PS density, coherence, valid unwrapped area, temporal redundancy, target/reference coverage та resource cost.
Decision використовує predeclared versioned policy, порівнювані spatial supports/resolutions і пояснення. Land cover або кількість дат не є єдиним критерієм.
Непридатні дані дають NO_SUITABLE_METHOD/BLOCKED/INCONCLUSIVE. Невпроваджений adapter не імітується. UI показує, чи оцінено один або два методи.
Pilot artifacts reusable тільки за exact keys. AUTO не перебирає thresholds до green result. Рекомендація не запускає додатковий download або full run автоматично.

## Обов’язкові негативні й регресійні перевірки

Один adapter available; обидва unsuitable; different resolution; policy tuning leakage; insufficient reference; budget exceeded; pilot failure; missing real density.

## Реальний acceptance

Один real case із actual candidate pilot metrics та відтворюваним рішенням. Resource estimate відділити від вимірювань.

## Definition of done

AUTO є real selection module. Explicit PS/SBAS run не потребує готового AUTO.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `19_FINAL_PILOT_FULL_RUN_UK.md`

# 19. Фінальна інтеграція і допуск повного прогону

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

Усі модулі, потрібні обраному профілю за01 і MODULE_COMPLETION_MATRIX.md; необрані branches не блокують.

## Основні файли

execution.py; quality.py; acceptance tests; actual run config/manifests; documentation безпереписуванняісторії.

Пов’язані findings: Усі актуальні D IDs для цього execution path; G01-G05 за scope. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Не перепроектовуй систему. Збери evidence matrix: module/source/engine/input/scope, actual tests, integration/live/physical proof, failures і skips. Findings не позначати fixed без regression proof або обґрунтованого NOT_APPLICABLE.
Виконай один дозволений bounded real E2E pilot: request→selected plan→SAFE→preprocessing→coregistration→IFG→chosen PS/SBAS→reference→quality→artifact/export. Для E/U потрібна друга геометрія і common datum/support. Прийнятність одного AOI не переноситься автоматично на інші.
Виміряй stage wall time, peak RSS, scratch/retained bytes, actual network attempts/bytes. Перевір cancel/restart/cache: зміна report не перераховує IFG; зміна orbit інвалідовує потрібні geometry stages.
Підготуй machine-readable full-run admission report: chosen profile, frozen plan, scope, evidence, unresolved gates, resource estimate з pilot, checkpoint map і abort criteria. Human approval не робить failed science успішною.
Execution та scientific decisions окремі. За невизначених cycles, ESD або ties вкажи, які нові observations/constraints можуть змінити висновок. Не обирай branch за мінімальним GNSS RMS.
Не запускай дорогий full run автоматично. Віддай готові command/config лише після позитивного admission; actual запуск потребує окремої команди користувача.

## Обов’язкові негативні й регресійні перевірки

Missing module; required skip; stale provenance; wrong profile; absent outputs; unresolved science; restart; completed but unvalidated product; forged UI ready.

## Реальний acceptance

Actual bounded E2E, не standalone MintPy. FULL_APP вимагає справжніх jobs/storage. Physical validation не замінюється fixture.

## Definition of done

Є frozen full-run plan і докази передумов. Пілот коректно завершується або чесно блокується. Scientific release неможливий без потрібного independent proof.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

---

Файл: `20_FORECASTING_DEFERRED_UK.md`

# 20. Окреме завершення forecasting після прийнятого InSAR продукту

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

Окремий дозвіл користувача; достатні actual time series та їхня якість. Не передумова жодного InSAR gate.

## Основні файли

forecasting/models.py; forecasting/evaluation.py; workers/forecast.py; immutable forecast artifacts; publicationstatus.

Пов’язані findings: G06. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Не починай forecasting паралельно з виправленням InSAR science gates. Після окремого дозволу реалізуй спочатку persistence/linear trend/Kalman baselines. Інші вже погоджені ARIMA, SVR, Random Forest, XGBoost, LSTM, GRU, TCN і Transformer додавай з реальним data/evaluation обґрунтуванням, не списком порожніх classes.
Inputs versioned: accepted або явно conditional deformation series. Reference changes, actual dates і masks не приховуй інтерполяцією. Forecast не переписує measurements.
Rolling-origin/blocked temporal validation має контролювати leakage. Ретроспективна InSAR reprocessing може використати майбутні SAR epochs; backtest повинен відповідати information available at forecast time.
Horizon, training window, uncertainty/calibration, source version і comparison with baseline явні. Insufficient data дає INCONCLUSIVE/NOT_SUPPORTED, не випадковий прогноз. Forecast не виправляє погану SAR reference або phase branch.

## Обов’язкові негативні й регресійні перевірки

Future leakage; reference version change; missing epochs; unsuitable horizon; no hold-out; model worse than baseline; mutation of measurements; uncalibrated uncertainty.

## Реальний acceptance

Реальні time series з кількома rolling-origin folds і фактичним порівнянням baseline/model. Не збільшувати production dataset синтетичними observations для прихованого acceptance.

## Definition of done

Окремий реальний forecast module із чесним scope. Його неготовність не блокує InSAR science pipeline.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

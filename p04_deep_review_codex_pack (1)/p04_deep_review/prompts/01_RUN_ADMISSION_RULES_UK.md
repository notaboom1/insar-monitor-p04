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

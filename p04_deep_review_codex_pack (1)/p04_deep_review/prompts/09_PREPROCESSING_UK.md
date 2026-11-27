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

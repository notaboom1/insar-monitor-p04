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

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

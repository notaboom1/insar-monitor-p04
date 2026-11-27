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

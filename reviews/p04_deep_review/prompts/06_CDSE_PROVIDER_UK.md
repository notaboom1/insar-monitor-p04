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

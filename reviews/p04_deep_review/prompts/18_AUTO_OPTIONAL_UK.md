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

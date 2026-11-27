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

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

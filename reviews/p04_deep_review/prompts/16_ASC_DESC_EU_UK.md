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

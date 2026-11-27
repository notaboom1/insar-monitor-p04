# 15. GNSS/нівелювання, колокація і незалежна валідація

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

08, 14, frozen SAR candidate з 12/13 та actual control metadata для real acceptance.

## Основні файли

controls.py; geodesy/collocation.py; geodesy/datum.py; geodesy/reference_validation.py; quality.py; storage models.

Пов’язані findings: D20,D21; G04. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Імпорт controls містить dates/timescale/frame/coordinates/units/covariance/quality/physical identity, не просто три стовпці CSV. Origin і processing version зберігаються. UTC/GPS/TAI conversions явні.
Association ARP/monument/apex/radar target потребує ties, спільної кінематики та uncertainty. Найближчий pixel не автоматично відповідає GNSS. Постійний offset не автоматично є displacement error, але його вплив на geometry та relative motion має бути оцінений. Unknown tie залишається unresolved.
Заморозь SAR branch, masks, reference і policy до GNSS validation. Controls для datum fitting не можна видати за незалежні validation observations. GNSS displacement не використовувати для вибору циклів.
Порівнюй same observable: LOS projection з actual geometry, common reference epoch, узгоджені dates/intervals і target-minus-reference contrast, де він є в SAR. Interpolation має uncertainty; daily GNSS не є точним SAR instant без моделі.
У residual covariance включи GNSS, SAR, reference, ties, interpolation та відомі кореляції. Unknown term не прирівнюй до нуля. Не збільшуй sigma до досягнення PASS.

## Обов’язкові негативні й регресійні перевірки

Wrong station/frame/sign/units; time offset; missing ties; correlated epochs; validation leakage; GNSS-selected cycle; missing reference contrast; insufficient DOF; indefinite covariance; unmatched dates.

## Реальний acceptance

Один фізично обґрунтований real SAR↔GNSS case із held-out controls. Якщо потрібних ties/covariance немає, BLOCKED/INCONCLUSIVE та точний список відсутніх даних.

## Definition of done

Import, association, contrasts і metrics працюють; independent claim можливий тільки за фактичної незалежності та обґрунтованої колокації.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

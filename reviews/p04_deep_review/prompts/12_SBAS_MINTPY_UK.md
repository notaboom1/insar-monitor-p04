# 12. Завершена SBAS гілка через MintPy

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

10, 11, 08 та підтримуване MintPy environment. PS/StaMPS не є передумовою.

## Основні файли

processing/mintpy.py; processing/sbas.py; workers/sar.py; artifacts.py; network.py; quality.py.

Пов’язані findings: G01,G02,G03. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Підключи реальний MintPy adapter для підготовлених unwrapped IFGs, coherence і geometry. Він не приймає raw SLC замість цього набору. Перевір native formats/versions/commands і відхиляй mixed grids, units та epochs до запуску.
Виконай справжню inversion, quality metrics, masks і погоджені corrections. Reference усередині engine є computational datum, не незалежною фізичною опорою. Зберігай native outputs і окремі derived versions.
LOS arrays мають actual UTC dates, units/sign, reference epoch/area, valid masks/components, velocity time basis та uncertainty scope. Розділяй zero, NaN і NoData. Output grid не створює незалежної роздільності, вищої за effective looks/filter support.
APS/DEM/ramp corrections мають окремі inputs, versions, pre/post products та QA. Не прибирай регіональний сигнал заради пласкої карти. Recompute лише залежні stages.
Підключи bounded CLI/worker і FULL_LOS_SBAS_DIAGNOSTIC profile. Жодних random LOS, fixture fallback або порожньої успішної HDF5.

## Обов’язкові негативні й регресійні перевірки

Wrong/missing epochs, units чи geometry; isolated components; low coherence; exit0 із порожньою HDF5; відсутня reference epoch; corruption; зміна checkpoint inputs; неготовий PS не блокує SBAS.

## Реальний acceptance

Невеликий реальний IFG stack дає читабельні LOS time series і QA. Порівняй adapter із прямою native command для software parity. Це не заміна незалежної physical validation.

## Definition of done

Програмний SBAS path від перевірених IFGs до LOS працює. Scientific acceptance окремо залежить від reference і незалежної QA.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

# 13. Завершена classic PS гілка через StaMPS

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

10 common frontend, 08 і релевантні phase contracts з 11; доступний StaMPS/MATLAB/compiled toolchain. SBAS не обов’язковий.

## Основні файли

processing/stamps.py; processing/ps.py; workers/sar.py; quality.py; native conversion helper packaging.

Пов’язані findings: G03. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Реалізуй погоджений merged full-resolution coregistered SLC → StaMPS input → classic PS workflow. Не передавай raw bursts до незавершеної slc_stack_burst гілки. Перевір supported slc_stack bridge разом із geometry, baseline grids і sidecars.
Зафіксуй StaMPS, MATLAB, compiled dependencies та умови ліцензійного розгортання. Відсутній toolchain дає BLOCKED, не імітацію і не автоматичну заміну Dolphin/MintPy.
Справжні amplitude-dispersion candidates, phase stability, selection/weeding, corrections, unwrapping та time series виконує engine. Кандидат не обов’язково стає PS; стабільна фаза не доводить нерухомість ґрунту.
Зберігай ordered steps/config, masks, discarded reasons, native outputs, LOS conventions, actual dates, spatial support і uncertainty. PS density не є суцільним area coverage. За відсутності придатних PS не генеруй points.
Checkpoint/resume прив’язаний до engine/input identity. Bridge має довести коректність actual consumed bytes і metadata. Підключи FULL_LOS_PS_DIAGNOSTIC без залежності від MintPy.

## Обов’язкові негативні й регресійні перевірки

Bridge missing fields; wrong raw-burst mode; invalid geometry/baseline; відсутній MATLAB; no PS selected; disconnected components; stale output; candidate vs accepted PS; changed engine version.

## Реальний acceptance

Обмежений реальний case з actual coregistered SLC проходить bridge і StaMPS steps. Runtime/license constraints записані. Без незалежної фізичної QA science залишається NOT_VALIDATED.

## Definition of done

Реальний PS workflow, не TODO-wrapper; читабельні LOS artifacts, перевірений bridge/toolchain, чесний count та scientific scope.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

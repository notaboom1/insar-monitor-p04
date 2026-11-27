# 10. ISCE2 common frontend і незалежна перевірка coregistration/ESD

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02-05, 07-09; явний bounded real-pair plan та engine environment.

## Основні файли

processing/isce2.py; workers/sar.py; phase_diagnostics.py; esd_block_diagnostics.py; deburst_diagnostics.py; snap_diagnostics.py як diagnostics, не заміна engine.

Пов’язані findings: D02,D11,D12,D18,D19,D20,D25; G03. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Заверши реальний ISCE2 topsStack adapter. Команди і параметри перевіряй за встановленою версією, її help і первинною документацією; не вигадуй CLI flags. Збережи окреме processor environment і explicit container/WSL paths. Heavy SAR не виконується в HTTP handler.
Пілот використовує перевірену multi-burst pair та потрібні overlaps. Зберігай full-resolution coregistered complex SLC для PS, geometry, valid support і QA. TOPS deramp/resample/reramp виконує SAR engine, не звичайний image resize.
До оцінювання корекції визнач estimation windows і окремі held-out validation windows. Оцінити shift, зафіксувати його, застосувати один раз і виміряти post-correction residual на відкладеній підтримці. Block spread або deletion sensitivity не називати confidence interval. Урахувати залежність блоків і обґрунтувати перенесення overlap shift на target AOI.
Pair order, signs, units, pixel-center convention і burst time domain мають бути явними. Узгодженість процесорів є додатковою software-перевіркою, не ground truth. Непридатний overlap дає BLOCKED/INCONCLUSIVE, а не shift=0 із success.
Підготуй checkpoints для inputs/coregistration/geometry. Повторний запит з незмінними inputs не перераховує ці stages. Повний PS/SBAS на цьому етапі не запускати.

## Обов’язкові негативні й регресійні перевірки

Missing overlap; відсутні valid samples; NaN/zero weights; stale shifts; swapped reference/secondary; ±π statistics; exit0 без outputs; wrong native bands; cancellation; перевищений work budget; stale checkpoint.

## Реальний acceptance

Одна реальна pair з обмеженим AOI та overlap. Перевір читання artifacts, збереження reference samples, held-out residuals і uncertainty budget. Не підганяй пороги під GNSS.

## Definition of done

Coregistration adapter реально працює в задекларованому scope. Scientific registration/ESD verdict окремий. Неоднозначний verdict не дозволяє автоматичний повний run.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

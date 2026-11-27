# 11. IFG, мережа, unwrapping і ідентифікованість циклів

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

10 common frontend; 08 quality; геометрія та support прийняті в потрібному scope.

## Основні файли

processing/isce2.py; processing/sbas.py boundaries; network.py; phase_diagnostics.py; pair_review.py; quality.py.

Пов’язані findings: D18,D21,D24; G02,G03. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Заверши native IFG, filtering, coherence, masks і unwrapping на справжніх coregistered inputs. Baselines обчислюються з actual geometry, не нульових defaults. Temporal network має потрібну redundancy; після masks перевір connectivity на pixel/component level.
Збережи wrapped/unwrapped phases, connected components, valid support, looks/filter resolution, pair order і model corrections. Ізольовані components не з’єднуються довільними offsets; missing values не стають нулями.
Для цілих циклів зафіксуй SAR-only inference, припущення і candidate branches. Temporal closure сама не розрізняє y та y + 2πBk. Назви додаткову незалежну просторову або часову SAR-інформацію, яка справді відрізняє кандидати. Без неї результат AMBIGUOUS/INCONCLUSIVE. GNSS displacement не є входом branch selector.
Зберігай відхилені/неоднозначні branches та причини, а не тільки переможця. Score не називай probability без калібрування. Held-out checks визначити до tuning.
Поверни actual verified IFG stack для MintPy та phase-quality artifacts. Кожен stage працює через execution supervisor.

## Обов’язкові негативні й регресійні перевірки

Disconnected network; bridge-only зв’язок; ізольовані pixel components; ±1 cycle; node-wise gauge ambiguity; degrees/radians; conjugation/pair-order error; missing wavelength; NaN→0; GNSS-selected candidate.

## Реальний acceptance

Обмежена реальна мережа з достатньою кількістю epochs для заявленого тесту. Зберегти wrapped/unwrapped/components, closures та незалежні SAR constraints. Не заявляти унікальність, якої ці спостереження не визначають.

## Definition of done

IFG products фактично придатні до інверсії. Ambiguity зберігається явно; unit closure test не замінює доказ правильної гілки на даних.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

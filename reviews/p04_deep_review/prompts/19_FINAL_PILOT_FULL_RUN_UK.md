# 19. Фінальна інтеграція і допуск повного прогону

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

Усі модулі, потрібні обраному профілю за01 і MODULE_COMPLETION_MATRIX.md; необрані branches не блокують.

## Основні файли

execution.py; quality.py; acceptance tests; actual run config/manifests; documentation безпереписуванняісторії.

Пов’язані findings: Усі актуальні D IDs для цього execution path; G01-G05 за scope. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Не перепроектовуй систему. Збери evidence matrix: module/source/engine/input/scope, actual tests, integration/live/physical proof, failures і skips. Findings не позначати fixed без regression proof або обґрунтованого NOT_APPLICABLE.
Виконай один дозволений bounded real E2E pilot: request→selected plan→SAFE→preprocessing→coregistration→IFG→chosen PS/SBAS→reference→quality→artifact/export. Для E/U потрібна друга геометрія і common datum/support. Прийнятність одного AOI не переноситься автоматично на інші.
Виміряй stage wall time, peak RSS, scratch/retained bytes, actual network attempts/bytes. Перевір cancel/restart/cache: зміна report не перераховує IFG; зміна orbit інвалідовує потрібні geometry stages.
Підготуй machine-readable full-run admission report: chosen profile, frozen plan, scope, evidence, unresolved gates, resource estimate з pilot, checkpoint map і abort criteria. Human approval не робить failed science успішною.
Execution та scientific decisions окремі. За невизначених cycles, ESD або ties вкажи, які нові observations/constraints можуть змінити висновок. Не обирай branch за мінімальним GNSS RMS.
Не запускай дорогий full run автоматично. Віддай готові command/config лише після позитивного admission; actual запуск потребує окремої команди користувача.

## Обов’язкові негативні й регресійні перевірки

Missing module; required skip; stale provenance; wrong profile; absent outputs; unresolved science; restart; completed but unvalidated product; forged UI ready.

## Реальний acceptance

Actual bounded E2E, не standalone MintPy. FULL_APP вимагає справжніх jobs/storage. Physical validation не замінюється fixture.

## Definition of done

Є frozen full-run plan і докази передумов. Пілот коректно завершується або чесно блокується. Scientific release неможливий без потрібного independent proof.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

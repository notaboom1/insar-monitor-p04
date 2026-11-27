# 02. Канонічне середовище, dependencies, helpers і provenance

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

Немає попередньої code prerequisite; це перший окремий модуль після початкового safety fix.

## Основні файли

pyproject.toml; requirements-*.lock; scripts/check_project.py; provenance.py; installable helper boundaries; CI і відповідні tests.

Пов’язані findings: D08, D09, D10, D23, D24, D27. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Встанови canonical checkout, exact source snapshot і supported environment profiles: API/test та окремі SAR tools. Перевір оголошені requests/asf_search/remotezip та фактичні imports, додай лише потрібні extras. Не встановлюй ISCE2/MATLAB/GDAL в FastAPI environment без підстав.
Замінити top-level-only code_hash на детерміновану версійну identity з relative paths, nested package/scripts/resources, commit+dirty diff. Відокреми runtime source hash від generated reports і великих даних. Не хешуй secrets.
Перенеси наявний helper executable code з work/ у tracked installable modules; source, якого немає, лишити explicit BLOCKED, не синтезувати алгоритм. Main guards, жодних data writes/network на import. Package helpers не залежать від Path(__file__).parents до checkout.
Збудуй новий однозначний wheel, прибери active ambiguity старого 0.3.0. Історичні build/report files познач як historical, не переписуй їх. Smoke поза checkout без PYTHONPATH. Runtime report містить module.__file__, source/build/engine identity.
CI виконує supported test extras і записує JUnit/test IDs, skip reasons, environment і source hash. Нові чисельники беруться лише зі свіжого run. Окремо inventory supported diagnostic scripts і їх side effects.

## Обов’язкові негативні й регресійні перевірки

Nested code change; missing helper; import side effect; installed missing resource; incompatible dependency; changed code з historical test count; unsupported platform; normal/optimized import parity.

## Реальний acceptance

Clean install у задекларованому Python environment, build/install wheel у fresh directory, API/CLI smoke; фактично перевірена Windows/WSL матриця тільки за доступності, інше познач not tested.

## Definition of done

Source/wheel виконують одну реалізацію; жодних прихованих work-code dependencies у підтримуваному шляху; локальна suite відтворюється; build/provenance mutation tests проходять.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

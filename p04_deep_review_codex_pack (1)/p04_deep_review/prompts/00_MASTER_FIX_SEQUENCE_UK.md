# Головний послідовний prompt для Codex

Ти продовжуєш вже погоджений InSAR Monitor, а не створюєш нову архітектуру. Працюй з канонічним checkout і не підмінюй p04 пізнішою робочою копією без diff. Прочитай AGENTS.md, README.md, docs/ARCHITECTURE_APPROVED_UK.md, docs/CURRENT_CAPABILITIES_UK.md, docs/P1.2_PREPROCESSING_CONTRACT_UK.md. Потім прочитай AUDIT_UK.md, FINDINGS.json, SOURCE_EXCERPTS.md і правила `01_RUN_ADMISSION_RULES_UK.md` цього пакета. Код аудиту - negative contract probes, не наукові дані.

Мета цього завдання: послідовно усунути підтверджені дефекти, після чого завершувати існуючі модулі до перевірюваних acceptance criteria. Не починай з PS/SBAS, нового frontend або чергового all-pairs run.

## Крок 0. Зафіксуй, що саме ти змінюєш

1. Покажи canonical path, branch/commit, dirty diff, Python executable, module.__file__, installed package/engine identities. Не перезаписуй незакомічені зміни користувача.
2. Зістав архів цього аудиту (SHA256 `31e6d7ea814f4824425bd5084911878f508bec50f42ef94a70a7d870f00ac0d0`) із поточним кодом. Якщо код уже змінився, перевір кожне finding і познач APPLIES/FIXED/NOT_REPRODUCED/BLOCKED із доказом. Не застосовуй старі line numbers як patch.
3. Збережи existing raw data/cache/results. Дані не переносити в Git. Виконувані missing helpers і actual run scripts мають бути tracked або explicit verified external dependency.
4. Запиши свіжий baseline suite. Орієнтир аудиту:581 passed,5 failed,5 skipped на його Linux/Python3.13 середовищі. Це не очікуваний результат для кожної ОС і не мета підгонки.

## Крок 1. Регресійні тести перед виправленням

Запусти `evidence/reproduce_deep_review.py` та `evidence/reproduce_previous_findings.py` на ізольованій копії. Прочитай usage у headers; не всі standalone probes мають --help. Вони не потребують SAR/network. Для кожного актуального дефекту перенеси мінімальний negative case в repository tests. Після fix перевіряй очікувану правильну поведінку, а не те, що старий probe усе ще відтворюється.

Синтетичні SAFE/metadata і mock HTTP дозволені тільки в чітко позначених tests. Не використовуй їх для робочих discovery, science validation або UI, коли provider не відповідає.

## Крок 2. Виправлення у порядку ризику

A. D01, D02, D03: захист входів від output alias; truthfulness execution/exit codes; required artifacts перед success. Негативні тести мають підтвердити незмінність inputs і відсутність помилкового completed.

B. D04, D05, D06, D07: один accepted product set; coverage саме вибраних bursts; незмінність stack/plan binding до preprocessing; strict grid/CRS/metadata completeness. Не приймай problems=[] і hash як доказ правильності геометрії.

C. D08, D09, D10, D23, D24, D27: відтворюване середовище, recursive source identity, installable helpers, current wheel, diagnostic dependencies, module coverage і свіжі test receipts. Відсутній executable helper не відтворюй по пам’яті.

D. D11, D12, D13: process-tree supervision, isolated writable SNAP homes, bounded native logs, cache import recovery, semantic checkpoints. Перевір restart і cancellation без важкого SAR.

E. D14-D17: provider contract parity, strict metadata, реальні attempt/body/deadline/disk caps, no-clobber output. CDSE можна лишити capability-disabled до його acceptance; це не блокує явно ASF-only profile. Не маскуй неготовий CDSE fallback.

F. D18-D22: circular statistics, deburst time-domain contract, UTC, explicit runtime guards, complex I/Q contract. Не виправляй LOS знак чи unwrap branches навмання. D19 і D20 спочатку уточнити за фактичними входами/native contracts, бо аудит чесно відділяє умовні ризики від доведеного дефекту.

G. D25, D26, D28: work-budget, Windows canonical paths, UI stale-request binding. Windows/browser acceptance виконуй на відповідному середовищі; не записуй PASS без нього.

Після кожної групи: мінімальний diff, нові тести, повна локальна regression suite, актуальний список решти defects. Не змішуй ці зміни з великим refactor. Наявні сильні SAFE/transfer/NoData/uncertainty checks не послаблювати.

## Крок 3. Реалізуй правила допуску, а не документ-обіцянку

В існуючих execution.py, quality.py, artifacts.py, CLI/API boundaries реалізуй версійований admission check за `01_RUN_ADMISSION_RULES_UK.md`. MODULE_READY не є ручним bool і не випливає з IMPORTED чи кількості тестів. Рішення обчислюється зі свіжих test/artifact/provider/engine evidence, прив’язаних до поточного code+inputs+scope.

Локальні тести не повинні вимагати готовності всієї production інфраструктури. Bounded pilot може створити відсутні science evidence, але не може обійти structural/resource gates. Full-run і publication мають різні вимоги. Missing required evidence = BLOCKED; ambiguous science = INCONCLUSIVE; blocked не перетворювати на PASS через --force.

## Крок 4. Завершуй модулі окремими інкрементами

Використовуй prompts 02-19 та MODULE_COMPLETION_MATRIX.md. Не запускай усі prompts одночасно. Спочатку environment/contracts/execution і data path, потім quality protocol, preprocessing і реальний ISCE2 pilot. Після acceptance common frontend - обрана гілка SBAS або PS, reference/controls, за потреби ASC/DESC E/U, publication/application integration. AUTO і forecasting не є прихованою передумовою SBAS.

Кожен модуль завершений тільки коли існують реальні функції, wired entry point, negative tests, integration evidence у потрібному environment і задокументовані межі. `IMPLEMENTED=True`, порожня функція, mock wrapper або README не означають завершення. За браку фізичних даних модуль може бути software-ready, але scientific acceptance залишається BLOCKED/INCONCLUSIVE.

## Крок 5. Звіт і зупинка

Поверни Completed / Validation / Problems / Next step; changed files; findings IDs з доказами; exact test commands і passed/failed/skipped; code/engine/environment identities; resource measurements; scopes NOT_VALIDATED. Не називай історичні counts новим прогоном.

На першій ітерації виконай тільки Кроки0-2A, додай початкову machine-readable readiness matrix і зупинись. Повний прогін, великі завантаження й наступний модуль - лише за окремою командою користувача та позитивним admission report. Не видаляй raw/results і не запускай дводенний job заради перевірки orchestration.

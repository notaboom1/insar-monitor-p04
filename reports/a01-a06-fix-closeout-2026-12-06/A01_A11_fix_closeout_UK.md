# Закриття аудиту A01–A06 — 2026-12-06

## Статус

Виправлення підготовлено у робочому дереві на базі `90e5efcbe91707114bf23953b2774ad2760509b8`; зміни не закомічені. Sentinel-1 не завантажувався. Збережені результати перевірок лежать у цій теці, а кодові probes — у `scripts/` і `tests/`.

| Finding | Статус | Доказ / межа |
|---|---|---|
| A01 | **FIXED** | `/api/asf-stacks/preflight` імпортує runtime status у route; actual-route тести охоплюють доступний/недоступний runtime, невалідний plan і ліміт transfer. |
| A02 | **FIXED** | ASF report передає `subswath` і `polarization` у форму та normalized job JSON; тест перевіряє IW1/VH, IW2/VV, IW3/HH і заміну раніше відкритого стеку. |
| A03 | **FIXED** | Додано явний residual-tolerance control; strict `< half_width_pixels` збережено, prior не генерується автоматично. |
| A04 | **FIXED** | Prepared-SBAS preflight читає обмежений schema/header/reference pixel, мережу, masks/components і оцінки ресурсів; негативні fixture відмовляють до queue, а worker-time перевірки й hash binding лишилися. |
| A05 | **FIXED** | Відсутній, порожній або неправильного типу CDSE token дає typed `CDSE_TOKEN_MISSING`; auth details не додаються в metadata. |
| A06 | **STILL_OPEN — код готовий, точний installed-runtime acceptance очікує build** | Фактичний `burst2safe 2.0.3` створив два SAFE, по 18 файлів, із перевіреними paths, inventories та completion receipts, без network. Прогін був через локальне Python 3.14.8 / GDAL 3.13.3 / PROJ 9.9.0; це не bundled runtime (manifest вимагає Python 3.12.10 / GDAL 3.10.0 / PROJ 9.5.1). Acceptance hook тепер виконує той самий сценарій із точного package. |
| A07 | **STILL_OPEN** | DEM datum transformation, повний master/ESD input handoff і single-burst GUI сценарій лишаються явною межею. Керований пілот може готувати ці входи вручну. |
| A08 | **STILL_OPEN** | Старий `dist/insar_monitor-0.3.0-py3-none-any.whl` не змінений; він stale та містить Windows DLL. Його не використовувати як новий deliverable. |
| A09 | **STILL_OPEN** | ASF environment ще потребує перевіреного точного Windows conda lock до solve/build. Runtime archive від попереднього workflow не замінює lock у репозиторії. |
| A10 | **FIXED у документації робочого дерева** | README, Windows quickstart, status matrix, TODO та implementation ledger тепер розрізняють поточні локальні зміни й старий accepted package. |
| A11 | **STILL_OPEN** | Upgrade/repair acceptance поверх попередньої інсталяції не виконувався. |

## Перевірки

- `scripts/check_project.py --report work/check_project_a06_2026-12-06.json`: **PASSED**, Python 3.12.16; 326 Python files compiled, 13 documents, 198 manifest paths, 0 errors. Копія звіту — `check_project.json`.
- Повний `pytest -q`: **2029 passed, 22 skipped, 23 subtests passed**, 481.99 s, Python 3.12.16 / pytest 9.0.2. Короткий Windows basetemp був у `%TEMP%`.
- Додатковий rerun host-runner resume/partial (5 cases) не дав придатного verdict у поточному sandbox: три cases стали `ERROR`, два — `PASSED`; pytest завершився `WinError 5 / PermissionError`, коли session cleanup намагався перелічити `basetemp`. Це повторилося з `%TEMP%` і каталогом у C:-робочій області; детальний вивід — `a06-host-runner-regressions.log`. Не трактую цей запуск як збій логіки; повний suite вище пройшов на цьому worktree.
- Новий `tests/test_asf_burst2stack_runtime_integration.py` із `INSAR_TEST_ASF_PYTHON=C:\Nick\envs\burst2safe\python.exe`: **1 passed**. Повторний результат — `asf-burst2stack-runtime-integration.json`.
- Prepared-SBAS preflight regressions: **7 passed**; actual ASF/CDSE focused route regressions: **37 passed**; desktop form contract: **1 passed**; `node --check` і Node form contract пройшли.
- Pyflakes 4.1.0 на 293 active Python files (application packages без `src/isce2_s1/_vendor`, tests та змінені acceptance scripts): **0 undefined-name findings**. Non-F821 unused imports/locals не є результатом цього вузького check.
- `pip check`: **не пройшов** через неповне dependency closure встановленого MintPy 1.6.2 у `.venv312`: відсутні 15 його залежностей (включно з Cartopy, CVXOPT, Dask, lxml та іншими). Це стан локального dev environment; не результат ASF runtime acceptance. Повний перелік — `pip-check.log`.
- `git diff --check`: **PASSED** після фінальних змін документації.

## Runtime та release identity

Pinned ASF runtime archive з workflow run `47650436053`, source SHA `90e5efcbe91707114bf23953b2774ad2760509b8`, отримано й перевірено: **363172010 bytes**, SHA-256 `a2102d30a6d89ed1870e431651aeca6206a68c7fce287cab3644fa7c701aea95`. Provenance — `asf-runtime-artifact-provenance.json`.

Той workflow прийняв старий Setup на базовому SHA; його SHA-256 — `6347ad70ea2c5e3e57d43f79383f3246e5584c8e3648bfbedca98ab9b474ace9`. Він не містить цих незакомічених виправлень. Новий Portable/Setup і точний installed-runtime acceptance **не створені**, тому нового artifact SHA немає.

Офіційний builder відмовляється збирати dirty tree та вимагає чистий committed SHA. WSL `Ubuntu-E` має Python 3.14.4, але `zig` і `makensis` відсутні; Windows embedded Python archive та pinned wheel set також ще не підготовлені. Push або commit не виконувалися.

## Наступний крок

Потрібен окремий дозвіл на локальний commit цих змін, щоб виконати release builder для чистого SHA. Далі треба підготувати зафіксовані build inputs, зібрати Portable/Setup і запустити exact installed-runtime acceptance. До того часу попередній Setup не є доказом виправленого стану.

Науковий стан не змінювався: `scientific_readiness=NOT_VALIDATED`, `scientific_acceptance=false`. Реальний campaign run і незалежну geodetic acceptance не виконували.

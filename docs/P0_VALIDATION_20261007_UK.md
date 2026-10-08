# P0.1/P0.2: локальна і жива metadata-перевірка

Дата: 07.10.2026 (Europe/Kiev). Виконано тільки початковий етап
CODEX_START_PROMPT.txt. P0.3 та наступні модулі не запускалися.

## Completed

- Прочитано AGENTS.md, README.md, IMPLEMENTATION_STATUS.md, TODO.md,
  CODEX_START_PROMPT.txt та CODEX_HANDOFF_UK.md.
- Фактичний корінь — вкладений insar-monitor-codex/.
- Створено локальне середовище Python 3.12.14 (.venv312), встановлено editable
  insar-monitor 0.3.0 з requirements-dev.txt, без зміни pinned dependencies.
- Виконано repository checker, pytest, installed CLI help, pip check,
  справжній localhost HTTP smoke та metadata-only doctor/live-check.
- Виправлено лише підтверджені дефекти Windows і уточнено документацію встановлення.

## Validation

Середовище: Windows 10, build 19045, Python 3.12.14, x64. Це один перевірений
Windows environment, не повна platform matrix. Python узято з локального runtime
Codex, залежності встановлено в окремий venv. Глобальний Python не змінено.

| Перевірка | Результат | Evidence |
|---|---|---|
| Встановлення requirements-dev.txt | PASSED, усі заявлені версії збігаються | work/p0-20261007/install-python312-retry.txt |
| pip check | No broken requirements found | work/p0-20261007/pip-check.txt |
| Repository checker після виправлень | PASSED | work/p0-20261007/project-check-verified.json |
| pytest після виправлень | **301 passed, 3 skipped**, exit 0 | work/p0-20261007/pytest-verified.txt та .xml |
| Installed CLI --help | exit 0 | work/p0-20261007/cli-help.txt |
| localhost HTTP | 6 маршрутів HTTP 200; processing HTTP 501 | work/p0-20261007/http-smoke.json |
| doctor | Усі 3 DNS resolved; credentials MISSING | work/p0-20261007/doctor.json |
| Live metadata, фінальний код | **PASSED**, exit 0 | work/live-codex-20261007-03/validation.json |

HTTP smoke справді запускав uvicorn на випадковому локальному порту, перевіряв
/health, /ui/, JS, CSS, /docs, /openapi.json і POST /v1/processing/runs, після чого
зупиняв тільки свій процес. /health підтверджує відсутність production readiness
та end-to-end InSAR. Візуальний браузерний тест не виконувався.

Три skips: два opt-in live pytest; один тест справжнього filesystem symlink,
для якого Windows повертає WinError 1314 (немає привілею). Окремий тест guard
через контрольований is_symlink та тест symlink у ZIP виконані успішно;
вони не заявляються як перевірка справжнього Windows symlink.

Unit/contract/socket тести використовують явно synthetic SAFE та історичні ASF
fixtures. Їх не змішано з новими живими відповідями провайдера.

### Живі метадані

Фінальний запуск — work/live-codex-20261007-03/:

- 7 SLC records; вибрано S1:IW:ASCENDING:094:VV.
- 6 BURST records; PREPARED_METADATA_ONLY; preparation_errors порожній.
- 3 acquisition epochs: 2021-01-02, 2021-01-14, 2021-01-26.
- Два required burst IDs: 094_200142_IW2 і 094_200143_IW2; у кожній епосі
  complete_burst_set=true, CONSECUTIVE_WITHIN_PARENT, немає missing burst IDs.
- Три epoch coverage checks без problems, metadata coverage fraction=1.0.
  Це покриття за метаданими, не перевірка valid radar samples або ESD overlap.
- Збережено два справжні raw JSON responses (16938 та 18143 bytes), request,
  result і manifests із SHA-256 у catalogue_runs/.
- Два replay: code_matches=true, result_matches=true,
  all_responses_consumed=true. Integrity перевірено для обох manifests.
- **DESC відсутній; requested_directions_satisfied=false.** PASSED означає
  проходження наявного metadata pipeline для доступного ASC-стеку.
  Повний BOTH, East/Up та наукова готовність не підтверджені.
- download_requested=false, download_performed=false; радарних даних немає.

## Problems

1. Python 3.11.15 не підтримує pinned tifffile 2026.5.15 (Requires-Python >=3.12).
   Виправлено README/коментар requirements-dev; metadata-only minimum у pyproject
   залишено 3.11. Наявний старий pip 22.3 також несумісний із Python 3.12;
   оновлено тільки bootstrap pip у локальному .venv. Bundled Python не зміг
   запустити ensurepip, тому встановлення у .venv312 виконано через pip --python.
2. Sandbox блокував індекс пакетів та HTTPS ASF; pytest отримував WinError 5
   на власних temporary directories. Дозволені повтори поза sandbox пройшли.
   Початковий pytest: 190 passed, 2 skipped, 105 setup errors; це середовище,
   не 105 підтверджених дефектів програми. Діагностичні журнали збережено.
3. Перший pytest поза sandbox: 276 passed, 19 failed, 2 skipped.
   SAFE manifest має POSIX paths; Windows Path формував backslashes.
   Два порівняння виправлено через as_posix(), без послаблення path/checksum checks.
   Додано негативні тести відсутніх references для TIFF/product/calibration.
4. Після цього залишався один дефект: UTF-8 completed receipt з Unicode шляхом
   читався в системному кодуванні, порушуючи hash. Додано encoding='utf-8'
   і regression test із кириличним output та емульованим cp1251 default.
5. Тест .netrc помилково вимагав Unix chmod semantics на Windows. Розділено
   очікування платформ; додано незалежні перевірки POSIX 0600/0644 guard.
   Production credential policy не змінювалася. Secret files не читалися в чат.
6. Live attempt -01 FAILED/ConnectError, збережений без fallback. Attempt -02
   PASSED до runtime-виправлень; -03 PASSED із фінальним code hash.
7. Git не був у PATH; знайдений bundled Git підтвердив, що папка не є Git repository.
   Git history не створювалася; перелік змін звірено з HANDOFF_CHECKSUMS.sha256.

## Changed files

- src/insar_monitor/safe_validation.py — два порівняння manifest paths.
- src/insar_monitor/ingestion.py — явне UTF-8 читання completed receipt.
- tests/test_safe_validation_m02.py — regression checks references/symlink guard;
  обґрунтований skip тільки при Windows WinError 1314.
- tests/test_ingestion_m02.py — Unicode/legacy-locale receipt reuse regression.
- tests/test_transfer_m02.py — platform-correct .netrc test та POSIX guard cases.
- README.md, requirements-dev.txt — вимога Python 3.12+ для dev/io.
- .gitignore — виключено локальний .venv312/.
- TODO.md — P0.1/P0.2 позначено виконаними із явними обмеженнями.
- docs/IMPLEMENTATION_STATUS.md — результати нової перевірки окремо від історії.
- docs/P0_VALIDATION_20261007_UK.md — цей новий звіт.

Нові локальні артефакти: .venv/, .venv312/, work/p0-20261007/ (журнали,
HTTP helper, machine-readable reports), work/live-codex-20261007-{01,02,03}/.
Історичні reports/, архітектура, pyproject.toml, locks і handoff manifests незмінні.
Новий handoff package не готувався. Порівняння hashes: work/p0-20261007/changed-files.json.

## Команди

Виконувалися з insar-monitor-codex/. Основні успішні команди PowerShell:

```powershell
# Після створення .venv312 доступним Python 3.12.14:
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip --python .venv312 install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pip --python .venv312 check
.\.venv312\Scripts\python.exe scripts/check_project.py --report work/p0-20261007/project-check-verified.json
.\.venv312\Scripts\python.exe -m pytest -q -rs --junitxml=work/p0-20261007/pytest-verified.xml
.\.venv312\Scripts\insar-monitor.exe --help
.\.venv312\Scripts\python.exe work/p0-20261007/http_smoke.py
.\.venv312\Scripts\insar-monitor.exe doctor --output work/p0-20261007/doctor.json
.\.venv312\Scripts\insar-monitor.exe live-check examples/fairbanks_request.json --output work/live-codex-20261007-03
```

live-check сам виконав verify_run/replay_run для обох metadata runs і записав
replays.json. Для нового live запуску завжди потрібне нове ім'я каталогу.

## Next step

Зупинено після P0.1/P0.2. Наступний крок за окремим дозволом — P0.3:
локально налаштувати Earthdata та отримати один явно вибраний burst із перевіркою
identity/ZIP/SAFE/IQ і вимірюванням transfer/cache bytes. Секрети не надсилати в чат.
Окремо уточнити часовий інтервал/AOI, якщо потрібний повний ASC/DESC результат.
Docker, macOS/Linux, повний browser QA та реальна provider SAFE compatibility
залишаються неперевіреними в цьому запуску. PS/SBAS, деформації та наукова точність
не валідовані; scientific_readiness залишається NOT_VALIDATED.

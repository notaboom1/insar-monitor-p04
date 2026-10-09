# Runbook M0.1

Актуальні installation/API/CLI приклади наведено у README.md. Вихідна архітектура M0 збережена у ARCHITECTURE_UK.md; вона не є переліком уже готових функцій.

1. Створити venv, установити поточний package із requirements-runtime.lock constraints. Для тестів додати extras test,geodesy.
2. Перевірити pytest без live. Немає потреби в Earthdata account для catalogue metadata.
3. Налаштувати config.example.toml через INSAR_CONFIG. Data directory має бути доступною для запису. AOI передається ASF і зберігається в локальних evidence files.
4. Запустити UI на localhost або CLI search із власним request JSON. При HTTP/DNS/schema failure не буде підставних сцен або successful result.json.
5. Переглянути selected_stacks, coverage, period gaps, rejected, missing_directions. Catalogued URL не означає підтверджений доступ до asset.
6. Виконати prepare-subset, перевірити PREPARED_METADATA_ONLY та відсутність preparation_errors. Single burst / cross-slice annotations / ESD warnings не означають наукову готовність.
7. Перевірити hashes і explicit replay завершеного metadata run.

## Явне збирання multi-burst SAFE

`insar-monitor acquire` — вимкнена застаріла команда. Для отримання й збирання пари
використовуйте `assemble-multiburst-pair`: програма сама виконає обидва запити через
ASF `burst2safe` і перевірить отримані SAFE. Це явна мережева дія; вона не запускається
автоматично через API або UI. Спочатку створіть перевірений ASF subset plan і
налаштуйте Earthdata авторизацію локально в SAR-середовищі.

```powershell
insar-monitor assemble-multiburst-pair work\subset.json --stack 0 --reference-epoch 0 --secondary-epoch 1 --output-dir work\pair --output work\multiburst-pair-report.json
```

Команда перевіряє напрямок, relative orbit, swath, поляризацію та однаковий ordered
burst layout до початку завантаження. Вона запускає reference і secondary послідовно,
відмовляється перезаписувати наявний output, застосовує deadline/disk reserve/розмірні
межі з `[download]` і не зберігає stdout/stderr upstream-інструмента. Встановлюйте
`burst2safe` окремо від API venv; upstream приймає явні burst granule IDs і використовує
Earthdata token або локальні credentials. Не додавайте секрети до команди, JSON evidence,
Git чи чату. Документовані передумови сумісності burst наведені в
[ASF burst2safe](https://github.com/ASFHyP3/burst2safe).

`assemble-multiburst-pair` виконує реальні мережеві запити, створює SAFE та записує
результат у звіт. Це лише структурна перевірка SAFE;
вона не підтверджує AOI valid-sample coverage, parent-SLC equality, фазову неперервність
чи готовність до InSAR. Фактичні версії та повне середовище потрібно зафіксувати після
першого успішного integration run.

## Діагностика

- 422: AOI/date/schema/policy error або неможливий subset plan.
- 503: ASF/transport/protocol failure. Не є успішним пошуком із нульовою кількістю сцен.
- FAILED у manifest: відтворювати як успішний result не можна.
- BLOCKED_TRUNCATED: звузити запит або обґрунтовано змінити budget; не використати перші N сцен як повний стек.
- PARTIAL_DIRECTIONS: немає придатного стека принаймні для одного з вибраних напрямів.
- INVALID_PROVIDER_METADATA: перевірити rejected і raw responses; не ігнорувати silently.

Dockerfile виправлений, але не збирався. Для production потрібні окремі auth, storage, jobs, operational limits та контейнерні image digests.

# Runbook M0.1

Актуальні installation/API/CLI приклади наведено у README.md. Вихідна архітектура M0 збережена у ARCHITECTURE_UK.md; вона не є переліком уже готових функцій.

1. Створити venv, установити поточний package із requirements-runtime.lock constraints. Для тестів додати extras test,geodesy.
2. Перевірити pytest без live. Немає потреби в Earthdata account для catalogue metadata.
3. Налаштувати config.example.toml через INSAR_CONFIG. Data directory має бути доступною для запису. AOI передається ASF і зберігається в локальних evidence files.
4. Запустити UI на localhost або CLI search із власним request JSON. При HTTP/DNS/schema failure не буде підставних сцен або successful result.json.
5. Переглянути selected_stacks, coverage, period gaps, rejected, missing_directions. Catalogued URL не означає підтверджений доступ до asset.
6. Виконати prepare-subset, перевірити PREPARED_METADATA_ONLY та відсутність preparation_errors. Single burst / cross-slice annotations / ESD warnings не означають наукову готовність.
7. Перевірити hashes і explicit replay завершеного metadata run.

## Окреме необов'язкове завантаження

Цей шлях збережено з M0, але його виконання в delivery environment не перевірене. Спершу перевірити volume/disk budget, resume policy та можливість доступу до Earthdata. Не передавати credentials через API, Git або CLI arguments. Налаштувати авторизацію відповідно до документації burst2safe, наприклад захищений .netrc або EARTHDATA_TOKEN у власному середовищі.

У separate acquisition environment встановлюється burst2safe. Фактичну версію та повний environment потрібно зафіксувати після успішного integration run. Після цього явна команда:

```bash
insar-monitor acquire work/subset.json --stack 0 --epoch 0 --output work/acquisition
```

Ця команда вже завантажує дані. API/UI її автоматично не запускає. Обгортка не є надійним downloader із resume і не робить повну SAFE/SAR validation. Після download не починається автоматично PS або SBAS. Завжди перевіряти acquisition.log, artifacts і annotations окремо.

## Діагностика

- 422: AOI/date/schema/policy error або неможливий subset plan.
- 503: ASF/transport/protocol failure. Не є успішним пошуком із нульовою кількістю сцен.
- FAILED у manifest: відтворювати як успішний result не можна.
- BLOCKED_TRUNCATED: звузити запит або обґрунтовано змінити budget; не використати перші N сцен як повний стек.
- PARTIAL_DIRECTIONS: немає придатного стека принаймні для одного з вибраних напрямів.
- INVALID_PROVIDER_METADATA: перевірити rejected і raw responses; не ігнорувати silently.

Dockerfile виправлений, але не збирався. Для production потрібні окремі auth, storage, jobs, operational limits та контейнерні image digests.

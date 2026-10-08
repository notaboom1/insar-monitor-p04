# InSAR Monitor M0.1 · version 0.2.0

Локальний модуль пошуку реальних Sentinel-1 SLC metadata, відбору стеків та підготовки burst subset. Продовження M0 без переписування геодезичних модулів.

**Межа готовності:** це не PS-InSAR/SBAS processor. Обидва live-тести ASF були запущені, але завершилися DNS-помилкою в середовищі розробки. Підтверджено локальну логіку та обробку невеликої вибірки історичних metadata з офіційного репозиторію ASF. Успішне live-з'єднання, завантаження SLC та читання SAFE тут не підтверджені.

## Запуск

Python 3.11+ задекларований; фактично перевірено Python 3.13.5 на Linux. Windows/macOS окремо не тестувалися.

```bash
python -m venv .venv
```

Активація у Windows PowerShell: `.venv\Scripts\Activate.ps1`. На Linux/macOS: `source .venv/bin/activate`.

```bash
python -m pip install -c requirements-runtime.lock -e ".[test,geodesy]"
python -m pytest -q
python -m uvicorn insar_monitor.api:app --host 127.0.0.1 --port 8000
```

Інтерфейс: `http://127.0.0.1:8000/ui/`. OpenAPI: `http://127.0.0.1:8000/docs`.

Для самого пошуку достатньо `pip install -c requirements-runtime.lock -e .`. SciPy потрібен лише додатковому модулю reference та повному набору математичних тестів. ASF SDK більше не є runtime-залежністю: використовується документований HTTP endpoint ASF. Встановлення залежностей потребує доступу до package index або локального wheelhouse.

Інтерфейс дозволяє задати прямокутник координатами або завантажити GeoJSON, вибрати UTC-дати, поляризацію, ASCENDING/DESCENDING/BOTH. Є контур AOI без картографічної підкладки. Повноцінного React/Next.js map editor та KML-імпорту на цьому етапі немає. Немає автоматичного пошуку, демонстраційних сцен або зовнішнього CDN.

## CLI

```bash
insar-monitor search examples/fairbanks_request.json --output work/slc.json
insar-monitor prepare-subset work/slc.json --output work/subset.json
```

Це справжні мережеві запити ASF, не читання тестових fixtures. Замініть AOI та період своїми. `prepare-subset` отримує тільки metadata, не SLC-пікселі.

```bash
insar-monitor verify-run work/runs/RUN_ID
insar-monitor replay work/runs/RUN_ID --output work/replayed.json
```

Replay виконується лише за явною командою із попередньо успішно збереженого запуску. При недоступному ASF система не перемикається на fixtures/replay. Контрольні суми перевіряються перед читанням. Відтворення не підтверджує поточну доступність продуктів на сервері.

## Конфігурація

Скопіюйте `config.example.toml` у свій файл і передайте `insar-monitor --config my-config.toml search ...` або задайте `INSAR_CONFIG`. Пріоритет: defaults < TOML < `INSAR_*` environment. Для вебсервера також використовується `INSAR_CONFIG`.

Пороги `stack_policy` передаються в JSON-запиті. Початково: мінімум 3 acquisitions, покриття target і processing AOI не нижче 0.999, проміжок між датами та від країв періоду до 36 днів, охоплення щонайменше половини запитаного часового інтервалу. Це інженерні пороги відбору metadata, не критерії придатності для PS/SBAS.

GeoJSON має містити замкнуті 2D Polygon/MultiPolygon у WGS84 lon/lat. Немає silent repair. AOI до 10000 км², координати між 80°S і 80°N, локальна протяжність до 15°. Antimeridian потребує окремого розбиття. Дати `YYYY-MM-DD` трактуються включно для обох календарних днів у UTC; явні timestamps використовують інтервал `[start,end)`.

## Поточний pipeline

```text
AOI + dates + polarization + direction
  -> ASF SLC metadata
  -> strict normalization and local spatial/date filtering
  -> direction + relative-orbit grouping
  -> union of slices within platform + absolute-orbit acquisitions
  -> coverage and temporal screening
  -> deterministic selection per direction
  -> ASF burst lookup for selected tracks
  -> selected parent-SLC / acquisition association
  -> common burst layout and epoch coverage checks
  -> explicit metadata-only subset plan
```

Наявність download URL позначається `CATALOGUED_DOWNLOAD_UNVERIFIED`, bursts - `ON_DEMAND_AUTH_REQUIRED`; за відсутності URL - `NO_DOWNLOAD_URL`. Поле `online` залишається `null`. Автентифіковані probes не виконуються.

## Шари

- `web/`: ізольований статичний клієнт; немає InSAR-логіки.
- `api.py`, `cli.py`: інтерфейси; `catalogue.py` / `http_source.py`: acquisition adapter.
- `stacks.py`, `subset.py`, `planning.py`: metadata-алгоритми та планування.
- `provenance.py`, `replay.py`: локальні immutable runs та перевірка відтворення.
- `acquire.py`: окрема явна CLI-обгортка зовнішнього burst2safe, не SAR engine.
- `geometry.py`, `reference.py`, `network.py`: незмінені математичні модулі M0.

`POST /v1/processing/runs` повертає 501. Production auth, queue, PostGIS, object storage і PS/SBAS workers не додані. Сервер запускайте на localhost, не як публічний сервіс.

## Перевірки та документація

`docs/AUDIT_M0_1_UK.md` - аудит і перелік виправлень. `docs/DATA_PIPELINE.md` - контракт та subset-обмеження. `docs/VALIDATION.md` і `reports/qa/` - фактичні результати перевірок, зокрема невдалі live-запуски.

```bash
# Локальні автоматичні тести, без мережі
python -m pytest -q -m "not live"

# Справжні read-only integration tests, потрібен доступ до ASF
# Linux/macOS:
INSAR_LIVE_TEST=1 python -m pytest -q -m live
# PowerShell:
# $env:INSAR_LIVE_TEST="1"; python -m pytest -q -m live
```

Історичні записи лежать тільки в `tests/fixtures/asf/`. Це вибірка полів з офіційних ASF fixtures, а не повна сира відповідь REST. Джерело, commit, перетворення, hashes і ліцензія включені. Вони не підключені до робочого UI як fallback.

`docs/ARCHITECTURE_UK.md` збережено як вихідну затверджену архітектуру M0. Її плани не означають, що всі компоненти вже реалізовані. Після цього інкременту наступний крок - закрити live metadata/SLC subset validation, а не додавати повний PS-InSAR.

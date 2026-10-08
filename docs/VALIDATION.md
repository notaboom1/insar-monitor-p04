# M0.2 / 0.3.0: реалізація та фактична валідація

Дата: 7 жовтня 2026 року. Вихідний код: наданий `insar_monitor_m01.zip`, версія 0.2.0.
Середовище перевірки: Linux x86_64, Python 3.13.5.

## Головний висновок

Додано обмежене отримання одного ASF burst ZIP, кеш, відновлення передачі,
перевірку диска та структурну перевірку SAFE. Локально підтверджені алгоритми
завантажувача, перевірки форматів і обробка помилок. Наскрізне отримання
реального Sentinel-1 burst у цьому середовищі НЕ підтверджене.

Новий явний live-запуск знову завершився DNS-помилкою на етапі SLC_SEARCH.
Earthdata-авторизація відсутня. Реальні радарні відліки не завантажувалися,
реальний SAFE провайдера не перевірявся. Успішні тести обробки мережевих відмов
не трактуються як успішний доступ до ASF.

## Completed

### Межі інкременту

Збережено чинні пошук, класифікацію, відбір стеків і підготовку subset M0.1.
Математичні файли `geometry.py`, `reference.py`, `network.py` побайтово збігаються
з M0.1. Порівняння SHA256: `reports/m02/unchanged_modules.json`.
PS-InSAR, SBAS, співреєстрація, нові карти деформацій не реалізовувалися.

Нові модулі: `download_config.py`, `transfer.py`, `safe_validation.py`,
`ingestion.py`, `diagnostics.py`. Нові CLI-команди: `doctor`, `live-check`,
`preflight-burst`, `download-burst`, `validate-safe`.

Старий необмежений external acquire навмисно вимкнено з повідомленням про
перехід на нову команду. Це зміна сумісності для старого download CLI,
а не прихований автоматичний запуск завантаження всього стека.

### Реальний провайдерський контракт

Використано документований ASF Burst Extractor:

```text
GET https://sentinel1-burst.asf.alaska.edu/{parent_slc}/{subswath}/{polarization}/{zero_based_index}.zip
```

ASF документує ZIP як ESA SAFE-представлення одного burst, відповіді 202/307
і необхідність Earthdata Login/asf-urs cookie [1]. URL походить із перевіреного
каталожного TIFF URL з тим самим parent/swath/polarization/index, змінюється
тільки документований тип файлу. Довільного server-side crop по полігону тут немає.
Обраний варіант дозволяє обмежити перший тест одним burst, не збираючи SAFE вручну.

Прив’язка до підготовленого плану перевіряє manifest hash, статус, стек,
acquisition, burst layout, ідентифікатори, parent SLC та URL. Це локальні
перевірки цілісності та узгодженості, не цифровий підпис провайдера.

### Передавання, ресурси, секрети

Перед початком перевіряються обсяг вільного місця, ліміти архіву й розпакування.
За замовчуванням: ZIP до 512 MiB, розпаковані дані до 768 MiB, резерв 512 MiB.
На одному диску консервативний preflight потребує 1792 MiB вільного місця.
Це верхня межа виділення місця, не виміряний розмір реального burst.

Додано потокове записування `.part`, SHA256, контроль довжини, блокування кешу,
обмежені повтори/опитування, загальний deadline та ліміт кількості HTTP-запитів.
Продовження можливе лише для перевіреного partial-файлу з відомою довжиною,
сильним ETag і коректним 206 Content-Range. При відсутньому/слабкому ETag або
ігноруванні Range завантаження починається заново, без сліпого дописування [3].
Підтримку Range конкретним ASF storage endpoint наживо ще не перевірено.

Кешований завершений ZIP перед повторним використанням хешується. Пошкоджений
кеш не приймається. Валідований результат не розпаковується повторно без потреби;
наявний SAFE знову проходить перевірку та порівняння контрольних сум.

Earthdata token/.netrc/локальні environment credentials читаються тільки локально.
Cookie-bootstrap побудовано за підходом офіційного burst2safe [2], але фактичну
авторизацію не перевірено. Credentials не записуються в manifests або логи;
підписані redirect URLs також не зберігаються. Секрети не передаються на S3.
Перенаправлення обмежені дозволеними HTTPS-хостами. Windows-гілка file lock
існує в коді, але виконувалася тільки Linux-гілка.

Лічильник передавання означає отримані байти тіл відповідей asset, а не повний
мережевий трафік з TLS/headers/auth/polling. Прийняті мережею буфери можуть
перевищити прикладний ліміт до скасування запиту. Після успіху окремо
обліковуються bytes ZIP і SAFE. Реальні transfer/storage цифри для Sentinel-1
в цьому звіті не наведені, бо payload не отриманий.

### SAFE та TIFF

Розпакування відбувається у приватний staging-каталог з перевіркою шляхів,
CRC, кількості файлів, обсягу, дублювання імен, symlinks і encrypted ZIP.
Фінальний результат публікується після успішної перевірки. Наявний output
не перезаписується мовчки; невдалий власний staging прибирається.

Перевіряються один SAFE root, manifest references/sizes/checksums за їх наявності,
product/calibration/noise headers, mission, SLC/IW, поляризація, орбіти,
кількість bursts, часові й розмірні узгодження, valid-sample masks, геометричні
координати, TIFF strip bounds та комплексний формат I/Q. Читається невелика
вибірка комплексних відліків, а не весь растр у RAM.

Підтриманий валідатором шлях обмежено одним burst і uncompressed strip-based
complex TIFF. Detected-растр не приймається як комплексний SLC. Точна сумісність
із реальним ZIP, який поверне ASF, лишається відкритим provider-contract тестом.

Статуси:

```text
ARCHIVE_COMPLETE_UNVALIDATED
DOWNLOADED_AND_STRUCTURALLY_VALIDATED
scientific_readiness = NOT_VALIDATED
scope = ONE_BURST_ONLY_NOT_COMPLETE_EPOCH_OR_STACK
```

Останній статус не змінюється на наукову готовність навіть після проходження
структурних перевірок. `validate-safe` без переданої Scene перевіряє структуру,
але не підтверджує прив’язку до обраного каталожного запису.

## Validation

| Перевірка | Фактичний результат | Межа підтвердження |
|---|---|---|
| Повторний baseline M0.1 | 145 passed, 2 skipped | До змін M0.2 |
| Фінальні локальні тести M0.2 | 256 passed, 2 skipped | 111 доданих локальних test cases |
| Покриття Python statements | 2026/2251, 90.0% | Не branch coverage і не наукова точність |
| Локальний TCP HTTP-сервер | Пройдено | Реальний socket/HTTPX, штучний test-only payload |
| Новий явний live-check | FAILED, exit 1 | DNS-помилка на SLC_SEARCH |
| Earthdata authentication | Не виконано | Credentials відсутні |
| Реальний burst download / SAFE | Не виконано | Немає фактичного радарного payload |
| Wheel build / install / smoke | Пройдено | З уже встановленими залежностями |
| Docker, Windows/macOS, browser visual QA | Не виконано | UI не змінювався |

Фінальний pytest:

```text
256 passed, 2 skipped in 2.49s
```

Два наявні live-тести M0.1 пропускаються за замовчуванням. Окремий новий
`live-check` реально запускався та завершився помилкою, не був пропущений.
Лічильник 256 не включає цей невдалий зовнішній запуск як успішну перевірку.

### Що перевірено локально

Нові тести охоплюють streaming/retry/polling/redirect, HTTP auth boundaries,
ETag/If-Range/Content-Range, обрив і повтор, weak ETag, відповідь 200 замість 206,
416, зміни remote entity, response/file/disk budgets, пошкодження partial/cache,
file locks, credentials privacy, config/CLI, цілісність plan/receipt,
SAFE/ZIP/XML/TIFF та повторне використання завершеного результату.

`test_socket_transport_m02.py` запускає справжній локальний HTTP-сервер,
обриває передавання, після чого сервер відповідає на Range і клієнт збирає
побайтово правильний файл. Переприв’язка тестових URL до loopback існує
тільки у тесті. Це перевірка HTTP-транспорту, не звернення до ASF.

`tests/m02_helpers.py` містить явно названий SYNTHETIC_TEST_ONLY.SAFE та малий
TIFF для перевірки структури і негативних випадків. Синтетичні дані не включені
в runtime-каталог і не підставляються при мережевій помилці.

У regression tests залишилися атрибутовані історичні metadata ASF з M0.1:
SLC 02.01.2021, 14.01.2021, 26.01.2021 (Sentinel-1B, ASC94) та незалежний burst
15.08.2018 (Sentinel-1B, DESC174, IW3, index 5). Новий тест також перевіряє
побудову документованого ZIP URL для цього реального історичного burst запису.
Це не поточний повний каталог і не підтвердження завантаження його відліків.
Походження fixtures: `tests/fixtures/asf/`; докладний попередній звіт:
`docs/VALIDATION_M01.md`.

### Фактична мережева спроба

```text
2026-10-07 15:59:11-15:59:21 UTC
command: insar-monitor live-check examples/fairbanks_request.json --output reports/m02/live_01
status: FAILED
active_stage: SLC_SEARCH
download_requested: false
download_performed: false
exit_code: 1
```

Для обмеження невдалого діагностичного запуску були задані environment
`INSAR_RETRIES=0`, `INSAR_CONNECT_TIMEOUT_S=5`, `INSAR_READ_TIMEOUT_S=10`,
`INSAR_SEARCH_DEADLINE_S=30`; effective settings збережені у catalogue-run.
`doctor` зафіксував DNS_FAILED / gaierror / errno -3 для catalogue, burst extractor
і Earthdata Login. Це діагностика поточного середовища, а не твердження про
недоступність ASF для інших користувачів. `credential_mode=MISSING`.

У папці збережено validation.json, doctor.json, запит і FAILED manifest.
Успішного SLC result або вигаданих сцен немає. До BURST search, download і
реального SAFE validation виконання не дійшло. Неавтентифікований запит на
отримання payload окремо не запускався за відсутності валідованого плану.

### Пакування

Зібрано `insar_monitor-0.3.0-py3-none-any.whl`, встановлено через `--no-deps`
в окремий каталог, перевірено поза вихідним деревом. Версії package і metadata
дорівнюють 0.3.0, imports io validators працюють, CLI help працює,
`/health` і `/ui/` повертають 200, processing endpoint лишається 501.
Це не чисте завантаження та встановлення всіх залежностей з PyPI.

## Problems

Жоден успішний зовнішній запуск поточного metadata/download ланцюжка ще не
підтверджений. Наступна перевірка має включити справжні відповіді ASF,
Earthdata cookie, реальний ZIP та фактичний SAFE. Строгий валідатор може
виявити непідтримуваний легітимний варіант provider output; тоді потрібне
обґрунтоване виправлення з новим регресійним тестом, не вимкнення перевірок.

Один burst не дорівнює повному AOI, acquisition чи stack. Не виконано повний
XSD validation, чисельну перевірку calibration/noise tables, comparison samples
із повною parent SLC, valid-sample projection на AOI, cross-burst/cross-slice
continuity, precise orbit/DEM preparation, coregistration або geodetic validation.

Кеш зберігає ZIP і розпакований SAFE, щоб уникати повторного мережевого запиту.
Автоматичного eviction або видалення архівів немає. У рідкісному crash-вікні
між фінальним rename і записом receipt існуючий результат без receipt буде
відхилено, потрібен огляд/окремий output або очищення конкретного entry вручну.
Автоматичне відновлення всіх можливих filesystem crashes не заявляється.

Конфіденційні AOI й локальні шляхи можуть залишатися в evidence. Production
контроль доступу, retention, PostGIS, queue, Docker build, platform matrix
та навантажувальні перевірки залишаються поза цим інкрементом.

## Next step

Запустити `doctor` та metadata-only `live-check` у середовищі з доступом до ASF.
Після успішного формування плану та локального налаштування Earthdata явно
отримати один burst, перевірити SAFE, повторний cache hit і фактичні bytes/storage.
Команди та безпечне введення токена наведені в `docs/QUICKSTART_UK.md`.

Не переходити до multi-burst assembly або ISCE2/PS-InSAR до цієї перевірки.
Цей інкремент на цьому зупинено.

## Файли доказів

Актуальні M0.2: `reports/m02/summary.json`, `pytest.txt`, `pytest.xml`,
`coverage.json`, `baseline.txt`, `unchanged_modules.json`, `live_01/`,
`live_check_exit_code.txt`, `wheel_build.txt`, `wheel_install.txt`,
`installed_wheel_smoke.json`, `installed_cli_help.txt`.
Інші попередні підзапуски в reports/m02 відображають проміжні перевірки,
а `reports/qa/` та `reports/m0_baseline/` збережені з попередніх інкрементів.

## Первинні технічні джерела

1. ASF Sentinel-1 Burst Extractor: https://sentinel1-burst-documentation.asf.alaska.edu/
2. ASFHyP3 burst2safe, cookie bootstrap/download: https://github.com/ASFHyP3/burst2safe/blob/develop/src/burst2safe/download.py
3. RFC 9110, If-Range, Range, Content-Range, validators: https://www.rfc-editor.org/rfc/rfc9110.html
4. ASF Search API parameters: https://docs.asf.alaska.edu/api/keywords/

Джерела підтверджують контракт сервісів/протоколу, а не успішність запуску
цього коду проти поточного ASF. Код написано як окремий інкремент, без копіювання
повного стороннього рушія. Версії та наявні атрибуції fixtures збережено.

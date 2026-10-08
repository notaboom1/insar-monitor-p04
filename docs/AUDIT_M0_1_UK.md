# Технічний аудит M0 та інкремент M0.1

Дата: 7 жовтня 2026 року. Вхідні матеріали: надані insar_monitor_m0.zip та insar_monitor_architecture_uk.md. Аналізувався саме розпакований код, а не лише попередній опис. Вихідну архітектуру збережено.

## 1. Що вже працювало у M0

Базовий запуск дав 70 passed, 1 skipped. Існували AOI validation/buffering, ASF SDK adapter із локальним date/polarization filtering, незалежні орбітальні ключі, acquisition IDs за platform + absolute orbit, консервативний burst layout, SHA256 планів та окрема CLI-обгортка burst2safe. Планувальник уже блокував явно truncated catalogue.

Математичні модулі LOS inversion/covariance, внутрішнього reference screening та графа SBAS справді обчислюють свої чисельні задачі. Вони не отримують автоматично валідовані SAR-вимірювання. Штучного InSAR generator у runtime не знайдено. `/v1/processing/runs` повертав 501, а не випадкові точки чи деформації. Синтетичні дані були в тестах, що є нормальним для unit tests.

Фактичне порівняння байтів підтверджує: geometry.py, reference.py, network.py залишено без змін у M0.1. Повного переписування не виконувалося.

## 2. Що працювало неправильно або недостатньо

| Проблема M0 | Наслідок | Зміна в M0.1 |
|---|---|---|
| Перевірка `intersects` приймала дотик до межі | Нульове площинне покриття могло потрапити у кандидатів | Площа геометричного перетину, окремий coverage fraction |
| Не перевірялося повне покриття AOI на кожну дату | Частковий acquisition міг виглядати придатним | Union slices, target/processing AOI coverage, явні причини відмови |
| Був лише summary стеків | Немає обґрунтованого автоматичного вибору | Перевірка temporal span/gaps/edges та детермінований рейтинг |
| Platform у SLC і BURST міг відрізнятися регістром | Один супутник міг утворити різні acquisition IDs | Єдина нормалізація Sentinel-1A/B/C/D; перевірено на ASF fixture |
| Не було чіткого статусу доступності | URL можна було помилково сприйняти як підтверджений online product | Окремі обережні enum-статуси та online=null |
| Не було явних мережевих timeout/retry/response budgets | Недостатня керованість відмов | Власний bounded HTTP transport до документованого ASF API |
| Відсутні сирі відповіді та code/environment provenance | Пошук неможливо відтворити без повторної мережі | Immutable UUID runs, hashes, явний offline replay |
| Config і logging не були організовані як окремий шар | Складніше змінювати й діагностувати запуск | Strict TOML/env settings, JSON events, run/request IDs |
| Вхідний GeoJSON міг прийняти неявно закрите кільце/застарілий CRS | Ризик прихованої зміни геометрії | Замкнуті 2D rings, finite lon/lat, CRS/antimeridian checks, без repair |
| Docker COPY не включав README при readme у pyproject | Recipe не була перевірено придатною до build | COPY виправлено, додано writable work directory; Docker build усе ще не перевірений |

Базовий ASF SDK adapter замінено на прямий документований REST transport, щоб мати контроль timeout, сирих відповідей і replay без зайвої runtime-залежності. Ін'єкційний SDK boundary залишено для сумісності регресійних тестів. Це заміна адаптера acquisition, а не SAR engine чи всієї архітектури.

## 3. Чого бракувало і що є зараз

У M0 не було frontend, БД, job queue, object storage, SAR workers і наскрізної SLC-обробки. Їхня відсутність означала незавершеність затвердженої архітектури, а не готовий professional monitoring service.

Тепер є невеликий ізольований статичний web-клієнт із введенням bbox/GeoJSON, UTC-дати, polarization та directions, таблицею metadata, результатом вибору стеків і JSON export. Це не запланований повноцінний React/Next.js map editor. У UI немає InSAR-математики. API виконує тільки metadata I/O та планування; важкий SAR processing не вбудовано в HTTP handlers. External download CLI залишається окремим. Нові PostGIS/queue/processing layers навмисно не розгорталися в цьому інкременті.

SciPy перенесено в optional `geodesy`, тому каталог не вимагає його. HTTPX є явною runtime-залежністю. Додано reference constraints для транзитивних runtime-залежностей у перевіреному Linux/Python середовищі. Це не універсальний hash-locked lockfile для всіх OS і не перевірений Docker image digest.

## 4. Що виправлено перед наступним етапом

Виправлено spatial/date screening, нормалізацію платформ, конфігурацію, контроль помилок і provenance. Додано відбір окремих ASC/DESC relative-orbit стеків, зв'язування обраних SLC acquisitions із bursts, контроль parent SLC, пропущених epochs, спільного burst layout і покриття. Клієнтські прапорці selected та передану processing_aoi при subset preparation не приймаємо на віру: вони перераховуються.

План без повного каталогу, з invalid metadata, невідомим parent або недостатнім burst coverage блокується. Статус підготовленого плану - PREPARED_METADATA_ONLY, а scientific_readiness залишається NOT_VALIDATED. Automatic full-SLC fallback відсутній. Відомі payload bytes показуються без вигаданого download/peak-disk budget або відсотка економії.

## 5. Фактична валідація і незакриті блокери

Точні лічильники й журнали містяться у `docs/VALIDATION.md`, `reports/qa/pytest.*`, `reports/qa/live_pytest.*`.

Використано вибірку реальних історичних metadata з офіційного репозиторію ASF: три SLC Sentinel-1B від 02.01.2021, 14.01.2021 та 26.01.2021, ASCENDING, relative orbit 94; окремо один BURST від 15.08.2018, DESCENDING, orbit 174. Це незалежні історичні приклади, не синхронізована ASC/DESC пара. Файли є вибіркою полів із pinned fixture, а не поточною повною REST-відповіддю. Опис перетворень та hashes наведено поряд із ними.

Обидва явні live-запуски ASF, SLC та BURST, завершилися `[Errno -3] Temporary failure in name resolution`. Жодної успішної відповіді каталогу з поточної мережі немає. Цю помилку не замінено порожнім успішним результатом або збереженими сценами. Фактична online availability лишається невідомою.

Не виконано SLC download, SAFE structural/annotation/sample validation, ISCE2 coregistration, coherence, unwrapping, PS чи SBAS. Залишаються також download resume/cache, виміряний peak disk budget, контроль processor environment та точна перевірка cross-slice continuity. Наявність manifest.safe сама по собі не закриває ці питання.

Не підтверджено production deployment, Docker build, браузерну visual QA: Chromium запустився, але доступ до локальної сторінки заблоковано політикою середовища (ERR_BLOCKED_BY_ADMINISTRATOR) або запуск на Windows/macOS. Локальні HTTP UI routes та JavaScript syntax перевірено окремо. Local evidence містить геометрію AOI, тому для конфіденційних проєктів потрібні контроль доступу та retention policy.

## 6. Наступний крок

Закрити live validation саме цього модуля на машині з доступом до ASF: успішний реальний SLC/burst metadata run, його replay, явне отримання невеликого burst subset через Earthdata, перевірка SAFE/annotations і вимірювання фактичного transfer/storage. Спершу також доопрацювати resume/cache і disk preflight для download path. Не переходити одразу до повного PS-InSAR або нового великого функціонального модуля.

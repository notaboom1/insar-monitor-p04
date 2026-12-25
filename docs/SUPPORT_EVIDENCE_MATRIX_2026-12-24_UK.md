# SARVEX Desktop • Читання Sentinel-1 SAFE ZIP

**24 грудня 2026 року.** База [design/sarvex-workspace-20261215, 1f4c2d2](https://github.com/notaboom1/insar-monitor-p04/commit/1f4c2d25d5a811fba9f83a9fdb3b6f9d53dda18d). Повний SHA `1f4c2d25d5a811fba9f83a9fdb3b6f9d53dda18d`. Файли отримано через GitHub за цим SHA. Патч призначений для цієї версії гілки. У `main` на момент перевірки відсутня частина файлів Desktop.

## Застосування

У корені робочої копії звірте SHA і локальні зміни. Якщо гілка вже змінилася, спершу перевірте контекст патча. Команди нижче припускають, що файл патча лежить у корені. Не копіюйте нові модулі окремо перед застосуванням.

```bash
git rev-parse HEAD
git status --short
git apply --check SARVEX_SAFE_ZIP_1f4c2d2.patch
git apply SARVEX_SAFE_ZIP_1f4c2d2.patch
git diff --check
python -m pytest -q tests/test_archive_safe_reader.py tests/test_archive_safe_desktop.py
python scripts/benchmark_archive_safe.py
```

Потрібні Python 3.11+ та залежності проєкту з профілів Desktop і test у `pyproject.toml`. Для інтеграційних тестів із ICU використайте відповідну збірку бібліотеки з репозиторію або зберіть її командою `python tools/build_native.py` за наявності CMake і C/C++ toolchain. Читач не потребує нових зовнішніх пакетів. Зібраний раніше Windows Desktop потребує повторної збірки для включення змін.

## Як працювати в Desktop

1. Покладіть ZIP у папку проєкту або виберіть локальний файл кнопкою «Додати SAFE або ZIP». Для завантажень ASF використовується наявний звіт завершеного завдання. Залишено також окрему явну дію повного розпакування.
2. Виберіть групу з фактичним IW і поляризацією, дати та master. Для ZIP у списку проєкту показано верхню межу диска під стиснені TIFF. За відсутності footprint програма зберігає попереднє розділення груп із невідомим покриттям.
3. Відкрийте карту, перевірте burst і амплітуду master. Уточніть AOI та запустіть звичайний preflight. Усі перевірки EOF, DEM, геометрії та ESD збережені.
4. Для `safe_coreg`, `safe_ps`, `safe_sbas` черга з проєктом автоматично обирає кеш для DEFLATE. Без проєкту використовується потік. Під час перегляду та звичайного preflight TIFF на диск не записується. AOI визначає потрібні burst і вікна. Кешування одного каналу охоплює весь його TIFF.

Для 20 ZIP додаткова місткість під SLC дорівнює сумі нестиснених розмірів вибраних DEFLATED TIFF, яких ще немає в кеші. STORED дає нуль додаткових байтів під SLC. Місце для геометрії, вихідних масивів, DEM і орбіт плануйте окремо.

## Python API

```python
from pathlib import Path
import json
from isce2_s1.archive_safe_reader import (
    ArchiveMember, ArchiveOptions, Limits, SafeArchive, archive_session, check_cache_space,
)
from isce2_s1.safe import read_safe, read_burst

project = Path("my-project").resolve()  # наявна папка
path = project / "scene.zip"
options = ArchiveOptions(mode="auto", project=project, quota_bytes=64 << 30)
with archive_session(options):
    swath = read_safe(path, "IW3", "VV")
    member = swath.bursts[0].measurement
    print(member.access())
    samples, valid = read_burst(swath.bursts[0], 12, 28)
    descriptor = json.dumps(member.source(), ensure_ascii=False)

# Після перезапуску відновлення повторно перевіряє індекс і джерело.
restored = ArchiveMember.restore(json.loads(descriptor))
with restored.open("rb") as stream:
    stream.seek(0)
    header = stream.read(8)
print(check_cache_space([restored], options))
```

- `read_safe(path, swath, polarization, orbit_file=None, *, require_orbit_coverage=True, archive_options=None)` зберігає контракт каталогу. Явні параметри мають пріоритет над `archive_session`. За замовчуванням модуль читає потоком. Для кожного каналу відбирається XML за `adsHeader` і TIFF із відповідним basename.
- `read_burst(burst, row_start=0, row_stop=None)` повертає `complex64` і булеву маску на напіввідкритому інтервалі рядків. TIFF лишається односторінковим, із нестисненими смугами. Декодування та правила валідності збережені.
- `SafeArchive(path, options=...)` тримає перевірений індекс без відкритого дескриптора. Доступні `manifest`, `annotations`, `measurements`, `member(full_name)`, `select(member, iw, pol)`, `verify()`. Вибір каналу за змістом XML робить `read_safe`. При низькорівневому виклику `select` відповідність IW і поляризації передає викликач.
- `ArchiveMember.open("rb")` відкриває незалежний потік з обмеженими `read`, `readinto`, `tell`, `seek`. Закривайте через `with`. Для метаданих є `read_xml(limit)`. Дескриптори не діляться між потоками. Розміщення смуг повторно використовується в межах поточного індексу.
- `ArchiveOptions(cancelled=...)` приймає callable, який повертає true для скасування. Застосовується контракт `CancelledError` із `isce2_s1.errors`. Під час декомпресії та запису скасування перевіряється між блоками.
- `member.access()` повідомляє фактичний режим, зайняті байти `temporary_bytes`, запис під час цього вибору `written_bytes` та окремі ознаки перевірки CRC. `check_cache_space(members, options)` оцінює додаткові байти для вибраних каналів, перевіряє квоту і резерв та може створити службову папку й lock. Викликайте з TIFF, отриманими через `read_safe` у режимі stream. `preflight_native_job` дає `safe_archives` і `resource_estimate.safe_cache_bytes_upper_bound`. У маніфестах пари й стеку записується фактичний режим обробки.

| TIFF у ZIP | Політика | Доступ | Диск |
| --- | --- | --- | --- |
| STORED | будь-яка | прямий seek у межах запису | 0 |
| DEFLATED | stream | пропуск із декомпресією, перемотування з початку в межах бюджету | 0 |
| DEFLATED | auto | лише вибраний TIFF, XML обробляється у пам’яті | розмір TIFF на промаху |
| DEFLATED | reject | помилка ZIP_MODE для стисненого TIFF | 0 |

Відсутній проєкт у режимі auto, нестача диска, зайнятий кеш та перевищення бюджету потоку дають відповідно `ZIP_CACHE_PROJECT`, `ZIP_CACHE_SPACE`, `ZIP_CACHE_BUSY`, `ZIP_SEEK_LIMIT`. Немає автоматичного переходу до повного розпакування чи системної тимчасової папки.

## Джерело і цілісність

У `acquisitions[].safe` та `Swath.safe_path` зберігається реальний шлях до каталогу або ZIP. Для архіву `Swath.annotation` і `Burst.measurement` мають тип `ArchiveMember` без `__fspath__`. Для каталогу використовується `Path`. Відновлення повного Swath виконуйте повторним `read_safe` з тим самим вибором і EOF.

`member.source()` має схему `sarvex-safe-zip/1`. Вона містить абсолютний шлях, повне ім’я запису, розмір, CRC32, канал і п’ять полів ідентичності джерела. Це dev, ino, size, mtime_ns, ctime_ns у вигляді десяткових рядків для точного JSON round-trip. Зміна ідентичності блокує повторне використання. Перенесений ZIP потрібно вибрати повторно. Відтворюйте лише власні довірені локальні описи.

- Індекс перевіряє EOCD і ZIP64, локальні й центральні заголовки, розміри, descriptor, метод, межі й перекриття. Відхиляються неоднозначні імена, traversal, UNC, пристрої, посилання, шифрування й конфлікти з іменами Windows. XML, що читається, має бути UTF-8 без DTD та оголошень сутностей.
- `_signal_sources()` передає фізичний ZIP до штатного SHA-256. Для автоматичних орбіт використовуються SHA-256 нестиснених manifest і annotation. Під час запуску через чергу для відомих завантажень ASF перевіряється також SHA-256 із квитанції. Для локального ZIP без зовнішньої контрольної суми перший хеш лише фіксує вхід.
- Структурна перевірка й читання окремих рядків не підтверджують повну CRC. Перед обробкою пари або стеку перевіряється CRC вибраного TIFF. Це додатковий прохід для прямого читання. `SafeArchive(path).verify()` послідовно перевіряє всі записи, включно з невибраними каналами. `ArchiveMember.sha256()` читає повний нестиснений запис і перевіряє CRC. CRC й локальні атрибути не гарантують автентичність. Вхід і проєкт мають бути на довіреному локальному диску.
- Кеш у `<project>/.sarvex-safe-v1/` використовує SHA-256 серіалізованого опису як ключ. Під час першого повторного використання в новому завданні байти кешу звіряються за SHA-256 з декомпресованим оригіналом. Це коштує додаткового читання. Усередині завдання повторна перевірка використовує ідентичність файлів.
- Запис під системним блокуванням, ексклюзивний `.part`, перевірка розміру і CRC, fsync та перейменування. Скасування прибирає свій незавершений файл. Після аварії наступний запис того самого ключа прибирає залишок відповідного формату. Немає автоматичного видалення готових TIFF, ZIP чи результатів. Якщо квота вичерпана, після зупинки завдань можна вручну прибрати непотрібні кешовані TIFF саме у цій службовій папці.

## Обмеження

Типові межі `Limits` становлять 10 000 записів, центральний каталог 16 MiB, 64 GiB сумарно, 32 GiB на запис, коефіцієнт стиснення до 500, 32 MiB на XML, 96 MiB загалом для XML і manifest, до 24 основних annotation. TIFF має окремий бюджет метаданих 32 MiB, до 4096 тегів і мільйона смуг. Один read обмежений 32 MiB, DEFLATE на дескриптор 32 GiB, вихідні samples і маска вікна 1 GiB. Остання межа не враховує всі тимчасові NumPy-буфери. Для великих burst використовуйте невеликі вікна. Кеш має типову квоту 64 GiB та резерв 1 GiB.

Підтримано один корінь `.SAFE`, один том, ZIP64 зі стандартним записом закінчення без додаткового сектора. Багатотомні, саморозпаковувані архіви і нестандартні розширення можуть бути відхилені. На DEFLATE довільний seek і навіть доступ до IFD наприкінці TIFF можуть вимагати тривалої декомпресії. Повне хешування контейнера зберігає вартість читання всього ZIP. Одночасні читачі мають власні дескриптори. Для одного кешу передбачено одного активного записувача.

Залишаються неперевіреними Windows, інсталятор, браузерний сценарій, реальні архіви постачальника, повнорозмірний стек, мережеве отримання POEORB й обробка підготовлених багатосмугових scene-завдань із ZIP. Для scene збережено відповідність SHA-256 підготовлених активів, а політика вибіркового кешу черги стосується маршруту safe_*. Алгоритми та пороги не змінені. `scientific_readiness=NOT_VALIDATED`, `scientific_acceptance=false`.

## Перелік змін

| Файли від кореня репозиторію | Призначення |
| --- | --- |
| `src/isce2_s1/archive_safe_reader.py`, `src/isce2_s1/_zip_index.py` | Нові модулі потоків, індексу, лімітів, перевірок та кешу |
| `src/isce2_s1/safe.py`, `src/isce2_s1/models.py` | Вибір джерела, XML, TIFF, типи Swath і Burst, вікна |
| `src/isce2_s1/pipeline.py`, `src/isce2_s1/stack.py`, `src/isce2_s1/scene.py` | SHA-256 фізичних входів, CRC TIFF, опис джерела в маніфестах |
| `src/insar_monitor/project_sar_inputs.py`, `src/insar_monitor/stack_footprints.py`, `src/insar_monitor/desktop_coverage.py` | Групи ZIP, фактичні канали, контури та master |
| `src/insar_monitor/automatic_inputs.py`, `src/insar_monitor/processing/native_pipeline.py`, `src/insar_monitor/processing/isce2_embedded.py` | Автоматичні орбіти, дати, preflight, прив’язка підготовлених активів |
| `src/insar_monitor/desktop_jobs.py`, `src/insar_monitor/desktop_worker.py` | Прив’язка до проєкту й квитанції ASF, перевірка перед запуском, скасування |
| `src/insar_monitor/desktop_web/processing-workbench.js` | Вибір ZIP, оцінка кешу, явне повне розпакування |
| `tests/test_archive_safe_reader.py`, `tests/test_archive_safe_desktop.py`, `scripts/benchmark_archive_safe.py` | Нові перевірки та вимірювання |
| `TODO.md`, `docs/SUPPORT_EVIDENCE_MATRIX_2026-12-24_UK.md` | Стан підтримки й API |

Переглянуті `src/isce2_s1/storage.py`, `src/insar_monitor/asf_storage.py`, `src/insar_monitor/safe_validation.py` залишено без правок. Перший працює з готовими NPY, другий визначає місце завантаження ASF, третій перевіряє окремий маршрут складання SAFE з burst. Кеш TIFF відділений від них. Власні плагіни, які викликають `Path(swath.annotation)` або `Path(burst.measurement)`, мають перевіряти тип. Для архівного входу використовуйте `open("rb")`, `entry.size`, `source()`, `sha256()`. Коли потрібен фізичний файл джерела, беріть `archive.path`.

## Фактична перевірка

На окремій копії потрібних файлів коміту застосовано код патча та зібрано нативну бібліотеку Linux x86-64. У вибраному наборі **306 пройшли, 0 помилок, 0 пропусків** за 56,35 с. Нових тестів 72, з них 64 для читача та 8 для інтеграції. Виконано 234 наявні регресійні тести. Це цільовий набір із 13 файлів. Перевірки всієї гілки не проводилися.

Python 3.12.16, NumPy 2.3.5, SciPy 1.17.0, tifffile 2026.5.15, h5py 3.15.1, pytest 9.0.2, FastAPI 0.128.2, Shapely 2.1.2, pyproj 3.7.2, Pillow 12.1.1, Node 24.24.0. Для відтворення з кореня репозиторію після встановлення профілів проєкту виконайте такі команди.

```bash
python tools/build_native.py
node --check src/insar_monitor/desktop_web/processing-workbench.js
python -m pytest -q tests/test_safe.py tests/test_stack_footprints.py tests/test_automatic_inputs.py tests/test_project_sar_inputs.py tests/test_native_pipeline.py tests/test_safe_support.py tests/test_desktop_web_contract.py tests/test_desktop_preparation.py tests/test_desktop_coreg.py tests/test_end_to_end.py tests/test_safe_validation_m02.py tests/test_archive_safe_reader.py tests/test_archive_safe_desktop.py --tb=short --junitxml=sar-zip-tests.xml
python scripts/benchmark_archive_safe.py > benchmark.json
```

Перевірено CI16 обох порядків байтів, complex64, TIFF/BigTIFF, багатосмугові вікна, XML і маски, ZIP64 із data descriptor та без нього, розріджений тест зі зміщенням понад 4 GiB, кілька каналів, квоту, пошкодження, заміну джерела, повторне відкриття й скасування. На Linux пройшли Unicode-шляхи та правила імен Windows. У тесті черги на трьох датах зіставлено байти масивів NPY після кореєстрації. На окремих синтетичних запусках збіглися контрольний ряд SBAS для одного пікселя, ідентифікатори та швидкості PS.

## Виміри

Синтетичний CI16 розміром 8 389 266 байтів, 2 burst по 512 × 2048, 16 рядків на смугу. Кожний прохід виконує read_safe, шість вікон по 32 рядки в непослідовному порядку та хешування вихідних samples і масок. Наведено перший прохід та медіану п’яти повторів у тій самій сесії. Кеш ОС не скидали. Перший прохід кешованого DEFLATE створює файл. SHA-256 результату однаковий у всіх проходах.

| Джерело | Перший прохід, мс | Повторний, мс | Пік Python першого проходу, MiB | Запис кешу за перший прохід, байти |
| --- | ---: | ---: | ---: | ---: |
| Каталог | 41,04 | 36,63 | 2,10 | 0 |
| ZIP_STORED | 35,10 | 28,58 | 2,13 | 0 |
| ZIP_DEFLATED, потік | 188,16 | 180,45 | 2,23 | 0 |
| ZIP_DEFLATED, кеш | 115,67 | 29,50 | 3,27 | 8 389 266 |

Під час повторних проходів запису TIFF не було. Пам’ять виміряно через tracemalloc, без повного RSS процесу. Запис відображає логічний розмір файлу кешу без службових блоків файлової системи та підготовки тестових даних. Архівний backend повторно використовує розміщення смуг, тоді як чинний каталог перечитує TIFF-метадані. Ці цифри не прогнозують швидкість реальних 4–8 GiB ZIP, повної перевірки SHA-256 або всього InSAR-конвеєра.

# ISCE2 S1 Embedded - модуль для вашої InSAR-програми

Цей пакет містить робочий код обмеженого Sentinel-1 IW процесора для вбудовування
в `insar-monitor-p04`: Python API, переносне C/C++ ядро, читання SAFE/EOF,
геометрію, TOPS-суміщення, фазові операції, спільну опорну сітку стеку та HDF5.
Пакет створено під Windows x64; Linux використано для виконаних перевірок.

У `prebuilt/windows-x86_64/` є фактично зібрана Windows DLL і звіт перевірки PE.
Її скомпільовано з цього коду через Zig 0.15.2 для `x86_64-windows-gnu`;
запуск на Windows ще не підтверджено. Готовий wheel із цією DLL, якщо
присутній у `dist/`, має ту саму межу перевірки.

**Статус:** вихідний пакет для інтеграції, версія `0.1.0`. Числові й інтеграційні
перевірки описані в `reports/VALIDATION_UK.md`. Факт проходження цих тестів не є
підтвердженням наукової еквівалентності всьому ISCE2. Вихідні manifest-файли
завжди зберігають `scientific_acceptance: false`.

## Що саме перенесено

Вихідний ISCE2 зафіксовано на release 2.6.5, commit
`b7702cfbd571681a133ebc5c3b23a10c78d52706`.

| Частина | Реалізація в пакеті |
| --- | --- |
| Native Hermite-інтерполяція орбіти | Оригінальний `orbitHermite.c` з ISCE2, переносний C ABI, перевірка меж і завантаження DLL із папки пакета. |
| Вибір орбітних векторів | Чотиривекторна схема ISCE2, окрема NumPy-реалізація для числового порівняння. |
| TOPS carrier, deramp/reramp | Перенесена аналітична формула ISCE2, коректні одиниці, індексація й залишковий Doppler. |
| Читання SAFE/EOF | Нова реалізація без GDAL CLI: XML і построкове читання strip TIFF, включно з complex int16. |
| Range-Doppler геометрія | Нова векторизована реалізація: WGS84, DEM, нульовий Doppler, контроль збіжності. |
| Sinc-суміщення | Новий native Lanczos-кернел із Doppler-поправкою, масками і перевірками доступу. |
| ESD | Оцінка поправки з виміряних overlap-спостережень, обмеження неоднозначності, повторне суміщення і перевірка залишку. |
| Стек | Усі дати на одній вибраній опорній сітці; інтерферограми утворюються з цього стеку. |
| Експорт | Потокові `ifgramStack.h5` і `geometryRadar.h5` для кожного опорного burst, перевірка datasets і хешів. |

Карта відповідності оригіналу та відмінностей: `docs/SOURCE_AUDIT.md`.
Це вибіркове портування з новими переносними компонентами. Повний framework
ISCE2, усі сенсори і всі його утиліти сюди не входять.

## Один застосунок для кінцевого користувача

Під час роботи модуль не запускає `bash`, `topsApp.py`, `stackSentinel.py`,
MATLAB, WSL, conda або зовнішню програму обробки. Виклик відбувається всередині
Python-процесу вашого застосунку. NumPy, SciPy, tifffile, h5py, приватний Python
і DLL мають бути включені до його дистрибутива під час збирання застосунку.

CMake, компілятор і pip потрібні на машині розробника/CI для збирання.
Кінцевому користувачеві вони не потрібні. SAFE, орбіти й DEM залишаються вхідними
науковими даними, які надає ваша програма.

`tools/build_windows.ps1` і `.github/workflows/windows.yml` готують Windows
wheel, автономний payload для host, тестове середовище з кирилицею в шляху
та перевірку PyInstaller. `packaging/host.spec` підключається до наявного
`main.py` вашого застосунку. Повний інсталятор GUI збирається в репозиторії host.
Деталі: `docs/WINDOWS_BUILD.md`.

## Python API

```python
from isce2_s1 import process_pair
from isce2_s1.pipeline import PairConfig
from isce2_s1.runtime import CancellationToken

cancel = CancellationToken()

result = process_pair(
    reference_safe=r"D:\InSAR\S1_reference.SAFE",
    secondary_safe=r"D:\InSAR\S1_secondary.SAFE",
    reference_orbit=r"D:\InSAR\reference.EOF",
    secondary_orbit=r"D:\InSAR\secondary.EOF",
    dem=r"D:\InSAR\ellipsoidal_dem.npz",
    output_directory=r"D:\InSAR\runs\pair_001",
    config=PairConfig(
        swath="IW2",
        polarization="VV",
        coregistration="esd",
        backend="native",
        looks=(3, 7),
        tile_rows=16,
        unwrap=False,
    ),
    progress=lambda event: print(event),
    cancelled=cancel,
)
```

`coregistration="esd"` потребує суміжних burst із валідним перекриттям.
Для явно обраного однобурстового workflow передайте `"geometry"`; manifest
зазначить, що ESD не застосовувався. Автоматичного переходу між цими режимами немає.

Опція `backend="native"` вимагає завантаження відповідної DLL/shared library.
`"auto"` допускає NumPy-реалізацію, якщо binary відсутній, і записує фактично
обраний backend. Якщо встановлена бібліотека пошкоджена, це помилка, а не
прихований перехід на іншу реалізацію.

### Стек для SBAS

```python
from isce2_s1 import process_stack
from isce2_s1.pipeline import PairConfig

result = process_stack(
    [
        {"safe": r"D:\InSAR\date1.SAFE", "orbit": r"D:\InSAR\date1.EOF"},
        {"safe": r"D:\InSAR\date2.SAFE", "orbit": r"D:\InSAR\date2.EOF"},
        {"safe": r"D:\InSAR\date3.SAFE", "orbit": r"D:\InSAR\date3.EOF"},
    ],
    dem=r"D:\InSAR\ellipsoidal_dem.npz",
    output_directory=r"D:\InSAR\runs\stack_001",
    reference_date="20250113",  # реальна дата однієї з наведених сцен
    connections=2,
    config=PairConfig(coregistration="esd", backend="native", unwrap=True),
    export_mintpy=True,
)
```

Кожну дату спочатку суміщують з одним master. Потім утворюють пари між датами.
Це зберігає спільну просторову опору для SBAS. Пара, яка не включає master,
отримує різницю його геометричних фаз `g_second - g_first`.

Пакет передає HDF5 до наступного рушія; інверсію часових рядів MintPy або ваш
аналог виконує окремий модуль програми. Класичний StaMPS потребує власного
адаптера його вхідного формату. Coregistered SLC у цьому пакеті збережені реально,
але успішний запуск StaMPS не імітується.

## Вхідні дані

- Розпакований Sentinel-1 IW **SLC SAFE**, однакова платформа, поляризація,
  напрям і relative orbit. GRD, RAW та інші режими відхиляються.
- Сцени мають належати різним absolute orbit. Зрізи одного проходу, включно
  з переходом через північ, не приймаються за окремі епохи.
- EOF можна передати явно; без нього використовується орбіта з annotation,
  і це відображається в результаті. Host-адаптер вимагає орбіти з підготовлених
  перевірених даних.
- DEM у WGS84 із **еліпсоїдальними висотами**. Ортометричні висоти не
  перетворюються автоматично.

NPZ DEM має містити `latitudes`, `longitudes`, `heights` і скалярний рядок
`height_reference="ELLIPSOIDAL_H"`. Географічний GeoTIFF EPSG:4326 також
підтримується з явним описом datum у `<dem.tif>.json`.

ZIP можна підготувати через `safe.stage_safe_zip`. Функція має ліміти розміру
і кількості файлів, перевіряє шляхи та не запускає зовнішній архіватор.
Це окрема явна операція зі staging; вона не виконує мережевих завантажень.

Повна матриця: `docs/SAFE_SUPPORT.md`.

## Вихідні дані й знак

Для пари в `burst_XXXX/full/` зберігаються reference/secondary SLC,
flattened complex IFG, геометрична фаза, маска та геометрія. У `products/`
знаходяться multilooked IFG, coherence, координати, кількість валідних відліків
і, якщо запитано та успішно виконано, unwrapped phase та connected components.

Усі фази - радіани. `reference * conj(secondary)` дає додатну залишкову фазу
для збільшення дальності до пізнішої сцени. `phase_to_los` повертає зміщення
**від супутника як додатне**, у метрах. Це LOS, а не вертикальне зміщення.
HDF5 зберігає знак фази: MintPy сам застосовує свою конвенцію додатного
зміщення до супутника. Докладне виведення є в `docs/SOURCE_AUDIT.md`.

NoData супроводжується маскою. Нульова виміряна фаза або комплексний нуль не
замінюється автоматично на NoData. Connected components мають власні
невизначені цілі цикли; downstream має перевіряти datum і часові замикання.

## Межі підтримки

1. Native sinc використовує Lanczos, а не оригінальну квантовану таблицю ISCE2.
   Геометричний solver також реалізований заново. Потрібне порівняння реальних
   сцен з pinned ISCE2 перед науковим випуском.
2. Є overlap ESD для суміщення кожної дати з master і окрема функція розв'язання
   мережі ESD. Повний автоматичний NESD workflow `topsStack` не відтворено.
3. Результати залишаються по burst і swath. Злиття IW1/IW2/IW3, cross-swath
   phase calibration та повне AOI mosaicking не заявлені.
4. Вбудований unwrap - quality-guided spanning forest. У звичайному режимі він
   відхиляє фазові residues і незамкнені контури навколо прогалин. Це обмежений
   алгоритм для придатних ділянок; SNAPHU/ICU не портовано.
5. Не реалізовані elevation-antenna phase correction для IPF 002.36, фокусування
   raw SAR, визначення shadow/layover і виправлення атмосфери. IPF 002.36
   відхиляється явно.
6. Native Windows execution і real-scene oracle comparison описуються лише
   фактичними звітами. Наявність build scripts або PE DLL сама по собі не є
   проходженням цих перевірок.

## Ресурси та відновлення після помилок

`tile_rows` обмежує робочі плитки. `memory_limit_mb` - бюджет тимчасових
числових масивів, не жорсткий ліміт RSS процесу: ОС окремо керує file-backed
сторінками memmap. Розгортання й FFT-фільтрація мають додаткові явні ліміти.
HDF5 пишеться по одній парі і блоками рядків.

Вихідний каталог має бути новим або порожнім і не перетинатися з вхідними.
За помилки/скасування зберігається manifest `FAILED`/`CANCELLED`; часткові
дані не стають готовим стеком. Успішний `COMPLETED` означає виконання і
структурну перевірку. Автоматичного resume з неповного каталогу немає: host
створює новий run і зберігає попередній для діагностики.

## Збирання і перевірки розробника

```bash
python -m pip install -e ".[dev]"
python tools/build_native.py
python -m pytest -q
python -m isce2_s1 self-test --require-native
```

На Windows використайте `tools/build_windows.ps1`. Для власного host
перенесіть модуль і `integration/isce2_embedded.py`, після чого виконайте
`CODEX_HANDOFF_UK.md`. Рекомендований порядок інтеграції збережено коротким,
із конкретними перевірками після кожного кроку.

### Необов'язковий CLI

```bash
python -m isce2_s1 capabilities
python -m isce2_s1 process examples/pair_request.json --json-lines
python -m isce2_s1 stack examples/stack_request.json --json-lines
```

Шляхи в JSON відносні до самого JSON-файлу. Приклади містять явні шаблонні
шляхи; дані для користувача не генеруються і не підставляються автоматично.

## Ліцензії

`LICENSE`, `NOTICE`, `third_party/ISCE2_LICENSE.txt` і `native/UPSTREAM.md`
зберігають походження та повідомлення upstream. При пакуванні залишайте також
ліцензії Python і runtime-залежностей. Деталі застосування ліцензії до вашого
продукту слід оцінювати за фактичним складом його дистрибутива.

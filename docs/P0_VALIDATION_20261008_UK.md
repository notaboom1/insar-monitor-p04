# P0.3: один справжній CDSE burst SAFE

Дата перевірки: 08.10.2026 (Europe/Kiev). Це локальна перевірка одного явно
обраного продукту після успішного P0.2 metadata gate. Облікові дані вводилися
користувачем локально у прихованому prompt; credentials і токен у звіт не записані.

## Отриманий продукт

- Провайдер: Copernicus Data Space Ecosystem, on-demand Burst API.
- Burst UUID: `35d6ae34-dc97-4b63-ab6d-f62d78f978e3`.
- Каталожна ідентичність: S1B, burst 200142, IW2/VV, ascending,
  relative orbit 94; parent absolute orbit 24970.
- Redirect count: 1; HTTP request count за receipt: 4.
- Передані body bytes / ZIP bytes: 96,639,122.
- ZIP SHA-256: `27cc4f3c6ebf59501f4977a9b750c3f5a6833a12fcf1dea7e1b70855684d7701`.
- ZIP CRC: PASSED під час повного extraction (кожен ZIP member прочитаний до кінця).
- Розпакований SAFE: 152,864,251 bytes.
- Повний каталог receipt: `work/p03-20261008/cdse-single-burst-validation.json`.

## Перевірки

`validate-burst-archive` звірив очікуваний ASF `Scene` з CDSE SAFE. Збіглися
місія S1B, SLC, IW2, VV, absolute orbit 24970, ascending direction та relative
orbit 94. SAFE містить один manifest, одну product annotation, одну measurement
TIFF і calibration/noise annotations. Чотири manifest references перевірено;
manifest checksum elements у цьому продукті відсутні (0 перевірених). Calibration
і noise headers відповідають ідентичності продукту.

TIFF має одну complex-сторінку розміром 24,916 x 1,514, sample format 5,
32 bits per complex sample. Перевірено всі 1,514 strip offsets/byte ranges і
9 вибіркових комплексних I/Q значень у валідованій annotation support: усі
скінченні, усі 9 мають ненульову компоненту. Повний raster не декодовано;
кожен I/Q sample не перевірявся.

## Межі результату

- CDSE download пройшов автентифікацію, один redirect, потокове збереження,
  ZIP magic/size checks та SHA-256. Це не перевірка підпису провайдера.
- Read-only AOI catalogue smoke за одним відомим reference footprint і періодом
  2021-01-01—2021-02-01 повернув 17 bursts: 9 ASCENDING і 8 DESCENDING.
  Це перевіряє, що географічний OData фільтр бачить обидва напрямки; це
  Fairbanks test footprint, не AOI користувача і не перевірка сумісної пари.
  Повні результати: `work/p03-20261008/cdse-aoi-search-live-month.json`.
- Наскрізна CLI-перевірка з `examples/fairbanks_request.json` за тим самим
  місячним інтервалом повернула 6 ASCENDING, 0 DESCENDING. Це узгоджується з
  P0.2 для меншого Fairbanks AOI: алгоритм повертає фактичні доступні напрямки,
  а не вигадує DESC. Результат: `work/p03-20261008/cdse-aoi-search-cli.json`.
- ASF/CDSE cache hit не застосовується: CDSE adapter поки не має локального cache.
- Resume не перевірявся; endpoint у цьому адаптері не використовується з HTTP
  range/validator resume.
- Це структурно валідований один burst, не повний AOI/epoch/stack. Не виконано
  co-registration, interferogram/coherence, ESD або deformation analysis.
- Earthdata/ASF authentication лишається окремим невирішеним шляхом; успіх CDSE
  не доводить, що ASF credential flow працює.

## Перевірки проєкту

Поточний повний тестовий набір після CDSE redirect виправлення: 317 passed,
3 skipped. `scripts/check_project.py` завершився `PASSED` у локальному Python
3.12.14; це offline consistency check, не live чи scientific validation.

# Контракт metadata pipeline і remote subset

## ASF

Використовується документований endpoint `https://api.daac.asf.alaska.edu/services/search/param` з `dataset=SENTINEL-1`, `processingLevel=SLC`, `beamMode=IW`, `start`, `end`, `intersectsWith`, `output=geojson`, `maxResults`. Для одного напряму передається `flightDirection`; для BOTH цей параметр не передається. Для bursts: `dataset=SLC-BURST`, `processingLevel=BURST`, вибрана polarization та relativeOrbit.

Поляризація повних SLC перевіряється локально: вибір VV не відкидає VV+VH. Окремо зберігаються available_polarizations та selected polarization. Повертаються acquisition/stop time, satellite, direction, relative/absolute orbit, type, footprint, size, URL і обережний статус доступності.

ASF REST має обмеження щодо MultiPolygon і внутрішніх кілець. Тому серверний запит використовує охоплювальний прямокутник, а остаточна перевірка виконується за точною геометрією на клієнтському backend. Дотик до межі без площі не є покриттям. Відсоток покриття обчислюється для target та buffered processing AOI.

Немає вигаданого cursor/page API. При досягненні ліміту відповіді часовий інтервал ділиться навпіл, спільні граничні записи дедуплікуються. Вичерпання бюджету запитів, неможливість подальшого поділу або max_products роблять результат неповним і блокують вибір стека. Транспорт має connect/read timeout, retry для transport errors/429/окремих 5xx, byte cap на відповідь та часовий бюджет, який перевіряється перед запитами, повтореннями і між отриманими chunks. Це не OS-level hard cancellation уже заблокованого socket.

## Формування стеків

Ключ: `S1:IW:DIRECTION:RELATIVE_ORBIT:POLARIZATION`. Different tracks ніколи не змішуються. Один acquisition визначається парою satellite + absolute orbit, а не тільки календарною датою. Footprints slices одного acquisition об'єднуються. Альтернативні processing одного slice дедуплікуються детерміновано.

Показуються кількість scenes/acquisitions, неповні дати, leading/trailing gap, max/median temporal gap, span та причини відмови. Після порогової перевірки вибирається кандидат із найбільшою кількістю повних acquisitions, потім із найбільшим span, потім із найменшим max gap. Рівні кандидати розв'язуються за stack_key. Це не coherence/phase quality score.

За відсутності одного напряму повертається `PARTIAL_DIRECTIONS`. Це не придатна dual-geometry геодезична система за замовчуванням. Joint ASC/DESC temporal inversion на цьому етапі немає.

## Subset

Після SLC discovery окремий запит `prepare-subset` виконує реальний burst metadata search тільки для обраних орбіт. Burst прив'язується до catalogued parent SLC та acquisition. Для parent ID використовуються лише дані URL, реально повернутого ASF; fullBurstID не перетворюється на індекс у SAFE. Реальний приклад ASF: fullBurstID `174_372326_IW3`, але burstIndex `5`.

Пропущені acquisitions, недостатнє покриття, невідомий parent, відсутні fullBurstIDs та непослідовні індекси всередині одного parent блокують підготовку. Cross-slice contiguity, ESD overlap, valid samples та phase boundaries потребують annotations/SLC і лишаються `NOT_VALIDATED`. Між swaths не виконується фазове mosaicking.

Практичний спосіб мінімізації завантаження - отримувати bursts, не повні багатогігабайтні SLC. ASF не використовується тут як сервіс довільного polygon crop. План консервативно зберігає union потрібних burst IDs у часі; він не є алгоритмом глобально мінімального набору або ROI-розбиття. Великий reference buffer збільшує обсяг навмисно. Не зменшується приховано вся AOI задля збігу дат.

`estimated_payload` наводить відомі bytes bursts та повних SLC archive metadata і окремо unknown_size_count. Це не точний download size, не peak disk budget і не гарантований відсоток економії. TIFF/SAFE headers, annotations, transfer encoding, copies та scratch не виміряні.

Реальний сторонній CLI підтримує `burst2safe GRANULE_ID... --output-dir DIR`; Earthdata credentials налаштовуються окремо, не надсилаються через UI. Обгортка M0 збережена, для blocked M0.1 subset додано заборону download. У цьому інкременті завантаження не запускалося. Перевірки наявності manifest.safe недостатньо для доказу валідності SAFE, це окремий незакритий пункт.

CDSE офіційно має OData catalogue `.../odata/v1/Bursts` і документований on-demand notebook для extraction за Burst UUID. Реалізований окремий `providers/cdse.py` adapter для явного пошуку та одного авторизованого burst ZIP; автоматичний fallback на повні SLC заборонений.

## CDSE adapter status

The approved CDSE fallback boundary is now implemented in
`src/insar_monitor/providers/cdse.py`. `cdse-search` queries the public Burst
catalogue by time, WGS84 AOI, and optional orbit direction; omitting direction
returns both directions, with bounded OData pagination.
`cdse-download-burst` accepts one catalogue UUID, obtains a local CDSE token
when needed, follows the documented on-demand redirect chain without dropping
Authorization, and writes one bounded ZIP atomically. `validate-burst-archive`
then applies the existing SAFE structural checks against a selected `Scene`.
The adapter does not replace ASF discovery, silently download a complete SLC,
or claim scientific validation.
`cdse-download-orbit-pair` accepts two explicit catalogue UUIDs, checks their
opposite directions and matching swath/polarization, then downloads both with
one local token. Temporal pairing, valid AOI coverage, and InSAR compatibility
remain separate checks.

## Provenance

Кожен робочий HTTP search створює UUID-run: request.json, raw response-*.json, manifest.json, result.json тільки після успіху. Записуються params, UTC time, code hash, dependency versions, parsed settings, SHA256. Точні AOI/URL є в локальному evidence, але не в console logs. Контрольні суми захищають від ненавмисного пошкодження, не є електронним підписом або довіреним timestamp.

Explicit replay перевіряє checksums і повторює той самий обмежений транспорт за записаними відповідями без мережі. Невідповідність параметрів, результату чи кількості використаних відповідей дає помилку. Загалом це відтворення metadata processing, не InSAR processing.

## Первинні джерела, перевірені 07.10.2026

1. ASF Search API: https://docs.asf.alaska.edu/api/keywords/
2. ASF burst2safe: https://github.com/ASFHyP3/burst2safe
3. CDSE SLC Bursts: https://documentation.dataspace.copernicus.eu/APIs/Sentinel-1%20SLC%20Burst.html
4. Першоджерела історичних fixtures: `tests/fixtures/asf/PROVENANCE.json`, pinned commit `0a31fbbe623dac942a99817b90c56f135b9f13b2`.

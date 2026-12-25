# SWEPOS: ESD та розгортання фази — продовження перевірки (2026-12-10)

## Висновок

На чотирьох двоберстових реальних парах SNAP дав пару-специфічні ESD-зсуви. Native-рушій не отримав на жодній парі достатньо узгоджену фазу перекриття: два прогони з однозначним prior завершилися `ESD_INCOHERENT`, один зимовий прогін — так само після звуження інтервалу prior до межі однозначності. Найкраща за загальною когерентністю пара додатково відхилена через неоднозначність; після підвищення native-порогу когерентності вона також завершилася `ESD_INCOHERENT`.

Це не підтверджує ESD на реальних даних і не дає підстав переходити до наукової перевірки PS-InSAR. Фазовий fit не випустив непідтверджених зсувів. Окремий запуск tiled ICU на вже сформованому geometry-only IFG пройшов внутрішні перевірки фазової цілісності, але розгорнув лише невелику, сильно фрагментовану частину сигналу.

## Реальні ESD-пари

Усі SNAP оцінки отримано окремо для відповідної пари: SNAP 13.0.0, Enhanced-Spectral-Diversity, 10 блоків, estimator Average, поріг когерентності 0.3, Linear weights. Native prior має статус діагностичного: розкид блоків не підтверджує його вузьку заявлену півширину.

| Пара | SNAP applied azimuth shift, px | Native перевірка prior | Native результат |
|---|---:|---|---|
| 2024-01-05 → 2024-02-10 | −0.001922 | ±0.020; alias limit 0.026877; 12,801 придатних семплів | `ESD_INCOHERENT`, resultant 0.0078 |
| 2024-02-10 → 2024-03-17 | −0.030127 | ±0.020; alias limit 0.024447; 11,323 придатні семпли | `ESD_INCOHERENT`, resultant 0.0036 |
| 2024-11-24 → 2024-12-30 | +0.003450 | ±0.020 відхилено; alias limit 0.011252. Повтор із ±0.010 пройшов alias-перевірку; clearance 0.001252; 12,149 придатних семплів | `ESD_INCOHERENT`, resultant 0.0133 |
| 2024-08-20 → 2024-10-07 | −0.025140 | При native порозі 0.3 alias limit 0.006892, тому ±0.010 відхилено. При порозі 0.4 alias limit 0.021709; ±0.010 проходить, 6,780 придатних семплів | `ESD_INCOHERENT`, resultant 0.0881 |

Для пари 20.08→07.10 native coherence був найвищим серед дев'яти збережених geometry-only пар: медіана 0.2902, 45.9% валідних семплів мають coherence ≥0.3. Але ESD-узгодженість навіть на ній лишилася нижчою за admission-поріг 0.5. При native coherence 0.4 найкращий resultant на порозі 0.5 був 0.1234 (2,419 семплів), на 0.6 — 0.1750 (742), на 0.7 — 0.2064 (236).

У SNAP оцінки міжблоково розкидалися: 05.01→10.02 — приблизно від −0.334 до +0.309 px; 10.02→17.03 — від −0.229 до +0.262 px; 24.11→30.12 — від −0.156 до +0.271 px. У кращій парі 20.08→07.10 діапазон звузився до −0.076…+0.053 px, середня вага була 0.214, але native fit усе одно відхилено.

`ESD_AMBIGUITY` та `ESD_INCOHERENT` тут є відмовами admission-контролів, а не успішними результатами. Тести `tests/test_esd.py` пройшли: **27 passed, 8 subtests passed**. Це синтетичні числові тести; вони не замінюють реальну фазову валідацію. У вихідному engine-коді конкретний дефект не локалізовано, тому змін до ESD реалізації не внесено.

## Реальний запуск tiled ICU

На збереженому native geometry-only IFG пари 2024-01-05→2024-02-10, одному burst, виконано `icu_tiled` без повторного coregistration. Розмір — 506×3,829 пікселів. Вхід мав 1,621,943 валідних пікселі; поріг coherence ≥0.3 залишив 550,893. ICU зберіг 35,820 пікселів розгорнутими: 6.50% від порогової маски та 2.21% від усіх валідних пікселів.

- 5 tiles; 1,722 gauge-connected components; 9,474 residues; 143,301 branch-cut pixels.
- 98 прийнятих overlap constraints, 6 недостатньо підтриманих component-пар, 0 inconsistent edges.
- Максимальна помилка зібраного сусіднього фазового ребра — 7.15×10⁻⁷ rad; maximum fractional overlap residual — 0.
- Незалежний rewrap-check: медіана та p95 дорівнюють 0 rad, максимум 4.22×10⁻⁷ rad.

Це підтверджує виконання та внутрішню цілісність tiled unwrapping на цьому вході. Низьке покриття, численні компоненти й branch cuts не є науковим проходженням. Вхід geometry-only, ESD вимкнено; це не повний двоберстовий ESD→unwrap прогін.

## Артефакти

- SNAP і native ESD manifests: `E:\project_insar\SWEPOS_2024_10epochs_20261208\validation_runtime\snap_esd_pair_*_20261210` та `E:\project_insar\SWEPOS_2024_10epochs_20261208\B2S\isce2-native-pair-esd-*20261210`.
- Native tiled ICU output і manifest: `work\swepos-real-unwrapping-20240105-20240210-geometry`.
- Реальні десять SAFE залишилися на E:. Під час цього продовження нові Sentinel-1 сцени не завантажувалися.

## Додаткова коротка пара 2024-08-08→2024-08-20

Зібрано та структурно перевірено пару Sentinel-1A DESC, relative orbit 95, IW2/VV, із двома сусідніми burst-ами `095_202603_IW2` і `095_202604_IW2`. Усі 8 вибраних burst-активів були cache hits; мережеве тіло не завантажувалося. Результат local2safe має статус `MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY`.

Побітово-точне порівняння комплексних відліків вихідних burst-ів із зібраними SAFE не виявило розбіжностей: 80,649,786 відліків reference та 80,616,368 secondary, по 0 mismatches. Це перевіряє збереження вхідного сигналу, але не правильність coregistration або наукову якість інтерферограми.

Виправлено Windows/WSL шлях у ASF local2safe worker: нативний Windows процес більше не викликає `wslpath`, а WSL шлях перекладається тільки для POSIX runtime. Цільовий файл тестів пройшов: 6 passed. Після коміту `3a88342` повний suite на поточному checkout пройшов: 2047 passed, 22 skipped, 23 subtests passed за 530.46 s. Це був збій інтеграційного шляху, не помилка Sentinel-1 даних.

SNAP 13.0.0 завершив pair-specific Enhanced-Spectral-Diversity оцінку: загальний азимутальний зсув `+0.034923 px`, range shift `+0.1875 px`. Десять блоків дали діапазон від `−0.056045` до `+0.123164 px`; отже єдиного безпечного prior, що охоплює весь розкид у межах native outer cap `0.1 px`, не отримано. Значення і SHA-256 вхідних доказів збережені в `E:\project_insar\SWEPOS_2024_10epochs_20261208\validation_runtime\p0820-snap-esd-evidence.json`.

Поточний checkout `src/` успішно виконав native geometry-only пару за `2362.58 s` (39 хв 23 с): відповідності burst-ів `(0→0, 1→1)`, обидві геометричні перевибірки й pair products завершились; manifest має `COMPLETED`. Для burst 0/1 full-resolution valid fractions становлять `0.8739` / `0.8432`; на looked grid — `0.8733` / `0.8428`. Median coherence — `0.3103` / `0.3068`, частка валідних пікселів із coherence ≥0.3 — `53.8%` / `52.5%`, із coherence ≥0.5 — `8.5%` / `8.9%`. `terrain_visibility=false`, а coregistration mode — `geometry`, тож це лише geometry/IFG/coherence діагностика. Продукти: `E:\project_insar\SWEPOS_2024_10epochs_20261208\B2S\p0820-native-geometry`; scientific readiness — `NOT_QUALIFIED`, acceptance — `false`.

Окремий native ESD preflight на 72,996 sampled overlap pixels знайшов 17,596 eligible samples, але при `maximum_shift=0.1 px` обчислив alias limit лише `0.0250223 px` і відхилив fit як `ESD_AMBIGUITY`. Діагностичне центрування на SNAP aggregate `+0.034923 px` із залишковою шириною `0.0248 px` також відхилено: після застосування центру alias limit зменшився до `0.0176458 px` (17,616 eligible samples). Ці два розрахунки записані у `p0820-native-esd-outerbound-diagnostic.json` і `p0820-native-esd-centered-diagnostic.json`. Жоден із них не є ESD-продуктом чи acceptance; prior штучно не звужувався.

Для sensitivity check із залишковою шириною `0.0248 px` і SNAP aggregate центром підвищено `minimum_coherence` до `0.4` і `0.5`. При `0.4` alias limit `0.0318228 px` пропустив preflight із 8,825 eligible samples, але robust fit відхилено: `ESD_INCOHERENT`, resultant `0.1402`. При `0.5` лишилось 3,635 eligible samples; fit також відхилено (`ESD_INCOHERENT`, resultant `0.1933`). Звіти: `p0820-native-esd-coh04-diagnostic.json`, `p0820-native-esd-coh05-diagnostic.json`. Отже зміна порогу покращила resultant, але він усе ще значно нижчий від admission threshold `0.5`; повний native ESD→IFG→unwrap для цієї пари не запускався.

Перевірка знака при coherence `0.4` і тій самій ширині дала resultant `0.1410` для нульового shift та `0.1402` для `+0.034923 px`; протилежний центр `−0.034923 px` порушив alias guard (`limit=0.0232782 px`). Окрема sweep-перевірка порогів `0.6` і `0.7` дала `ESD_INCOHERENT` з resultant `0.2643` (1,340 samples) і `0.3339` (426 samples). Це не вказує на помилку знака; навіть суворіший coherence-поріг не досяг native admission `0.5`. Артефакти: `p0820-native-esd-sign-sensitivity.json`, `p0820-native-esd-high-coherence-sensitivity.json`.

Початковий CLI-запуск із `python -m isce2_s1` ішов зі старого встановленого `site-packages`, де `match_bursts` не обмежував пошук часовими межами burst-а, і повернув `BURST_NO_MATCH`. Після явного імпорту поточного `src/` native backend знайшов `(0→0, 1→1)` і завершив geometry-only пару; отже попереднє повідомлення про `BURST_NO_MATCH` не характеризує актуальний checkout.

## Наступний крок

ESD на цій парі залишається неперевіреним: native alias/coherence gates її відхиляють, а geometry-only продукти не замінюють ESD. Наступний крок — знайти іншу короткобазисну пару з вищою фазовою coherence, спершу серед доступних acquisiton dates; потім повторити native ESD→IFG→unwrap, перевірити фазову неперервність і незалежне порівняння. Якщо у збережених даних придатної пари немає, потрібні лише обмежені burst-активи для наступної короткобазисної сцени. До проходження цього ланцюжка переходити до PS-InSAR передчасно.

Наукова готовність лишається `NOT_VALIDATED` / `NOT_QUALIFIED`; scientific acceptance — `false`.


## Продовження: native пара 2024-01-05→2024-01-17 (2026-12-10)

### SAFE-пара та збереження сигналу

Для DESC, relative orbit 95, IW2/VV зібрано два сусідні burst-и `095_202603_IW2` і `095_202604_IW2`. SAFE reference від 05.01 повторно використано, secondary від 17.01 зібрано локально з перевірених ASF burst-активів; повторна збірка працювала без мережі. Обидва SAFE пройшли структурну перевірку, результат пари — `MULTIBURST_PAIR_STRUCTURALLY_VALIDATED_NOT_INSAR_READY`.

Точне порівняння complex I/Q вихідних burst TIFF із відповідними рядками зібраного SAFE: по 81,430,552 комплексних відліків на дату, 0 mismatches на обох датах. Це підтверджує збереження ASF burst-семплів під час складання; це не порівняння з повним parent SLC і не перевірка геодезичної якості.

### Native ESD admission

- За стандартного outer bound ±0.1 px та coherence 0.3 preflight знайшов 13,434 придатні семпли, але alias limit становив лише ±0.01118 px; fit коректно відхилено як `ESD_AMBIGUITY`.
- На coherence 0.4–0.7 alias limit зріс до 0.0241–0.0316 px, однак outer bound ±0.1 лишився неоднозначним на всіх порогах. Кількість придатних семплів скоротилася з 5,180 до 69.
- Окремий sensitivity fit із довільною діагностичною межею ±0.02 px проходив alias gate, але не мав незалежного acquisition-bound prior і не використовувався для продукту. Resultant становив 0.0281, 0.0523, 0.1135 і 0.1384 при coherence 0.4, 0.5, 0.6 і 0.7 відповідно — усі значення нижчі за admission-поріг 0.5; кожен fit відхилено як `ESD_INCOHERENT`.

Отже ESD на цій короткій 12-денній парі не пройшов. Жодного ESD-зсуву до продукту не застосовано, prior не підбирався за результатом. Докази: `NATIVE_ESD_JAN05_JAN17_DIAGNOSTIC_20261210.json`, `NATIVE_ESD_JAN05_JAN17_COHERENCE_SENSITIVITY_20261210.json` і `NATIVE_ESD_JAN05_JAN17_NARROW_BOUND_DIAGNOSTIC_20261210.json`.

### Geometry-only IFG, coherence та tiled ICU

Native `process_pair` на поточному `src/` завершив обидва burst-и за **2,351.48 s (39 хв 11 с)**. Увімкнено geometry coregistration, IFG/coherence і tiled ICU; ESD не застосовано. Engine manifest має `COMPLETED`, 76 output artifacts із SHA-256 (8.916 GiB), але `scientific_readiness=NOT_QUALIFIED` і `scientific_acceptance=false`.

| Метрика | Burst 0 | Burst 1 |
|---|---:|---:|
| Full-resolution valid fraction | 0.8672 | 0.8383 |
| Looked valid fraction | 0.8690 | 0.8401 |
| Median coherence | 0.2731 | 0.2705 |
| Частка валідних пікселів із coherence ≥0.3 | 37.42% | 36.05% |
| Частка валідних пікселів із coherence ≥0.5 | 1.42% | 1.20% |
| ICU output valid pixels | 83,717 | 59,608 |
| Розгорнуто від looked valid | 4.97% | 3.66% |
| Gauge-connected components | 3,011 | 2,318 |
| Residues / branch-cut pixels | 10,990 / 215,803 | 10,046 / 226,166 |

ICU зібрав внутрішні стики: 0 inconsistent edges; максимальна помилка зібраного edge — приблизно 8.34×10⁻⁷ rad. Rewrap-check на виданих unwrapped pixels: медіана 0 rad для обох burst-ів; максимум 4.21×10⁻⁷ rad. Це підтверджує внутрішню числову узгодженість виходу, але низьке покриття та тисячі окремих компонентів не дають наукового проходження й не визначають міжкомпонентні integer-cycle gauges.

Виходи: `E:\project_insar\SWEPOS_2024_10epochs_20261208\B2S\swepos-short-baseline-20240105-20240117-20261210\native-geometry-unwrap-20261210`; manifest — `manifest.json`. Зведення та rewrap-check: `NATIVE_GEOMETRY_UNWRAP_JAN05_JAN17_20261210.json`; події прогресу збережені в `NATIVE_GEOMETRY_UNWRAP_JAN05_JAN17_20261210.events.jsonl`. Перший supplemental summary мав помилку розв’язання відносного шляху; engine manifest підтверджує `COMPLETED`, шлях у summary виправлено, сам рушій не перезапускався.

### Оновлений висновок

На цій додатковій реальній парі технічний geometry→IFG/coherence→ICU ланцюг завершився, і перевірки збереження burst-семплів та внутрішніх ICU стиків пройшли. ESD admission відхилив усі перевірені варіанти, а ICU розгорнув лише 3.66–4.97% валідної маски. Це **не** повна перевірка native ESD→IFG→unwrap і **не** наукова валідація рушія. У коді рушія новий дефект не локалізовано, тому кодових змін або нового коміту за цією перевіркою немає. Scientific readiness лишається `NOT_QUALIFIED`, acceptance — `false`; PS-InSAR/геодезичну згоду цим прогоном не підтверджено.


## Native ESD по решті суміжних пар 10-epoch ряду

Щоб не зупинятися на парі січня, виконано ESD preflight на інших уже зібраних, суміжних epochs у `validation_runtime\iw2-local-assembly`. Використано локальні SAFE та POEORB, `maximum_shift=0.1 px`, coherence 0.3; мережа й нові продукти не використовувалися.

| Пара | Eligible overlap samples | Alias limit, px | Результат outer bound ±0.1 px |
|---|---:|---:|---|
| 2024-03-17→2024-05-04 | 12,663 | 0.02566 | `ESD_AMBIGUITY` |
| 2024-05-04→2024-06-09 | 13,635 | 0.01950 | `ESD_AMBIGUITY` |
| 2024-06-09→2024-07-15 | 13,003 | 0.02660 | `ESD_AMBIGUITY` |
| 2024-07-15→2024-08-20 | 13,726 | 0.01153 | `ESD_AMBIGUITY` |
| 2024-10-07→2024-11-24 | 13,077 | 0.03698 | `ESD_AMBIGUITY` |

Усі п’ять пар мають правильні відповідності двох burst-ів, достатній overlap support і виконуваний ESD preflight; жодна не допускає стандартну ширину ±0.1 px через alias guard. Повторну діагностику 2024-08-20→2024-10-07 не враховано як нову пару — її результат наведено вище. Артефакти: `NATIVE_ESD_REMAINING_ADJACENT_PAIRS_20261210.json` та `NATIVE_ESD_OCT07_NOV24_DIAGNOSTIC_20261210.json`.

Разом з раніше перевіреними 2024-01-05→2024-02-10, 2024-02-10→2024-03-17, 2024-08-20→2024-10-07 і 2024-11-24→2024-12-30 це покриває всі **дев’ять суміжних пар доступного 10-epoch ряду**. Жодна з них не дала прийнятого native ESD-рішення: або широке вікно лишалося неоднозначним, або fit із обмеженим діагностичним prior був фазово неузгодженим. Разом з окремою 12-денною парою 2024-01-05→2024-01-17, наявні реальні дані наразі не дають native ESD pass. Це результат про цю колекцію пар і визначені gate-и, а не доказ дефекту математичної реалізації.

## Поточний статус

Geometry, IFG, coherence та tiled ICU технічно виконуються; на січневій 12-денній парі відтворення комплексних burst-семплів, ICU стики та rewrap-check пройшли. Але ESD ще не пройшов на реальних даних, unwrap-покриття низьке, незалежної перевірки деформації з GNSS/контрольним результатом немає. Тому engine не слід оголошувати повністю науково валідованим: `scientific_readiness=NOT_QUALIFIED`, `scientific_acceptance=false`. Для наступного кроку потрібна пара з однозначною ESD prior, що має незалежне походження, або окреме незалежне референсне порівняння; не варто звужувати prior лише для проходження gate.

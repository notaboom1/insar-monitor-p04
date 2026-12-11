# P0820: SNAP Average repair і preflight

Дата: 11.12.2026. Пара 2024-08-08 → 2024-08-20, IW2/VV. `scientific_acceptance=false`.

## Виконано

- Підтверджено 5 JDWP wire-layout помилок та втрату часткових TCP-пакетів у попередньому capture harness. Новий код читає reply counts/tagged IDs, включає `classID` у `ObjectReference.InvokeMethod`, зберігає часткові пакети й пише checkpoint/event journal відразу після selected call. Метод-вихід обмежений потрібним thread.
- Офлайн-тести з repair-пакета: 18/18 протокольних/checkpoint tests; 8/8 replay tests із явним шляхом до fixture, без skips.
- На реальному встановленому SNAP JAR викликано саме `eu.esa.sar.sentinel1.gpf.SpectralDiversityOp.estimateAzimuthShiftWithAverage(double[], double[], double[])`. CodeSource: `file:/C:/Program%20Files/esa-snap/microwavetbx/modules/eu-esa-microwavetbx-sar-op-sentinel1.jar`; CodeSource SHA-256 і заявлений SHA-256 збігаються: `b8d705e941840d96ef9a9bda798909acbabbc51ac6e51f8229ba888a6684ee2b`.
- Виконано чотири method-only виклики: три контрольні та 2330 збережених sparse SNAP common-support семплів. Усі повернення збіглися з source-faithful Python формулою в межі `1e-10 px`.

| Контроль | N | Java Average, px | Різниця від Python, px |
|---|---:|---:|---:|
| однакова фаза 0.2 rad, ваги 1, separation 2500 Hz, dt 0.002 s | 16 | 0.006366197723675814 | 0 |
| ті самі дані, ваги 0.5 | 16 | 0.012732395447351628 | 0 |
| перший набір + один zero-weight sample | 17 | 0.006764085081405552 | 0 |
| sparse SNAP DD / Linear weights / SNAP separation | 2330 | -0.005952568489871967 | `1.734723475976807e-18` |

Sparse набір має суму raw weights `1065.7972251994975`, 2330 ненульових ваг і normalized resultant `0.06958576493666703`. Перевірка показує, що Average використовує фактичний N, включно з нульовою вагою: для третього контролю denominator менший у `16/17`, тому shift зростає у `17/16`. Це перевірка формули методу, не доказ достатньої якості слабкого сигналу.

Probe працював на Temurin JDK `21.0.13.1+2` (source-file launcher) і завершився за 90-секундним обмеженням. JDK був тимчасово розпакований; його ZIP hash перевірено за відповіддю Adoptium API. JDK/JAR у цей набір не включені. Точні входи, argv, CodeSource, JSON та `PROBE_STAGE` журнали в `method_probe/`.

## Dense block 4: не запускався

Перевірено збережений pre-ESD strip: `snap_esd_overlap_iq_pre_esd_20261211.dim`, **26547 × 648**, subset Y-offset `1230`, з master/slave I/Q bands. Descriptor з доданими metadata має ті самі растр-файли та той самий розмір.

Метадані, перенесені з повнорозмірного продукту, задають 2 bursts, `linesPerBurst=1519`, `samplesPerBurst=26547`, burst IDs 202603/202604, `dt=0.0020555563 s` та 1519-entry first/last-valid-sample arrays на burst. Явних `firstValidLine` / `lastValidLine` масивів у descriptor немає. Для цих координат pinned SNAP source дає overlap 0 мінімальні y `1343` та `1519`; ці координати не перетинають локальний raster `[0,648)`. Це передбачення за metadata, не захоплені runtime rectangles.

`doNotWriteTargetBands` шлях оцінює range offset перед azimuth ESD. За стандартного 512-row window burst-centred range windows — `[503,1015)` і `[2022,2534)`; обидва не повністю підтримані 648-row crop, другий не перетинає його. Доступний full-height продукт `snap_esd_coregistered_two_burst.dim` має **26547 × 3038**, але містить `ESD Measurement`, `Range_Shift_Per_Burst`, `Azimuth_Shift_Per_Burst`; це вже оброблений ESD продукт, не можна підставляти його як pre-ESD.

У доступних каталогах не знайдений відповідний full-height pre-ESD coregistered I/Q продукт для двох burst-ів цієї пари з узгодженими valid-support arrays. Тому GPT повторно не запускався: наявний crop не забезпечує заявлену geometry support. Потрібний саме full-height, two-burst **pre-ESD** I/Q продукт з coordinate-consistent burst metadata. Дані SAFE/orbit/DEM не завантажувалися й геометрія не перебудовувалася.

## Межі висновку

Попередній GPT лог показує початок SpectralDiversity та дві region/image-bounds помилки. Старий harness зберігав arrays/results лише після завершення GPT і не мав durable event journal, тому порожній output після його timeout **не доводить**, чи був Average method entry до timeout. Новий repaired harness має checkpoint-и, але dense test не запускався, бо input geometry preflight не пройшов.

Це фікс validation tooling, не native engine. Dense Java block 4, конкретний SNAP runtime rectangle/call-site, engine-versus-Java fit на exact block inputs і scientific acceptance залишаються невирішеними.

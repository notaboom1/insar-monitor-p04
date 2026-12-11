# P0820: dense SNAP block 4 replay (2026-12-12)

## Статус

Перевірку виконано поверх локального коміту `040737b00cf4a256c056056691ed159d8a96d015`. Режим — `dense_array_replay`; це replay з уже збережених I/Q, а не live capture оператора (`live_operator_capture=false`). `scientific_acceptance=false`.

Повний 23 MB NPZ, replay runner, конфігурація, method-only результати, тести, pinned source snapshot і початковий SNAP block log зібрані в `p0820_dense_block4_replay_20261212.zip` (поруч із каталогом `p0820-validation-20261211`). Компактні JSON-результати також збережені у `diagnostics/dense_block4_20261212/`; NPZ окремо в Git не додається.

## Наявний crop і фізичне покриття

Crop `26547×648`, global Y offset `1230`, покриває global `[1230,1878)`. Його граф містить Back-Geocoding і spatial subset до ESD; ESD-вузла немає. Чотири реальні смуги мають повні ці розміри: master I/Q — signed int16 big-endian, secondary I/Q — float32 big-endian; BSQ, scale 1, offset 0. Усі потрібні рядки/відліки входять до crop. Dense replay не виконував sparse-grid bilinear пересемплювання.

Попереднє номінальне значення 176 виходить як `1519 − 1342.000372`. SNAP source натомість віднімає час останнього рядка першого burst від часу першого рядка другого: `(1519−1) − 1342.000372 = 175.999628` лінії, після чого Java `(int)` відкидає дробову частину й дає 175. Це пояснює 176 → 175 без підбору рядкового зміщення.

Pinned source `6387edc05608223129712f67e1eb2bd18ba8c34c` обчислює цю геометрію так:

- overlap rectangle: x `[1542,25796)` (width 24254), raw overlap 175 ліній за Java truncation;
- після вилучення 24/26 invalid lines висота overlap 125;
- top global y `[1370,1495)`, crop-local `[140,265)`;
- bottom global y `[1545,1670)`, crop-local `[315,440)`;
- десять блоків мають ширину `floor(24254/10)=2425`; чотири trailing range-відліки `[25792,25796)` не належать жодному блоку;
- zero-based block 4 (п'ятий у журналі) має x `[11242,13667)`, отже `N=2425×125=303125`.

Точна відповідність `global → crop-local` збережена у manifest та NPZ. Усі три маски для вибраних прямокутників мають 303125 підтриманих пікселів.

## Coherence, ваги й спектральна сітка

Replay повторює pinned SNAP логіку: coherence window `5×5`, краї обрізаються по межі блока, I/Q і cross-products/powers рахуються у float32, віконні суми накопичуються у double. NoData окремо не пропускається; нульова потужність дає gamma 0. Відбір строгий `gamma > 0.3`; вага — raw Linear gamma або 0, без нормалізації.

Для N=303125 отримано 146282 нульові та 156843 додатні ваги; сума raw weights `69965.75186302833`. Resultant на нульовій поправці `0.04566486333482808`; DD phase `-0.28182611625321263 rad`.

SNAP pinned source бере FM annotation за burst index 0, orbit velocity у midpoint часу продукту, і спектральні range індекси `[9700,12125)`. У цьому джерельному шляху `chopSpectralSeparation` не додає x-origin overlap rectangle: для фізичних I/Q x `[11242,13667)` різниця індексів дорівнює `-1542`. Цю семантику збережено для точного replay, не виправлено мовчки. Підтверджене SNAP `OrbitStateVectors` midpoint speed — `7586.392504926209 m/s`; `dt=0.0020555563 s`; signed reference sensitivity приблизно `[-52.10208354,-51.85999205] rad/pixel`.

`OverlapUtils.java`, `Sentinel1Utils.java` та `SpectralDiversityOp.java` зафіксовані з pinned source snapshot. SNAP 13.0.0 installed Average method викликано окремо з JAR, чий фактичний CodeSource і SHA-256 перевірені: `b8d705e941840d96ef9a9bda798909acbabbc51ac6e51f8229ba888a6684ee2b`. Це не доводить криптографічний зв'язок встановленого JAR із pinned source; full live operator не запускався.

## Dense input та оцінювачі

NPZ має SHA-256 `93e5cdfb3e772d64e850a1e6edc183bd8a198cf1fcfca34c23d17aa4185bfca6`. Він містить чотири top/bottom I/Q масиви, IFG і complex double difference, фазу, 5×5 coherence, raw Linear ваги, спектральну separation, global/crop-local координати, часи та маски.

Python scalar row-major replay з повним N повернув `-0.023487732664687434 px`; встановлений Java Average — `-0.023487732664687438 px`. Різниця `3.47e-18 px`, у межах допуску `1e-10`. Це підтверджує метод на однакових експортованих масивах.

Історичний block 4 у журналі — `-0.023338 px`; різниця з replay `-0.0001497326646874 px`. Ідентичність історичних входів не доведена: журнал не містить fingerprints входів, прямокутників, N, ваг чи spectral-separation. Тому відмінність ще не локалізована як дефект; перша невідома — чи були в історичному запуску ті самі входи/конфігурація.

Native `isce2_s1.esd.estimate_esd` отримав ту саму фазу та фіксовані raw weights через `coherence=sqrt(weight)` (API внутрішньо зводить їх у квадрат); нульові ваги не впливають. Для цього estimator-only порівняння використано reference-assisted SNAP `k`, а не native finite-difference sensitivity. Adapter передав `minimum_coherence=0`, щоб зберегти зовнішньо зафіксовані SNAP raw weights; це не додало жодного семпла: для кожного позитивного raw weight `gamma>0.3`, отже передане `sqrt(weight)>sqrt(0.3)≈0.548`, а нулі залишилися нулями. Preregistered пошуковий інтервал не змінювався. Huber відхилив block із `ESD_INCOHERENT: Residual resultant is only 0.0457`. Це слабкий блок, не позитивний контроль; Huber/ambiguity gates не послаблювалися.

Engine fix не робився: відтворюваного дефекту native рушія цей результат не показує. Зіставлення Java/Python доводить узгодженість Average на dense масивах; воно не доводить тотожність історичного replay чи правильність native geometry/resampling.

## Походження full-height продукту

Збережені sidecar graph і DIMAP descriptor описують продукт, сформований через Split IW2/VV, Apply Orbit, Back-Geocoding (BISINC 5-point, DEM bilinear), ESD Average/10 blocks/threshold 0.3/Linear та WriteESD. Descriptor має `doNotWriteTargetBands=false`; sidecar не записує цей default параметр явно. Але чотири I/Q band href у `.data` відсутні — лишилися лише tie-point grids/vector data. Отже граф був налаштований запустити ESD, проте чи застосувалися shifts до фактичних I/Q raster, перевірити неможливо. Продукт не перейменовано на pre-ESD.

## Наступний точний крок

Побудувати native Back-Geocoding I/Q рівно для IW2/VV та тих самих двох фізичних burst-ів, зберегти безпосередньо після Back-Geocoding і до ESD/deburst/multilook/subset. Перевірити actual raster bounds і перетворення координат, тоді витягнути top y `[1370,1495)`, bottom y `[1545,1670)`, x `[11242,13667)` без підгонки offset за resultant. Порівняти native/SNAP complex I/Q на однакових пікселях та інтерполяційній підтримці першими; окремо зафіксувати native finite-difference `k`. Лише якщо ці значення узгоджені, запускати Huber з незмінними fixed raw weights. Якщо resultant лишається слабким, вибрати наперед визначений сильніший SNAP-confirmed ROI; не змінювати ambiguity/Huber gates.

## Перевірки та Git

Точкові `py_compile` пройшли для exporter, method probe і Huber runner. Два нові focused unit tests пройшли: повний N/нульові raw weights і dense-only режим без повторного sparse fixture. Чотирьохнабірну installed-JAR Average перевірку не повторювали.

Checkout до інтеграції був на branch `codex/fix-asf-extraction-path-errors`, HEAD `040737b...`, ahead 2; існували зміни `docs/REVIEW_PROGRESS.md`, `reports/swepos-native-diagnostics-20261210/`, `reports/swepos-real-data-20261209/`, `validation_data/`. Їх треба зберегти без змін. Нові P0820 файли/тести інтегруються окремо; пушити нічого не потрібно.

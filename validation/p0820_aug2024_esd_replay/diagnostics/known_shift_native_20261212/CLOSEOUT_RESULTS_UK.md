# P0820 closeout і наступний етап

Дата: 12.12.2026. `scientific_acceptance=false`.

## Block 4: негативний контроль

Виправлений installed-SNAP Average replay дає `−0.0233383027397 px`, що збігається з історичним `−0.023338 px` після округлення до шести знаків. Corrected resultant близько `0.04594949`; production Huber відхиляє цей блок. Для збереженої лінійної native-k моделі на незміненому prior `±0.022 px` верхні межі resultant — `0.11271757` для native і `0.11286098` для SNAP. Це нижче production gate `0.5`; послаблення ambiguity gate саме по собі нічого не виправить. Java Average, JDWP та стару повну geometry-обробку не повторювали.

## Виправлення інтерпретації попереднього звіту

- Із `16,975` native-rejected точок `193` мають SNAP exact-zero; `322` — кількість на всій сітці, з них `129` у native common support.
- Значення signed phase median `≈0.0023/0.0061 rad` — це не median absolute phase error. На ненульовій спільній підтримці median absolute phase differences дорівнюють `0.0648163/0.0655942 rad`; p95 — близько `0.358 rad`.
- `27.92 m` отримано тією самою native geometry з використаними orbit/DEM; це не незалежна геодезична відстань.
- Історичний SNAP estimator використовував top-only `5×5` coherence та raw linear weights. Пізніший comparison використав спільну `3×3` coherence й squared weights; різницю результатів не можна приписувати лише геометрії.

## Контроль відомого зсуву через native resampling

Перед запуском зафіксовано нуль та обидва знаки `±0.002`, `±0.005`, `±0.01 px`; prior half-width `0.012 px`; max correction error та post-resampling residual — `0.001 px`; min coherence `0.3`, min support `32`, production resultant `0.5`. Truth задавався наперед незалежною аналітичною TOPS-фазою та координатним зсувом. Контроль виконав source SLC → **native** `resample_tops` → overlap IFG/DD → FD sensitivity при `ε=0.002` і `ε/2=0.001` → production `estimate_esd` → повторний native resampling із поправкою → повторне вимірювання залишку.

| Внесений sampling offset | Очікувана total correction | Отримана поправка | Помилка | Resultant | N | Ambiguity limit | Residual після resampling | Результат |
|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| 0 | 0 | `−2.34e−20` | `2.34e−20` | 1.000000 | 2,688 | 0.410543 px | `−2.34e−20` | PASS |
| −0.002 | +0.002 | +0.001999977790 | `2.22e−8` | 1.000000 | 2,688 | 0.410543 px | `+2.25e−8` | PASS |
| +0.002 | −0.002 | −0.001999977818 | `2.22e−8` | 1.000000 | 2,688 | 0.410543 px | `−2.24e−8` | PASS |
| −0.005 | +0.005 | +0.005000230649 | `2.31e−7` | 1.000000 | 2,688 | 0.410578 px | `−2.31e−7` | PASS |
| +0.005 | −0.005 | −0.005000230561 | `2.31e−7` | 1.000000 | 2,688 | 0.410578 px | `+2.31e−7` | PASS |
| −0.010 | +0.010 | +0.009999889402 | `1.11e−7` | 1.000000 | 2,688 | 0.410543 px | `+1.11e−7` | PASS |
| +0.010 | −0.010 | −0.009999889444 | `1.11e−7` | 1.000000 | 2,688 | 0.410543 px | `−1.11e−7` | PASS |

Усі сім випадків проходять sign, prior/ambiguity, support, resultant і error gates. Найбільша помилка поправки — `2.31e−7 px`; найбільший residual після реального повторного resampling — `2.31e−7 px`. FD-чутливість збігається з незалежною аналітичною похідною з max error `0.002821 rad/px`; різниця між `ε` та `ε/2` не більша за `0.009619 rad/px`, нижче preregistered `0.02`. Нульові source-стовпці відкидаються coherence/IFG support; near-zero samples залишені у входах і проходять production маскування там, де мають вимірювану фазу.

Це підтверджує алгоритмічний ланцюжок на синтетичному відомому сигналі, але не геометрію або наукову точність на сцені. Вихідні arrays, JSON з усіма masks/support та fingerprints — у `evidence/known_shift_native_resampling_*`; preregistration і replay — у `replay/`.

### Runtime provenance

Примусово завантажено checkout modules із `src/` (не stale `.venv312/site-packages`): `coregistration.py` SHA-256 `4c22f67f…`, `geometry.py` `6d2d4b75…`, `esd.py` `2b6f6d51…`, `phase.py` `ddb34083…`, `filtering.py` `ca15599e…`, `_native.py` `a0826cd4…`. Native DLL `isce2_s1_native.dll` SHA-256 `69f6a7f6…`, backend `isce2-s1-native/0.3.0;abi=1`. Повні hashes, resolved paths, Python/NumPy та checkout state до run записані в JSON.

Наявний integration test `tests/test_phase_filtering.py::test_tops_resampling_carrier_and_high_doppler` пройшов `1/1`; він перевіряє TOPS resampling через Python reference backend. Відомий-зсувний replay окремо виконав той самий `resample_tops` API з обов’язковим native backend. Engine source fix не робився: дефект не відтворено.

## Реальний контроль: DATA_BLOCKED

До нового fit наперед зафіксовано S1A `2024-08-08 → 2024-08-20`, IW2/VV, bursts 0/1, та фізичні блоки за незалежними annotation UTC. Збережені SAFE, POEORB і DEM наявні; усі SHA/size із попереднього run manifest збігаються. SNAP pre-ESD strip має `26,547` range samples × `648` lines; усі чотири оригінальні I/Q bands прочитані без зміни.

Часовий розрахунок без resultant дає top row 1370 → bottom burst-local `27.999783319`, тобто `[28,153)`. Crop rows: top `[140,265)`, bottom `[317,442)`. Range overlap `[1542,25796)`, десять блоків шириною 2,425; чотири кінцеві відліки залишаються поза блоками. Цей фізичний bottom row зафіксований до скринінгу.

Пререгістрований пул — блоки `1,2,3,5,6,7,8,9`: історичний block 0 був викидом, а block 4 уже закритий як негативний контроль. SNAP-only replay використав 5×5 top coherence, strict `γ>0.3`, raw linear weights, physical range sensitivity і спільну фізичну підтримку. Жодного native fit чи geometry run після вибору не було.

| SNAP-блок | Range x | Shift максимуму у `±0.022 px` | Max resultant | Придатних точок | Tile MAD | Рішення |
|---:|---:|---:|---:|---:|---:|:---:|
| 9 | `[23367,25792)` | `−0.022000` (межа prior) | 0.132662 | 166,926 | 0.001682 px | FAIL |
| 5 | `[13667,16092)` | `−0.022000` (межа prior) | 0.116508 | 186,505 | 0.002552 px | FAIL |
| 8 | `[20942,23367)` | `+0.022000` (межа prior) | 0.102538 | 176,010 | 0.002645 px | FAIL |

У всіх восьми preregistered блоках resultant нижчий `0.133`, проти чинного native gate `0.5`; maximum з’являється на межі prior. Підтримка достатня за кількістю, а tile scatter малий, але це не створює узгодженої фазової моделі. Немає реального позитивного контролю в цій парі за зафіксованими координатами, тому native fit не запускався. Статус `DATA_BLOCKED` означає відсутність придатної незалежної позитивної фази, а не відсутність SAFE/orbit/DEM.

### Що потрібно для наступного позитивного контролю

Наступний наперед обраний кандидат із вже наявної 10-epoch колекції — S1A `2024-08-20 → 2024-10-07`, IW2/VV. У наявному geometry-stage comparison ця пара має найвище значення кореляції SNAP/native coherence серед дев’яти сусідніх пар (`r=0.757`), але вона **не є позитивною**: збережений native ESD diagnostic раніше дав `ESD_INCOHERENT`, resultant `0.0881`. Перед будь-яким native fit спочатку потрібен незалежний SNAP pre-ESD overlap для двох burst-ів: повні I/Q, explicit secondary interpolation-validity masks, точні time/range mapping, десять block estimates/resultants та оцінка spatial/block uncertainty. ROI буде зафіксовано лише за цими незалежними виходами, до native fit.

Для нинішнього P0820 dataset обмеження provenance лишається: встановлений SNAP JAR не має криптографічного зв’язку з pinned source; pre-ESD crop не має окремо збереженої secondary interpolation-validity mask. Жодного коду рушія не змінено, пороги не знижено, `scientific_acceptance` лишається `false`.

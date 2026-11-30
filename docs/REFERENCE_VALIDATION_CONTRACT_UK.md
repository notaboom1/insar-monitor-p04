# Контракт перевірки опорної мережі

Модуль: `src/insar_monitor/geodesy/reference_validation.py`.
Архітектурна основа: `ARCHITECTURE_APPROVED_UK.md`, E2-E4.

Модуль виконує числові перевірки переданих спостережень. Він не обирає reference,
не отримує SAR/GNSS дані, не оцінює невідомі коваріації і не надає наукового
допуску всьому продукту. Значення `IMPLEMENTED=True` означає наявність описаних
функцій; інтеграція на реальних даних потребує окремих доказів.

## 1. Спільний контракт

Усі наукові пороги передає виклик через незмінний об'єкт policy. Типові значення
точності в модулі відсутні. Policy має ідентифікатор і час попереднього визначення;
цей час не може бути пізнішим за `validation_opened_at_utc`. Справжність дат та
незмінність policy до відкриття контрольних даних має підтверджувати orchestration
через збережені артефакти та їхні hashes. Самої заяви виклику недостатньо.

Область висновку `scope` містить:

| Поле | Значення |
|---|---|
| `reference_version` | Незмінний ідентифікатор версії reference |
| `observable` | Вимірювана скалярна величина, наприклад LOS displacement |
| `units` | Лише `m` |
| `positive_direction` | Явне визначення знака |
| `datum` | Спільний фізичний або computational datum |
| `spatial_support_id` | Просторова підтримка оцінюваної reference |
| `temporal_contrast` | Визначення часової різниці |
| `reference_epoch_utc` | Явний часовий момент із timezone |

Матриці covariance є повними: кореляції не замінюються діагоналлю. Відсутня,
нескінченна, несиметрична або невизначена covariance блокує розрахунок.
Позитивно напіввизначені матриці допускаються із явною перевіркою їхнього рангу
та нульового простору. Нульова covariance означає точне обмеження, а не unknown.

Кожен звіт повертає `scientific_decision`, `reason_codes` і точний `scope`.
Можливі рішення: `PASS`, `FAIL`, `INCONCLUSIVE`, `BLOCKED`.
Глобальні поля завжди зберігають `scientific_readiness=NOT_VALIDATED` і
`product_promotion=False`.

## 2. `reference_sensitivity`

Вхідна матриця: `displacement_m[point, epoch]` у початковому спільному datum.
Потрібні впорядковані point IDs, physical cluster IDs, epoch IDs, додатні ваги,
фіксований `membership_sha256`, covariance опорного ряду та опис її охоплення.

Hash створює `reference_membership_hash(point_ids, physical_cluster_ids, weights)`.
Його потрібно зафіксувати разом із версією reference **до** валідації. Зміна
учасника, його фізичного кластера, порядку або ваги відхиляється як
`MEMBERSHIP_CHANGED`. Функція не змінює передані масиви. Пропуски не спричиняють
прихованої заміни складу мережі: неповний ряд повертає `BLOCKED`.

Оцінювання використовує наявні `capped_weights` і `weighted_median` з
`reference.py`. Основні ваги однакові для всіх epochs. Окремо обчислюються:

- leave-one-point-out для кожної точки;
- leave-one-physical-cluster-out для кожного фізичного кластера;
- різниці з явно переданими альтернативними reference regions.

Для deletion-діагностики ваги перераховуються лише для явно позначеного
експерименту. Основний ряд та його версія залишаються незмінними. Застосовуються
той самий cap і мінімальні вимоги до кількості точок/кластерів. Якщо після
вилучення бракує підтримки, результат цього експерименту `INCONCLUSIVE`;
програма не послаблює policy для одержання числа.

`heldout_epoch_ids` мають належати переданим epochs та не перетинатися із
`selection_epoch_ids` чи `fitting_epoch_ids`. Це лише захист від явного витоку
інформації. Внутрішня temporal перевірка залишається внутрішньою: спільний рух
всіх reflectors може пройти її без жодної зміни.

Альтернатива містить `id`, власний `scope`, той самий порядок `epoch_ids`,
`reference_m`, `difference_covariance_m2` та явне
`values_in_original_common_datum=True`. Її просторова підтримка і версія можуть
відрізнятися. Observable, одиниці, знак, datum і часовий контраст мають збігатися.
Перевіряється **R_A(t) - R_B(t) до окремого обнулення кожного ряду**.
Covariance цієї різниці вже повинна включати спільні компоненти та
cross-covariance; програма не припускає незалежність альтернатив.

`ReferenceSensitivityPolicy` задає мінімальні points/clusters/held-out epochs,
cap, максимальні зміни при вилученні точки/кластера, допустиму різницю альтернатив,
максимальну standard uncertainty reference, multiplier інтервалу і необхідність
альтернатив. Верхні межі для альтернатив маргінальні; одночасне статистичне
покриття всіх epochs не заявляється. Deletion-різниці є діагностикою чутливості,
а не оціненою похибкою нового складу мережі.

Навіть `PASS` завжди має `datum_status=INTERNAL_CONSENSUS_ONLY` і
`external_stability_verified=False`.

Обчислювальні обмеження: до 200 точок, до 32 альтернатив; щільні covariance
обмежені спільним контрактом `_validation.py`. Це межі витрат, а не критерії
наукової точності.

## 3. `validate_external_reference`

Порівнюються переданий reference estimate і **незалежні оцінки фізичного руху
тієї самої просторової підтримки**. Обидва ряди вже мають бути приведені до
однакових observable, знака, одиниць, часової різниці та datum. Collocation,
перетворення ENU у LOS та формування contrast виконуються до цього виклику.

Обов'язкові два різні види uncertainty:

1. `total_residual_covariance_m2` для різниці estimate мінус external movement,
   з усіма потрібними reference, atmospheric, temporal і cross terms.
2. `reference_movement_covariance_m2` для зовнішньої оцінки фізичного руху
   reference. Її не можна отримати просто з першої матриці.

Кожне контрольне спостереження має унікальний ID, physical control cluster ID
і фактичний UTC epoch. `validation_lineage_ids` для кожного рядка містить повний
список первинних observation IDs; для незмодельованого спостереження це його
власний ID. Порожній lineage відхиляється. Validation IDs та їхній первинний
lineage не можуть перетинатися з `selection_observation_ids` чи
`fitting_observation_ids`, які також мають містити повний первинний lineage.
Physical control clusters не можуть входити до `selection_physical_cluster_ids`
або `fitting_physical_cluster_ids`. Перейменування derived observation чи вибір
іншої дати на тій самій training станції не обходить перевірку незалежності.
Потрібна роль `independent_validation`; `internal_screening` відхиляється.
Фізичний cluster ID відділяє кількість точок/epochs від кількості незалежних
споруд або контрольних станцій. Правдивість цих ID перевіряє upstream provenance.

`ExternalReferencePolicy` задає мінімальну кількість спостережень, фізичних
кластерів і ранг covariance, максимальні GLS bias/RMSE/рух reference,
standard uncertainty фізичного руху (`max_reference_std_m`) і кожного residual
(`max_residual_std_m`), мінімальний chi-square p-value та multiplier інтервалу.
Останній поріг обов'язковий: мала uncertainty середнього bias може приховувати
велику uncertainty окремих спостережень за негативної кореляції.

Перевіряються **обидві** умови: узгодженість із controls і рух reference в межах
заявленого допуску. Нульові residuals між двома однаково рухомими рядами не є
доказом нерухомості. У цьому випадку `REFERENCE_MOVEMENT_EXCEEDED` дає `FAIL`.
Малий residual з надто великою uncertainty дає `INCONCLUSIVE`.

Scoped `PASS` означає, що заявлені допуски виконано на цих controls/epochs/support
за переданою моделлю uncertainty. Він повертає `datum_status=EXTERNALLY_TIED` і
`external_stability_verified=True` тільки в цій області застосування. Це не
доказ нерухомості для інших epochs, будівель чи довільної accuracy claim.

## 4. `residual_statistics`

Допоміжна функція приймає вектор residuals і повну covariance в тих самих
одиницях. Повертає arithmetic mean, GLS bias та його standard uncertainty, RMSE,
max absolute residual, generalized chi-square, rank, degrees of freedom, p-value
та діагностику нульового простору.

Для невиродженої covariance C:

`GLS bias = (1^T C^-1 r) / (1^T C^-1 1)`.

Це лише діагностична оцінка. Вона **не віднімається** з residuals. Перевірка
залишається `Q = r^T C^-1 r`, а degrees of freedom дорівнюють rank(C), оскільки
на validation observations не підганяються параметри.

Chi-square p-value припускає Gaussian residuals із відомою повною covariance,
визначеною незалежно від цих residuals. Covariance, підігнана за тим самим
validation набором, не відповідає цій моделі; відповідний p-value не є доказом
незалежної валідації.

Для виродженої covariance окремо перевіряється компонента r у null(C).
Ненульова компонента суперечить заявленій нульовій variance: результат має
`covariance_consistent=False`, `generalized_chi_square=None`, p-value 0.
Псевдообернена матриця не приховує таку суперечність. Нульова covariance і точний
нуль дають rank 0; мінімальний потрібний ранг визначає зовнішня policy.

GLS bias за точних covariance constraints обчислюється з цих constraints,
коли вони однозначно визначають константу. Якщо спільна константа не узгоджується
з exact constraints, bias та його uncertainty повертаються як `None`.

Переповнення або нестійка арифметика відхиляється через `NUMERICAL_RANGE`.
Успішний результат містить лише скінченні JSON-сумісні числа, bool або явний null.
SciPy chi-square завантажується лише під час виклику статистичної перевірки.

## 5. Перевірки та залишені межі

`tests/test_reference_validation_scientific.py` містить незалежно задані
аналітичні числа, correlated/singular covariance, нульову variance, спільний
drift, кластерну залежність, alternative offsets, витік hold-out, незмінність
масивів, missing covariance і надмірну uncertainty. Усі ці входи синтетичні.

Реальний acceptance потребує immutable control artifacts, перевірених
collocation/дат/CRS, фізичних cluster IDs, достовірної covariance і відтворюваного
зв'язку з native LOS. Поточні unit tests не закривають цей gate.

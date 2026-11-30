# Контракт datum і суміщення ASC/DESC

Реалізовано обмежене числове ядро в `geodesy/datum.py` і
`geodesy/collocation.py` відповідно до розділів E/F погодженої архітектури.
`IMPLEMENTED=True` стосується наведених функцій. Native integration,
фізична відповідність точок і точність реального продукту потребують окремих
доказів. Числові результати завжди мають `scientific_readiness=NOT_VALIDATED`.

## Datum: повна covariance і нова версія

`linear_reference(values, joint_covariance, transform, *, source_id,
observation_ids, output_ids, frame_id, coordinate_epoch_utc, reference_id, quantity, units,
covariance_scope, reference_description, epoch=None, interval=None,
temporal_model_id=None)` обчислює:

```
y = A x
C_y = A C_x A.T
```

`values` є одновимірним вектором, `joint_covariance` містить **усі**
внутрішні та перехресні коваріації. Кожний рядок `transform=A` є контрастом
із сумою коефіцієнтів нуль. Чотиричленний просторово-часовий контраст
задається одним таким рядком у явно зазначеному порядку observation IDs.
Відсутня covariance не замінюється нулями; невідомі cross terms мають бути
вирішені до цього виклику. Формальна covariance не включає невідомі ефекти
автоматично, тому `covariance_scope` обов'язковий.

Підтримуються `quantity=LOS`/`LOS_DISPLACEMENT`, `units=m`, з точною epoch
або displacement interval; для `LOS_VELOCITY` потрібні `m/year`, common
interval і `temporal_model_id`. Вхідні timestamps мають містити timezone.
`coordinate_epoch_utc` є обов'язковою епохою координат frame, окремою від
дати вимірювання; вона нормалізується до UTC й зберігається у версії product.
Frame conversion, epoch propagation, interpolation і sign conversion не виконуються.

`reference_timeseries(values_m[P,T], joint_covariance_m2[PT,PT], *, point_ids,
epochs, reference_weights, reference_epoch, source_id, frame_id, coordinate_epoch_utc, reference_id,
covariance_scope)` формує `A = S kron T`, де:

```
S = I - 1 w.T
T = I - 1 e_reference.T
```

Порядок flattened array: спочатку всі epochs першої точки, потім другої.
Output `values` лишається 1D; `time_context.array_shape` дозволяє відновити
форму `[P,T]`. Ваги невід'ємні, сумуються до 1 і незмінні між epochs.
Reference epoch має бути фактичною точною epoch. NaN, пропуски й прихована
зміна membership відхиляються. Це задане лінійне перетворення, не заміна
robust reference selector у `reference.py`.

Обидві функції повертають frozen `DatumProduct` з read-only копіями
`.values`, `.covariance`, `.transform`, content-derived `.version_id`
та `.to_dict()`. Raw arrays не переписуються. Результат має
`INTERNAL_CONSENSUS_ONLY`, навіть коли re-reference зробив усі значення
нульовими. Додавання спільного руху `c(t)` не змінює внутрішні різниці.

## Прив'язка до зовнішнього datum

`tie_external_offset(product, external_values, *, control_indices, control_ids,
control_roles, control_source_ids, association_evidence_ids, joint_covariance,
external_reference_id, protocol_id, independence_statement, control_frame_id,
control_coordinate_epoch_utc, control_quantity, control_units, control_time_context)` оцінює один additive
offset через GLS. `joint_covariance` має порядок `[product, external]` і
містить covariance product, external controls та їхні cross terms.

Для selector `S`, різниць `delta=g-Sx` та повної спільної covariance `J`:

```
D = [-S, I]
C_delta = D J D.T
w = solve(C_delta, 1) / (1.T solve(C_delta, 1))
offset = w.T delta
B = [I, 0] + 1 w.T D
y = B [x,g]
C_y = B J B.T
```

Source IDs і measurement IDs controls мають бути відмінними від SAR
observations. Допускається лише роль `ESTIMATION`; `VALIDATION` не може
визначати datum. Для кожного control потрібен physical association evidence
ID. Frame, coordinate epoch, quantity, units і time context мають точно
відповідати product. Coordinate epoch порівнюється як UTC instant; різні
епохи в однойменному frame не є сумісними автоматично.
Відома статистична залежність errors допускається через повну covariance;
`independence_statement` описує незалежне походження спостережень, не вимагає
вигаданих нульових cross terms.

Новий `EXTERNALLY_TIED` product зберігає fit IDs, weights, offset variance,
residuals до/після fit, protocol і parent version. Він не доводить фізичну
нерухомість або незалежну валідацію. Оригінальні evidence IDs є посиланнями
на перевірені caller-ом документи; ця числова функція не автентифікує survey.
Незалежний validator повинен відокремити fitted controls від holdout.

Один offset допускається для одного exact-epoch/displacement-interval або
velocity-interval observable. Для цілого `OBSERVED_EPOCHS` timeseries він
заборонений: один scalar не відновлює невідомий окремий `c(t)` кожної epoch.

Dense covariance обмежена 512 вимірами; для tie це сума product і external
controls. Це resource limit, а не критерій наукової точності.

## ASC/DESC: що саме приймає ядро

`LOSObservation` містить `observation_id`, `source_id`, `orbit` (`ASC`/`DESC`),
`value`, `vector_enu`, `vector_convention=GROUND_TO_SATELLITE_ENU`,
`los_sign=TOWARD_SATELLITE_POSITIVE`, `frame_id`, `coordinate_epoch_utc`,
`reference_id`, `support_id`,
`units`, фактичні `sample_times` та `temporal_model_id`. Додаткові поля:
`interval`, `epoch`, `reference_epoch`, `time_mode`, `model_evidence_id`.
Vector є unit ENU ground-to-satellite, не heading або look azimuth.
Frame, coordinate epoch і reference ID повинні збігатися між inputs.

`CommonSupport` задає common/member support IDs, `association_evidence_id`,
`uncertainty_description` і режим `SAME_PHYSICAL_TARGET` або
`KINEMATIC_MODEL` з обов'язковим `kinematic_model_id`. Різні IDs не можна
назвати однією фізичною точкою тільки через близькість. Режим model зберігає
доказ фізичної моделі, але не перевіряє її коректність автоматично.

Повна `los_covariance` обов'язково включає відомі A/D cross terms, спільний
reference/datum і support/model errors. У `covariance_components` треба
зазначити `LOS`, `REFERENCE_DATUM`, `COMMON_SUPPORT`, `TEMPORAL_MODEL`.
Ядро не виводить числову covariance з цих назв і не підставляє uncertainty
floor: caller має надати обґрунтований повний числовий бюджет.

`NorthModel` вимагає mean, sigma, units, model ID, independent-of-LOS=True,
explicit zero `los_cross_covariance` та `independence_evidence_id`.
Використовується перевірений `geometry.invert_los`, який передбачає незалежну
N prior. Ненульова N/LOS cross-covariance відхиляється із
`CORRELATED_NORTH_UNSUPPORTED`, а не відкидається. Невідома sigma не є нулем.

`invert_matched_velocity(observations, los_covariance, *, support, north,
coverage_policy, covariance_scope, independence_statement, max_condition=100)`
приймає вже оцінені `m/year` velocities тільки за одним interval/trend model.
Fitted model evidence ID обов'язковий. `TemporalCoveragePolicy` задає
`min_samples`, `min_span_fraction`, `max_gap_seconds`, `policy_id` без
прихованих універсальних порогів. Перевіряються реальні дати в interval,
span і gaps, включно з boundary gaps. ASC/DESC sampling dates не
перейменовуються на однакові: однаковим є заявлений інтервал оцінювання.

`invert_matched_displacement(..., coverage_policy=None)` допускає:

- `EXACT_EPOCHS`: обидві reference/target epochs збігаються й фактично присутні
  у sampling dates кожного input; nearest-date підстановка відхиляється.
- `MODEL_EVALUATED`: спільні interval/model, model evidence IDs і coverage
  policy; обидві output epochs усередині actual temporal support. Extrapolation
  відхиляється. Функція не виконує fit, seasonal harmonization або gap filling.

Повертається `CombinedLOSResult`: `.east`, `.up`, `.covariance_eu`,
`.conditional_covariance_eu`, `.north_sensitivity`, `.condition_number`,
`.degrees_of_freedom`, `.residuals`, `.version_id`, `.to_dict()`.
Quantity/units, actual timestamps, time labels, source IDs та uncertainty
scope зберігаються. Дві LOS дають нуль residual degrees of freedom; нульовий
residual не доводить точності. Усі physical associations лишаються предметом
окремого acceptance; результат не змінює global scientific readiness.

## Перевірка та передача

```
python -m pytest -q tests/test_geodetic_datum.py tests/test_geodetic_collocation.py
```

Tests використовують лише явні synthetic analytic fixtures: common drift,
cross-point/time covariance, external GLS, ESTIMATION/VALIDATION leakage,
immutable raw inputs, rank, north leakage/correlation, unmatched targets,
interval/model mismatch, gaps та observed/model-evaluated timestamps.

Наступний Codex має зв'язати ці numerical contracts із verified manifests,
actual LOS/control observations і scoped evaluator. Реальні GNSS/CR ties,
фізична сталість, model acceptance та uncertainty calibration цим інкрементом
не були виміряні або прийняті. API/worker registration тут не змінюється.

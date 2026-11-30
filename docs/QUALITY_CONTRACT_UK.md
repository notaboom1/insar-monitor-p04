# Контракт незалежної перевірки відносної зміни LOS

`quality.py` реалізує offline оцінювання одного чітко визначеного observable:
`RELATIVE_LOS_DISPLACEMENT_CHANGE` у метрах, зі знаком
`TOWARD_SATELLITE_POSITIVE`. Воно перевіряє локальні файли, формує той самий
просторово-часовий контраст із GNSS, переносить повну covariance й застосовує
заздалегідь задані критерії. `IMPLEMENTED=True` стосується цього обмеженого
контракту; `FULL_PIPELINE_IMPLEMENTED=False`.

Навіть результат `scientific_decision=PASS` має
`scientific_readiness=NOT_VALIDATED` і `product_promotion=false`. Це висновок
для зазначених targets, reference, interval, processor і uncertainty model.
Він не приймає весь продукт, вертикальну компоненту, річну точність,
невиміряні території або інші processing branches.

## Запуск і результат

З кореня репозиторію, у середовищі з установленим пакетом:

```bash
insar-monitor validate-science work/science-input/manifest.json --output work/science-output/report.json
```

`--output` є обов'язковим і має позначати новий report, який не перекриває
manifest, declared inputs або захищений source tree. Усі inputs залишаються
незмінними. Команда не звертається до URL, не завантажує SAR і не запускає
native processor. Python API: `load_and_assess_quality(manifest_path)`.

| Код CLI | Значення |
| --- | --- |
| `0` | Записано scoped report із `scientific_decision=PASS`. |
| `2` | Записано scoped report із `FAIL`, `INCONCLUSIVE` або `BLOCKED`. |
| `1` | Помилка input/output чи контракту CLI, через яку безпечне читання/inventory або запис report неможливі. |

Зокрема, відсутній evidence file у коректному manifest може дати записаний
`BLOCKED` report і код `2`. Відсутній/нечитабельний manifest або unsafe input
inventory може завершити CLI з кодом `1` без report. Помилки синтаксису
аргументів обробляє стандартний `argparse`, тому сам exit code не замінює
перевірки наявності й змісту report.

Звіт містить schema/version, hashes прочитаних файлів, `report_id`, область
порівняння, IDs використаних controls і contrasts, SAR/GNSS/correction/residual
arrays, повну residual covariance, статистики, thresholds, gates і
`reason_codes`. `evidence_verification=VERIFIED_BYTES` означає перевірені bytes;
це поле може лишатися таким і в `BLOCKED`, якщо проблема знайдена пізніше
під час перевірки наукового контракту.

## Що потрібно підготувати до запуску

Потрібні чотири нормалізовані JSON документи: `protocol`, `controls`, `sar`,
`comparison`, а також фактичні локальні source artifacts. Усі перелічені
нижче keys є обов'язковими. Objects з невідомими або пропущеними keys
відхиляються. Порожні списки допустимі лише там, де це прямо передбачено,
наприклад для відсутніх exclusions або невикористаних fitting IDs.

Цей інкремент не є конвертером RINEX/SINEX/vendor CSV, сирого нівелювання,
MintPy HDF5 чи StaMPS output. Такі converters мають окремо зберегти frame,
coordinate epoch, displacement reference epoch, UTC, signs, physical support,
lineage і uncertainty budget. `controls.py` підтримує нормалізовані GNSS ENU
та leveling UP, але цей evaluator приймає тільки `GNSS_ENU`. Leveling UP
потребує окремого вертикального claim і не підміняє LOS.

### Manifest: `insar-quality-manifest/1`

Top-level keys:

```text
schema_version, documents, artifacts
```

`schema_version` дорівнює `insar-quality-manifest/1`.
`documents` має рівно keys `protocol`, `controls`, `sar`, `comparison`.
Кожне значення є file reference з keys:

```text
path, bytes, sha256
```

`artifacts` є непорожнім списком records з keys:

```text
source_id, path, bytes, sha256
```

`source_id` унікальний. `path` є чистим відносним POSIX шляхом від папки
manifest, `bytes` є точною додатною довжиною, `sha256` є lowercase SHA-256
фактичних bytes. Absolute paths, `..`, `.`, порожні path components,
backslash, colon, NUL і symlink traversal відхиляються. Приймаються тільки
regular files; зміна файла під час перевірки блокує оцінювання.

Source artifacts повинні покривати GNSS sources, native SAR source,
phase/ambiguity evidence, geometry, physical associations, uncertainty model
і frozen processing snapshot. Одна evidence file може мати кілька
обґрунтованих застосувань, але SAR і GNSS source bytes не можуть бути
одним і тим самим джерелом. `uri` у provenance не завантажується автоматично.

### Protocol: `insar-quality-protocol/1`

Обов'язкові keys:

```text
schema_version, protocol_id, claim, units, positive_direction,
frozen_at_utc, validation_opened_at_utc,
processing_snapshot_sha256, comparison_plan_sha256,
thresholds, independence_statement, covariance_assumptions
```

Фіксовані значення: `schema_version=insar-quality-protocol/1`,
`claim=RELATIVE_LOS_DISPLACEMENT_CHANGE`, `units=m`,
`positive_direction=TOWARD_SATELLITE_POSITIVE`.
`frozen_at_utc <= validation_opened_at_utc`; обидва є timezone-aware
ISO-8601 instants. Snapshot hash повинен збігатися з bytes одного verified
artifact. Plan hash визначено нижче.

`thresholds` має рівно такі keys:

| Key | Контракт |
| --- | --- |
| `min_observations` | Мінімальна кількість contrasts, integer `1..64`. |
| `min_target_clusters` | Мінімальна кількість різних target physical clusters, integer `1..64`. |
| `min_covariance_rank` | Мінімальний ранг residual covariance, integer `1..64`. |
| `max_abs_bias_m` | Додатна межа для bias equivalence. |
| `max_rmse_m` | Додатна межа unweighted residual RMSE. |
| `max_abs_residual_m` | Додатна межа найбільшого absolute residual. |
| `max_residual_std_m` | Додатна межа найбільшої marginal residual standard deviation. |
| `confidence_multiplier` | Додатний множник standard deviation у bias confidence bound. |
| `chi_square_alpha` | Число строго між `0` і `1`. |

Це caller-defined acceptance policy. Числа із synthetic tests не є
рекомендованими науковими порогами. Межі, selection, corrections і модель
uncertainty треба обґрунтувати й зафіксувати до відкриття validation controls.

### Controls: `insar-controls/1`

Повний контракт описаний у [CONTROLS_CONTRACT_UK.md](CONTROLS_CONTRACT_UK.md).
Для побудови пакета evaluator потрібні всі top-level keys:

```text
schema_version, kind, quantity, time_scale, frame_id, coordinate_epoch_utc,
reference_epoch_utc, height_datum, units, covariance_units, covariance_scope,
uncertainty_exclusions, sources, segments, observations, covariance,
parent_bundle_ids, content_sha256
```

Для цього claim: `kind=GNSS_ENU`, `quantity=DISPLACEMENT`, `time_scale=UTC`.
`units` може бути `m`, `cm` або `mm`, а `covariance_units` відповідно `m2`,
`cm2` або `mm2`; parser нормалізує values до metres і covariance до metres².
`uncertainty_exclusions` має бути порожнім. Необхідні effects можуть бути
розміщені в різних blocks спільного бюджету, але їх не можна пропустити
або врахувати двічі.

Кожний `sources` record має keys:

```text
source_id, uri, sha256, processing_version
```

Кожний `segments` record має keys:

```text
segment_id, station_id, support_id, start_utc, end_utc,
antenna_id, reference_id, change_description
```

Segment має інтервал `[start_utc, end_utc)`; segments однієї station/support
не перекриваються. Зміни antenna/reference потрібно представити явно.

Кожний `observations` record має keys:

```text
observation_id, station_id, support_id, physical_cluster_id, epoch_utc,
role, segment_id, source_id, quality_status, support_location, time_support,
observation_mode, lineage_ids, benchmark_reference_id, values
```

Вкладені records:

```text
support_location: horizontal_crs, longitude_deg, latitude_deg
time_support: kind, start_utc, end_utc
```

`horizontal_crs=EPSG:4326`. GNSS `values` має порядок `[E,N,U]`,
`benchmark_reference_id=null`. Full `covariance` має порядок
`[obs1.E, obs1.N, obs1.U, obs2.E, ...]` згідно з `observations` і включає
cross-component, cross-epoch та cross-station terms.

Використані endpoints повинні мати `role=VALIDATION`,
`quality_status=ACCEPTED`, `time_support.kind=INSTANT` і точні UTC instants.
`OBSERVED` має lineage з власного observation ID. `MODEL_EVALUATED` зберігає
actual upstream lineage та непорожній список SHA-256 `parent_bundle_ids`.
Модельні endpoint values допускаються лише як явно підготовлені upstream
inputs із відповідним covariance budget, а не як автоматична заміна дат.
Parser може зберігати rejected observations та interval means, але evaluator
не використовує їх як accepted instantaneous validation endpoints.

`content_sha256` є canonical hash усіх інших keys control document. Він
відрізняється від file-byte hash у manifest, який залежить також від
форматування JSON. Normalization до metres створює окрему content identity.

### SAR: `insar-relative-los/1`

Обов'язкові keys:

```text
schema_version, product_id, claim, units, positive_direction,
frame_id, coordinate_epoch_utc, interval_start_utc, interval_end_utc, reference_id,
processing_snapshot_sha256, comparison_plan_sha256, source_id, processor,
phase_ambiguity_status, phase_evidence_source_id,
selection_lineage_ids, fitting_control_lineage_ids, estimation_physical_cluster_ids,
observations, covariance_m2, covariance_scope
```

Schema, claim, metres і sign мають відповідати protocol. `processor` має keys
`name`, `version`, `branch`; branch є `SBAS` або `PS`. Processing snapshot
hash і comparison plan hash мають збігатися з protocol. Native source і
phase evidence source IDs повинні бути присутні у verified artifacts.
`phase_ambiguity_status` є `UNIQUE` або `UNRESOLVED`; останній стан не
дозволяє `PASS`, навіть якщо residual малий.

Кожний `observations` record має keys:

```text
observation_id, target_support_id, reference_support_id,
value_m, quality_status, observation_mode
```

Використовується `quality_status=ACCEPTED` і
`observation_mode=OBSERVED` або `MODEL_EVALUATED`. `value_m` уже є точним
просторово-часовим contrast, визначеним наступним розділом.
`covariance_m2` має розмір `n x n` і порядок SAR `observations`.

`covariance_scope` має keys `included_components`, `excluded_components`,
`description`. Included components повинні містити щонайменше:

```text
SAR_MEASUREMENT, SPATIAL_REFERENCE, TEMPORAL_REFERENCE,
ATMOSPHERE, ORBIT, UNWRAPPING, RESAMPLING
```

Excluded components мають бути порожніми. Самі назви не обчислюють
uncertainty: covariance повинна чисельно представляти заявлений бюджет.
Selection/fitting lineage і estimation clusters потрібні для заборони
повторного використання тих самих controls або фізичних clusters як holdout.

### Comparison: `insar-los-comparison/1`

Обов'язкові keys:

```text
schema_version, plan, joint_covariance_m2, covariance_scope,
residual_distribution, uncertainty_model_role
```

`residual_distribution=ZERO_MEAN_GAUSSIAN_FIXED_COVARIANCE`,
`uncertainty_model_role=PREDECLARED_EXTERNAL`. `covariance_scope` є
непорожнім описом повного joint budget і його cross terms.

`plan` має рівно такі keys:

```text
plan_id, frame_id, coordinate_epoch_utc, control_reference_epoch_utc,
interval_start_utc, interval_end_utc, sar_reference_id, geometry_source,
associations, samples, model_correction_m, model_error_components,
uncertainty_source_id, uncertainty_source_sha256, joint_covariance_sha256,
uncertainty_assumptions
```

Frame, coordinate epoch, interval і SAR reference ID мають відповідати SAR
документу. Control coordinate/reference epochs перевіряються під час
GNSS projection. Однаковий frame name з іншою coordinate epoch не є
автоматично сумісним. UTC timestamps мають timezone; comparison start
строго передує end.

`geometry_source` має keys `source_id`, `uri`, `sha256`,
`processing_version`; відповідний artifact перевіряється за SHA-256.
`uncertainty_source_id`/`uncertainty_source_sha256` вказують на перевірений
артефакт з обґрунтуванням uncertainty model. `model_error_components`
повинен містити щонайменше:

```text
SPATIAL_COLLOCATION, TEMPORAL_ALIGNMENT, LOS_GEOMETRY, DATUM_TRANSFER
```

Кожний `associations` record має keys:

```text
association_id, control_support_id, sar_support_id, physical_cluster_id,
model, description, evidence_source_id, evidence_sha256
```

Допустимі `model=COMMON_RIGID_MONUMENT` або `EXPLICIT_LOCAL_TIE`.
Evidence file має існувати й пройти hash check. Nearest PS, nearest pixel
або сама географічна близькість не є допустимою physical association.

Кожний `samples` record має keys:

```text
comparison_id, sar_observation_id,
target_association_id, reference_association_id, endpoints
```

`endpoints` має рівно чотири keys:

```text
target_start, target_end, reference_start, reference_end
```

Кожний endpoint має keys `control_observation_id`, `los_enu`.
`los_enu` є одиничним ENU vector від ground до satellite. Він задається
для конкретної фізичної точки та exact endpoint epoch. Повторне використання
одного GNSS observation ID з іншим vector відхиляється.

## Точний observable і одиночний фізичний reference

Нехай `q(p,t) = l(p,t).T u_ENU(p,t)`, де `l` є зазначеним LOS vector.
Для кожного sample evaluator обчислює:

```text
g = -q(target,start) + q(target,end)
    +q(reference,start) - q(reference,end)
```

SAR `value_m` повинен бути видобутий **тим самим оператором**: зміна між
end/start для target мінус зміна між end/start для одного declared physical
reference support. `sar.comparison_plan_sha256` зв'язує декларацію SAR
extraction з точно тим самим frozen plan, що використовує evaluator.
Якщо endpoint LOS geometry змінюється, source processing має обґрунтувати
саме цей оператор. Hash не доводить, що native extraction виконала його.

Target і reference мають бути різними physical supports та clusters.
Чотири endpoint IDs усередині sample різні; temporal pair кожної сторони
залишається в одному control segment. Кожне SAR observation використовується
рівно один раз; дублювання того самого фізичного contrast відхиляється.
Різні samples можуть мати спільний reference або endpoints, але породжена
ними статистична залежність зберігається в full covariance.

Це контракт single-reference support для кожного sample. Він не видобуває
довільну weighted reference network із native outputs. Такий product
спочатку потрібно обґрунтовано перевести до цього declared observable або
впровадити окремий versioned comparison operator. Зміна label reference ID
сама по собі не виконує такого перетворення.

Exact instantaneous endpoints обов'язкові. Daily mean не перейменовується
на satellite acquisition instant; nearest-date matching відсутній. Якщо
потрібен temporal model, його слід виконати upstream, зберегти
`MODEL_EVALUATED`, parent lineage, correction і covariance.

Після projection усіх унікальних GNSS endpoints формується design matrix
`A` з coefficients `[-1,+1,+1,-1]`. Повна covariance GNSS contrast:

```text
C_g = A C_projected_GNSS A.T
```

Для reused controls немає створення удаваних незалежних копій. Reference
рух не вважається нульовою істиною: той самий relative contrast GNSS
включає його фактичну measured change.

## Повна covariance трьох blocks і знак correction

Для `n` comparisons у порядку `plan.samples`:

```text
z = [s_1..s_n, g_1..g_n, c_1..c_n]
r = s - g - c
L = [I, -I, -I]
C_r = L C_z L.T
```

`s` є SAR contrast, `g` є GNSS contrast, `c=model_correction_m` є
заздалегідь визначеною expected різницею SAR мінус GNSS через declared
support/temporal/geometry/datum model. Отже, model expectation має вигляд
`s = g + c + error`. Correction не оцінюється за цими holdout residuals.

`joint_covariance_m2=C_z` має розмір `3n x 3n`, порядок blocks `[SAR, GNSS,
correction]` і містить **усі** diagonal та cross blocks. Верхній лівий block
має збігатися з SAR covariance, переставленою до comparison order; другий
diagonal block має збігатися з обчисленою `C_g`. Повний знак cross terms:

```text
C_r = C_ss + C_gg + C_cc
      - C_sg - C_gs - C_sc - C_cs
      + C_gc + C_cg
```

Null/missing covariance, невідомі terms, nonfinite values, Boolean values,
асиметричні або indefinite matrices не перетворюються на допустимі нулі.
Нульові cross blocks є явним статистичним твердженням caller-а, яке повинно
мати незалежне обґрунтування. Вони не означають невідому залежність.

## Hash binding і межі provenance

Canonical hash використовує UTF-8 JSON із `sort_keys=True`,
`ensure_ascii=False`, `separators=(",", ":")`, `allow_nan=False`.
Потрібні зв'язки:

```text
plan.joint_covariance_sha256 = canonical_hash(comparison.joint_covariance_m2)
protocol.comparison_plan_sha256 = canonical_hash(comparison.plan)
sar.comparison_plan_sha256 = protocol.comparison_plan_sha256
sar.processing_snapshot_sha256 = protocol.processing_snapshot_sha256
```

Plan hash зв'язує samples, endpoint geometry, associations, corrections,
model components і covariance hash. Manifest додатково зв'язує exact bytes
усіх документів. Зміна одного числа без оновлення відповідного frozen
зв'язку дає `BLOCKED`.

Hashes доводять цілісність представлених bytes, а не справжність sensor,
фізичну правильність local tie чи фактичну хронологію preregistration.
Caller може заново переписати всю узгоджену групу JSON; evaluator не має
довіреного зовнішнього timestamp або підписаного registry, щоб виявити таку
підміну. Тому реальне freezing/independence потребує окремого audit trail.
Робити reseal після перегляду holdout для отримання `PASS` неприпустимо.
Helpers `reseal` у tests існують тільки для побудови явних test cases.

## Статистичні припущення й рішення

Chi-square трактування передбачає centered Gaussian residual errors і
**відомий фіксований** повний covariance budget, визначений незалежно від
цього validation vector. Невідомий common mode, некалібрована covariance
або covariance, fitted за holdout, не виправляються цим evaluator.
Це не distribution-free гарантія точності.

Статистика використовує generalized quadratic form із full covariance;
для singular PSD matrix застосовується її informative subspace. Residual
поза допустимим covariance subspace дає contradiction. Degrees of freedom
дорівнюють covariance rank, оскільки validator не fit-ить параметри до
residual: `validation_fitted_parameters=0`. GLS bias є діагностикою й не
віднімається перед RMSE або chi-square test.

| Gate | Умова |
| --- | --- |
| `PHASE_BRANCH_UNIQUE` | Phase ambiguity заявлена як `UNIQUE`. |
| `OBSERVATION_SUPPORT` | Достатньо contrasts за policy. |
| `TARGET_CLUSTER_SUPPORT` | Достатньо різних target clusters. |
| `COVARIANCE_INFORMATION` | Достатній informative covariance rank. |
| `COVARIANCE_NULLSPACE_CONSISTENCY` | Residual узгоджений із covariance support. |
| `ABSOLUTE_RMSE` | RMSE не перевищує `max_rmse_m`. |
| `MAX_ABSOLUTE_RESIDUAL` | Максимальний modulus residual не перевищує policy. |
| `CHI_SQUARE_COMPATIBILITY` | Upper-tail chi-square p-value не менший за `chi_square_alpha`. |
| `BIAS_EQUIVALENCE` | `abs(GLS bias) + confidence_multiplier * bias_std <= max_abs_bias_m`. |
| `UNCERTAINTY_PRECISION` | `max(sqrt(diag(C_r))) <= max_residual_std_m`. |

Перші чотири gates та недостатня precision дають `INCONCLUSIVE`, якщо
немає сильнішого `FAIL`. Для bias gate point estimate поза allowed bias
дає `FAIL`; якщо point estimate допустимий, але confidence bound надто
широкий або bias неідентифікований, результат `INCONCLUSIVE`.
Порушення absolute/chi-square/nullspace gates дає `FAIL`. Будь-який `FAIL`
має пріоритет над `INCONCLUSIVE`; `PASS` вимагає проходження всіх gates.
Неповний/невалідний контракт або неперевірені evidence bytes дають `BLOCKED`.

Нерозрізнення нульової гіпотези chi-square саме по собі не підтверджує
точність. Окремий precision gate запобігає прийняттю слабкого порівняння
через надто велику uncertainty, зокрема коли anticorrelation робить mean
формально точним, але окремі contrasts залишаються невизначеними.

## Engineering bounds

| Об'єкт | Межа |
| --- | --- |
| Manifest і кожний JSON document | `1..16 MiB` на файл. |
| Один evidence artifact | `1..256 MiB`. |
| Сукупний declared input size | До `512 MiB`, включно з manifest. |
| Artifacts | `1..64`. |
| Comparisons / SAR observations | `1..64`, one-to-one. |
| Physical associations | `1..128`. |
| Control observations | `1..128`, отже GNSS covariance до `384 x 384`. |
| Joint comparison covariance | `3n x 3n`, отже до `192 x 192`. |
| Спільний dense covariance validator | Dimension до `512`; array до `512²` elements. |
| Окремий text field у quality schema | До `4096` characters. |

Це обмеження ресурсів, а не мінімальні наукові sample sizes чи accuracy
thresholds. Репрезентативність, кількість незалежних physical clusters,
spatial/temporal coverage та переносимість висновку визначає protocol і
окрема перевірка реальних даних.

## Перевірка реалізації й наступний крок

```bash
python -m pytest -q tests/test_quality_scientific.py tests/test_controls_scientific.py tests/test_reference_validation_scientific.py tests/test_geodetic_datum.py tests/test_geodetic_collocation.py
```

Fixtures у цих tests явно synthetic. Вони перевіряють числові signs,
cross covariance, four-endpoint contrast, immutable inputs, leakage,
lineage, phase ambiguity, incorrect frames/epochs, freeze hashes,
невизначеність і fail-closed file handling. Їхній `PASS` не є експериментом
на native SAR або реальній GNSS мережі.

Наступний Codex має реалізувати й перевірити конкретні native/export
converters, підготувати фактичні association/geometry/uncertainty evidence,
незалежно зафіксувати protocol і отримати scoped report на реальних inputs.
Результат слід зв'язати з поточним processing manifest і acceptance report,
зберігши незмінні historical findings. Автоматичного promotion глобальної
готовності, зміни scientific ledger або запуску production processing цей
контракт не виконує.

# Контракт GNSS і нівелірних controls, версія 1

## Реалізований обсяг

`src/insar_monitor/controls.py` виконує обмежений локальний імпорт **нормалізованих зміщень**, переводить значення та повну коваріаційну матрицю в метри, проєктує GNSS ENU на надані LOS-вектори та підтримує явну лінійну інтерполяцію з моделлю похибки.

Це власний обмінний контракт `insar-controls/1`, а не оголошення сумісності з довільним CSV, SINEX, RINEX, файлом GNSS-провайдера чи журналом нівелювання. Конвертер конкретного вихідного формату має окремо перевірити одиниці, зміст координат, систему часу, datum і provenance. Імпорт не перетворює абсолютні координати на зміщення й не підміняє відсутню похибку нулем.

`IMPLEMENTED=True` стосується наведеного програмного контракту. Реальні локальні зв'язки, фізична незалежність controls, точність SAR і повний scientific release цим модулем не підтверджуються. Native SAR, завантаження та зміни API/workers відсутні.

Погоджена методична основа: [архітектура, E4 і F2](ARCHITECTURE_APPROVED_UK.md), [модуль 15](../reviews/p04_deep_review/prompts/15_GNSS_CONTROLS_UK.md).

## Публічний API

```python
parse_control_bundle(document) -> ControlBundle
load_control_bundle(path) -> ControlBundle

project_gnss_to_los(
    bundle, observation_ids, los_enu,
    frame_id=..., coordinate_epoch_utc=..., reference_epoch_utc=...,
    geometry_epochs_utc=..., support_ids=...,
    geometry_provenance=..., required_role="VALIDATION",
) -> LOSControls

interpolate_controls(
    bundle, targets,
    model_covariance_m2=..., model_cross_covariance_m2=...,
    model_provenance=..., max_gap_seconds=...,
) -> ControlBundle
```

Результати є frozen dataclasses; числові масиви копіюються та позначаються read-only. `ControlBundle.to_dict()` повертає повний документ у метрах, придатний для повторного імпорту. `LOSControls.to_dict()` повертає LOS-результат із lineage, provenance та умовами коваріації; він не є новим GNSS/нівелірним вхідним документом.

Межі ресурсу: не більше 128 observations, 16 MiB для JSON-файлу, не більше 512 скалярних компонентів у спільній матриці input/model при інтерполяції. Це обмеження обчислень, не критерії наукової якості.

## Схема документа

Усі наведені ключі обов'язкові. Невідомі ключі відхиляються, щоб помилки в назвах не ставали неявними defaults. JSON із дубльованими ключами, `NaN` чи `Infinity` відхиляється. Числовий текст і booleans не є вимірюваннями.

| Ключ | Зміст |
|---|---|
| `schema_version` | Точно `insar-controls/1` |
| `kind` | `GNSS_ENU` або `LEVELING_UP`; один вид у документі |
| `quantity` | Точно `DISPLACEMENT`; не positions чи velocity |
| `time_scale` | Точно `UTC` |
| `frame_id` | Непорожній ідентифікатор реалізації координатної системи |
| `coordinate_epoch_utc` | Явна епоха координатної системи, ISO-8601 із timezone |
| `reference_epoch_utc` | Спільна початкова епоха поданих зміщень, ISO-8601 із timezone |
| `height_datum` | Явний вертикальний datum/система висот |
| `units` | `m`, `cm` або `mm` для всіх values |
| `covariance_units` | Відповідно `m2`, `cm2` або `mm2` |
| `covariance_scope` | Опис того, які похибки вже включено в повну матрицю |
| `uncertainty_exclusions` | Список відомих невключених складових; може бути порожнім за обґрунтованим контрактом джерела |
| `sources` | Непорожній список source-записів |
| `segments` | Непорожній список сегментів незмінної антени/прив'язки |
| `observations` | Непорожній впорядкований список observations |
| `covariance` | Повна квадратна матриця, включно з міжепоховими та міжстанційними кореляціями |
| `parent_bundle_ids` | SHA-256 ідентифікатори вихідних нормалізованих bundles; `[]` для первинного імпорту |
| `content_sha256` | SHA-256 канонічного JSON без самого ключа `content_sha256` |

Канонізація використовує `json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)` та UTF-8. Публічний helper для цього вже існує в `geodesy/_validation.py`: `canonical_hash`.

`content_sha256` перевіряє незмінність переданого документа. Це self-hash, він не є підписом постачальника. `ControlBundle.import_content_sha256` зберігає checksum вхідного документа; `bundle_id` є checksum нормалізованого документа з метрами та UTC. Через нормалізацію ці значення можуть різнитися.

### Source-запис

| Ключ | Зміст |
|---|---|
| `source_id` | Унікальний у bundle ідентифікатор |
| `uri` | Походження конкретного source artifact |
| `sha256` | Нижній регістр, 64 hexadecimal символи |
| `processing_version` | Версія нормалізації/обробки цього джерела |

Модуль **не читає URI й не верифікує байти зовнішнього джерела**. `sha256` тут є декларацією походження; calling workflow має окремо перевірити реальний файл та його checksum. Дві різні контрольні суми не доводять фізичної незалежності спостережень. Повторне пакування тих самих вимірювань залишається тим самим фізичним джерелом.

### Сегмент антени та reference

| Ключ | Зміст |
|---|---|
| `segment_id` | Унікальний ідентифікатор |
| `station_id`, `support_id` | Точна станція та фізична підтримка |
| `start_utc`, `end_utc` | Скінченний інтервал `[start, end)`; start строго раніше end |
| `antenna_id` | Антена/інструмент; для нівелювання явна позначка незастосовності |
| `reference_id` | Ідентифікатор просторової/інструментальної прив'язки; для leveling це benchmark-reference |
| `change_description` | Опис відповідної зміни або підстав для незмінності сегмента |

Сегменти однієї station/support не можуть перекриватися. Observation має повністю лежати в одному сегменті. Заміна антени або reference утворює новий сегмент; інтерполяція через його межу заборонена. Корекцію equipment step модуль не вигадує.

### Observation

| Ключ | Зміст |
|---|---|
| `observation_id` | Унікальний ID рядка |
| `station_id` | Станція або нівелірний пункт |
| `support_id` | Фізичний monument/ARP/benchmark support, не просто nearest pixel |
| `physical_cluster_id` | Фізична група для перевірки залежностей і held-out розділення |
| `epoch_utc` | Явна епоха спостереження/репрезентативна епоха interval mean |
| `role` | `ESTIMATION` або `VALIDATION` |
| `segment_id`, `source_id` | Посилання на наявні записи segments/sources |
| `quality_status` | `ACCEPTED`, `REJECTED` або `UNKNOWN`; це статус вхідної якості, не scientific acceptance |
| `support_location` | Об'єкт із ключами `horizontal_crs`, `longitude_deg`, `latitude_deg`; CRS точно `EPSG:4326` |
| `time_support` | Об'єкт із ключами `kind`, `start_utc`, `end_utc` |
| `observation_mode` | `OBSERVED` або `MODEL_EVALUATED` |
| `lineage_ids` | Унікальні IDs первинних observations; для `OBSERVED` список містить тільки власний `observation_id` |
| `benchmark_reference_id` | `null` для GNSS; для leveling обов'язковий ID, рівний `segment.reference_id` |
| `values` | GNSS: `[E, N, U]`; leveling: `[UP]`, в одиницях документа |

Для `INSTANT` усі три часу `epoch_utc`, `time_support.start_utc`, `time_support.end_utc` однакові. Для `INTERVAL_MEAN` підтримка є `[start, end)`, а репрезентативна епоха лежить всередині. Добова GNSS-оцінка не перетворюється на миттєве спостереження SAR через однакову календарну дату.

За тією самою station/support та епохою не може бути двох рядків. Один `support_id` не може означати різні станції, фізичні clusters чи координати. Зміна role сама по собі не створює незалежного control: leakage між фізичними clusters і lineage перевіряє layer наукової валідації.

## Час і одиниці

ISO-8601 із явним offset нормалізується в UTC. Naive timestamps та date-only значення відхиляються. Позначки `GPS`/`TAI` не підтримуються незалежно від того, чи рядок часу закінчується на `Z`. Конвертер джерела має виконати явне перетворення за перевіреною таблицею leap seconds і зберегти його provenance. Тут такої таблиці немає, і постійне зміщення часу не підставляється.

Якщо масштаб одиниць дорівнює `s`, то значення множаться на `s`, а **вся** матриця covariance на `s²`. Для GNSS порядок скалярів:

```text
[E(obs0), N(obs0), U(obs0), E(obs1), N(obs1), U(obs1), ...]
```

Це позначення порядку масиву, не схема компонентів системи. Для leveling порядок `[UP(obs0), UP(obs1), ...]`. Передача лише списку окремих 3×3 матриць не задовольняє контракт повної covariance. Невідомі кореляції не можуть зникати через відсутність відповідних полів. Нульові cross-terms дозволені тільки як явні числові значення з обґрунтуванням у `covariance_scope`.

Матриці мають бути скінченними, симетричними та positive semidefinite. Сингулярна covariance допустима, наприклад через спільну початкову епоху; подальший estimator має окремо перевірити свої вимоги до рангу. Indefinite covariance відхиляється.

## GNSS ENU -> LOS

Користувач API явно задає список `observation_ids`; його порядок зберігається. Не виконується автоматичний пошук найближчої станції, часу чи пікселя. `support_ids` та `geometry_epochs_utc` мають поелементно збігатися з вибраними controls. `frame_id`, coordinate epoch і reference epoch мають збігатися з bundle. `required_role` дозволяє заборонити використання estimation controls для validation.

`los_enu` має форму `(n, 3)` та містить одиничні вектори **від землі до супутника** в локальному ENU. Ненормовані вектори відхиляються без автоматичного нормування; tolerance `1e-10` перевіряє числовий контракт одиничності, не точність SAR. `geometry_provenance` має той самий формат, що source-запис.

Для блочної матриці проєкції `P`:

\[
d_{LOS}=P d_{ENU},\qquad C_{LOS}=P C_{ENU} P^T.
\]

Таким чином зберігаються cross-epoch та cross-station covariance, включно з довільним порядком/підмножиною вибраних controls. Додатний LOS означає рух до супутника. Коваріація є умовною на надану геометрію; похибка LOS-векторів явно позначена невключеною.

Проєкція зберігає role, фізичні ID, часову підтримку, lineage і provenance. Вона не доводить collocation ARP/monument/apex/radar target. `INTERVAL_MEAN` зберігається як interval mean; layer порівняння із SAR має перевірити часову сумісність. `LEVELING_UP` завжди відхиляється цим API: одна вертикальна компонента не задає LOS без окремої моделі горизонтального руху.

## Явна інтерполяція

Кожен елемент `targets` має точно чотири ключі:

| Ключ | Зміст |
|---|---|
| `observation_id` | Новий унікальний ID modeled observation |
| `left_id`, `right_id` | Явні ID двох опорних observations |
| `epoch_utc` | Target строго всередині їхнього інтервалу |

Обидві опори мають бути `ACCEPTED`, `INSTANT` та мати однакові station/support, cluster, role, segment і benchmark-reference. Відстань між опорами не перевищує явно наданий `max_gap_seconds`. Extrapolation, crossing equipment/reference changes, автоматичне добирання опор і трактування daily means як миттєвих observations заборонені.

Нехай `A` - задані часовими відстанями лінійні ваги, `C` - повна вхідна covariance, `M` - `model_covariance_m2`, а `X` - `model_cross_covariance_m2 = Cov(model_error, input)`.

\[
y=A x,\qquad C_y=A C A^T+M+A X^T+X A^T.
\]

`M` має розмір `(k*d, k*d)`, `X` - `(k*d, n*d)` у початковому порядку bundle. Обидві матриці обов'язкові. Перевіряється PSD спільної матриці `[[C, X.T], [X, M]]`, тому формально додатні окремі матриці з несумісними cross-terms не приймаються. Відсутня модель або covariance не стає нульовою. Нульові `X` є явною гіпотезою незалежності, яку має обґрунтувати calling workflow.

Результат має `observation_mode=MODEL_EVALUATED`, ті самі фізичні ID та role, lineage обох опор, `parent_bundle_ids` та окремий `model_provenance`. Навіть безпомилкова числова інтерполяція не є незалежним новим вимірюванням.

## Перевірки та межі acceptance

`tests/test_controls_scientific.py` містить synthetic-only fixture builder `control_document()` для міжмодульних тестів. Він не використовується production import чи fallback. Перевірено аналітичну LOS-проєкцію, повну covariance чотиричленного target/reference contrast, масштабування units², перестановку IDs, sign preservation, контроль часу/frame/support/role, tamper detection, leveling boundaries, interpolation cross-covariance та відмову на antenna/reference changes.

Команда локальної перевірки:

```bash
python -m pytest -q tests/test_controls_scientific.py
```

Фізичний acceptance потребує реальних, перевірених джерел, локальних зв'язків із їхньою невизначеністю, узгодженого observable, зафіксованої SAR-гілки та held-out control set. Цей контракт забезпечує обчислення і відмови на неправильних входах; він не створює відсутніх геодезичних доказів.

# Калібрований RAW API 0.3.0

`focus_raw` виконує читання packets, калібрування, range compression,
антенне фокусування й формування радіометричних продуктів в одному процесі.
Потрібні файли передає ваш data-preparation layer. Під час обробки модуль
не виконує мережевих запитів і не запускає зовнішні процесори.

## Конфігурації

`internal_calibration` приймає `InternalCalibrationConfig` або словник його
полів. Обов'язкові `aux_ins`, `aux_pp1`, `product_id` і справжній
`ascending_node_time` у UTC POSIX seconds. `replica_source="aux"` використовує
вказівку чинного AUX_PP1; явні nominal/extracted режими описано в
`INTERNAL_CALIBRATION.md`. `calibration_raw_paths` задає один або кілька
RAW measurement/calibration файлів із реальними калібрувальними послідовностями.

`antenna` приймає `AntennaConfig`, словник його полів або вже побудований
`AntennaIllumination`. Для готового об'єкта часові мітки й позиції мусять
збігатися з фактичними відкаліброваними transmit pulses. JSON-конфігурація
перевіряє місію, polarization та ECC/swath mapping з оригінального AUX_INS.

`radiometry` приймає `AuxRadiometricConfig(aux_pp1, product_id,
reference_range_m)`. Reference range має точно збігатися з антенною моделлю.
Для цього режиму потрібні внутрішнє калібрування або явно виміряні зовнішні
replica та instrument gain. Самого nominal header chirp недостатньо.

`require_absolute_scale=True` є типовим режимом. Якщо AUX_PP1 вимагає
`ExtendedTapered`, а точний reference operator не наданий, запуск завершується
з `RADIOMETRY_REFERENCE_REQUIRED`. Передайте `reference_filter_file` з
фактичним опорним фільтром або `absolute_scale_file` з незалежними
вимірюваннями калібрувальних цілей. Формати наведено в
`ANTENNA_RADIOMETRY.md`. Явне `require_absolute_scale=False` дозволяє
розрахункову шкалу з `absolute_backscatter_units=false`; це окремий режим,
який не можна подавати downstream як підтверджене абсолютне калібрування.

Файли AUX можна передавати як data XML або як SAFE-папку з єдиним XML у
`data/`. Якщо присутній `manifest.safe`, його теж включено в input hashes.
Дані XML не завжди містять кінцеву дату чинності; interval у `AntennaConfig`
має походити з перевіреної підготовки acquisition, а не довільного діапазону.

## Attitude у NPZ

NPZ читається з `allow_pickle=False` і попередньою перевіркою розпакованого
розміру. Для вже переведених до ECEF quaternion observations потрібні:

| Поле | Значення |
|---|---|
| `times` | Строго зростаючий вектор UTC POSIX seconds. |
| `quaternions` | Масив N x 4, active Hamilton, порядок xyzw. |
| `frame` | `antenna_to_ecef` або `body_to_ecef`. |
| `quaternion_order` | Скалярний рядок `xyzw`. |
| `source` | Походження вимірювань. |
| `max_gap_seconds` | Максимальний дозволений інтервал SLERP. |
| `antenna_to_body` | Матриця 3 x 3, лише для `body_to_ecef`. |

Осі антени: x - positive azimuth, y - positive elevation, z - boresight.
Матриця mount має бути proper orthonormal rotation. Не переставляйте
компоненти чи frame labels для проходження перевірки. SLERP вирівнює
антиподальні знаки, але не відновлює відсутні вимірювання через telemetry gap.

`attitude_model="nominal_roll"`, `attitude_file=None` явно вибирає DAD roll
law з AUX_INS та орбіти. Manifest зберігає `measured_attitude=false`.
Measured і nominal режими не підміняються автоматично.

### Безпосереднє читання CPOD і RAW attitude

`attitude_model="cpod"` читає оригінальний AUX_PROQUA ASCII DBL або TGZ.
`attitude_model="raw"` відновлює subcommutated attitude з файлів
`attitude_raw_paths`. У цих режимах також передаються
`earth_orientation_file` та `antenna_to_body_file`. Файл EOP містить UTC
epochs, polar motion, UT1-UTC, TAI-UTC і provenance; за наявності можна
передати dX/dY. Mount NPZ задає proper rotation antenna-to-SRF для CPOD
або antenna-to-SARF для RAW. Різні quaternion conventions не змішуються.

Поля `attitude_max_gap_seconds`, `maximum_eop_gap_seconds` і
`maximum_attitude_packets` обмежують інтерполяцію та роботу читача.
`attitude_allow_interpolated` дозволяє CPOD observations із прапорцем `i`;
симульовані `s` ніколи не вважаються виміряною support. Невалідні knots
зберігають розриви навіть між близькими коректними вимірюваннями.
Модуль використовує приватну ERFA бібліотеку з комплекту застосунку та
не завантажує Earth-orientation tables під час обробки. Повні формати й
джерела quaternion conventions: `ATTITUDE.md`.

## Steering

`steering_model` визначає формат `steering_file` NPZ. У всіх файлах є
непорожній скалярний `source` із походженням даних.

| Режим | Поля та поведінка |
|---|---|
| `beam_address` | `addresses`, `angles_deg`, `valid_from`, `valid_to`, `source`. Точна таблиця відповідності instrument addresses до кутів. Невідомі codes не інтерполюються. |
| `time_series` | `times`, `angles_deg`, `max_gap_seconds`, `source`. Виміряні кути, лінійна інтерполяція в межах support; екстраполяції немає. |
| `nominal_timeline` | `starts`, `stops`, `zero_crossings`, `source`. Неперекривні half-open acquisition intervals; кут дорівнює AUX_INS steering rate, помноженому на час від справжнього zero crossing. |
| `unsteered` | Без `steering_file`; дозволено лише якщо в AUX_INS фактичний steering rate дорівнює нулю. |

Instrument address512 не вважається нульовим кутом за замовчуванням.
Центр обрізаної апертури також не визначає burst zero crossing. Втрата
attitude, steering або LUT support вилучає відповідне спостереження з
чисельника, нормування, pulse count і радіометричних сум одночасно.

## Вихідні артефакти

| Артефакт | Зміст |
|---|---|
| `slc.npy`, `valid.npy` | Комплексний результат і фактична coherent support. |
| `calibration_gain.npy` | Комплексний gain P x 1; RAW ділиться на нього. |
| `calibration_range_delay.npy` | Секунди P x 1, додаються до fast-time origin. |
| `calibration_transmit_bias.npy` | Секунди P x 1, додаються до UTC transmit time. |
| `calibration_quality.npy` | Явні біти якості калібрування. |
| `calibration_replica_index.npy` | Replica index для кожного імпульсу. |
| `calibration_replicas/` | Унікальні complex replica 1 x L і маски; hashes включено в manifest. |
| `antenna_valid.npy` | Підтримка після застосування антенної моделі. |
| `antenna_normalization.npy` | Фактична сума ваг помножених на квадрат модуля response. |
| `psf_area_numerator.npy` | PSF сума саме прийнятих оператором спостережень. |
| `rcs_gain_numerator.npy` | Coherent gain сума для variable-replica RCS. |
| `beta0.npy`, `sigma0.npy`, `gamma0.npy` | Linear dimensionless power, `radiometry_valid.npy`. |
| `rcs.npy` | Площа перерізу ізольованої цілі на піку response у m2, `rcs_valid.npy`. |
| `effective_area_m2.npy` | Calibration-weighted beta-plane response area. |

Range compression зберігається на диску як memmap. Бюджет RAM, граничний
розмір апертури, кількість pulse/point evaluations, timeout, cancellation і
контроль зміни вхідних файлів застосовуються до всього запуску. Пошкоджений
input або відсутня support завершують запуск із конкретним reason code.

## Фізичні конвенції

Комплексне антенне фокусування використовує
`sum(w * conj(h) * y) / sum(w * abs(h)**2)`; point-target range law входить
до `h` як `(Rref/R)**2`. Нормування розсіяного сигналу обчислюється окремо
за фактичною replica та апертурою. `sigma0=beta0*sin(theta)` та
`gamma0=beta0*tan(theta)` використовують ellipsoidal incidence. Це не
terrain-flattened gamma0. Thermal noise не віднімається без виміряної моделі.

Радіометрія використовує фактичний опорний фільтр або незалежну point-target
шкалу, після чого обчислює локальне Parseval-нормування. Manifest містить
source hashes, AUX_PP1 annotation, status шкали та `ipf_equivalence=false`.
Це поле стосується повного IPF processor; сама наявність абсолютних одиниць
не встановлює такої еквівалентності. Незалежна перевірка реальної сцени
залишається частиною qualification. Подробиці: `ANTENNA_RADIOMETRY.md`.

## Виклик через JSON

`examples/raw_calibrated_request.json` показує весь формат. Замініть
координати, часові мітки, selection та filenames на виміряні дані acquisition.
Відносні шляхи відраховуються від папки JSON. Запуск для розробника:

```text
python -m isce2_s1 raw-focus examples/raw_calibrated_request.json --json-lines
```

Host GUI викликає той самий Python API. Qualification policy для повного
каліброваного запуску включає всі capability, записані в
`manifest.required_capabilities`, зокрема gain, delay, replica, antenna та
radiometry. Значення `scientific_acceptance` обчислює evaluator за доказами.

# Інтеграція в insar-monitor-p04

Цей документ описує нижчий, збережений для сумісності адаптер
`integration/isce2_embedded.py` із результатами на burst radar grid. Для
версії 0.2.0 та єдиного продукту IW1/IW2/IW3 використовуйте
`docs/INTEGRATION_SCENE.md` і `integration/isce2_scene_embedded.py`.
Новий механізм допуску конкретного запуску описаний у `docs/QUALIFICATION.md`.

Адаптер `integration/isce2_embedded.py` підготовлено під фактичний контракт
`src/insar_monitor/processing/preprocessing.py` у репозиторії
`notaboom1/insar-monitor-p04`, commit
`b0451326f56f55b766a503870244790ea002cb5e`.

Це окремий адаптер вбудованого рушія. Чинний
`processing/isce2.py`, який викликає topsStack через Bash, залишається для
еталонного порівняння. Новий адаптер викликає `process_stack` безпосередньо в
процесі Python і не запускає зовнішні програми.

## Де підключити

1. Додати зібраний `isce2-s1` у приватне середовище застосунку.
2. Скопіювати `integration/isce2_embedded.py` до
   `src/insar_monitor/processing/isce2_embedded.py`.
3. У диспетчері обробки додати явний ідентифікатор рушія `isce2-s1`.
4. Викликати його з фонового обробника. HTTP-обробник створює завдання і повертає
   його ідентифікатор; важка SAR-обробка не виконується всередині запиту.

Файл не змінює маршрути, GUI, базу даних, попередній адаптер або історичні
результати автоматично. Підключення до конкретного диспетчера робиться в коді
наявного застосунку.

## Підготовка та ідентичність рушія

Потрібно повторно виконати наявний `prepare_inputs` з новою конфігурацією рушія.
Маніфест із `engine.name = ISCE2` не можна просто передати новому адаптеру:
він буде відхилений із `ENGINE_MISMATCH`.

```python
from dataclasses import asdict
import json
from isce2_s1 import __version__
from isce2_s1.pipeline import PairConfig

config = PairConfig(
    swath="IW2",
    polarization="VV",
    backend="native",
    coregistration="esd",
    looks=(3, 7),
    unwrap=True,
)

# Значення надходить із довіреної конфігурації релізу застосунку, наприклад
# SHA-256 встановленого дистрибутива wheel. Не копіюйте його зі стороннього запиту.
release_digest = application_release_config["isce2_s1_wheel_sha256"]

request["engine"] = {
    "name": "isce2-s1",
    "version": __version__,
    "build_digest": release_digest,
}
request["parameters"] = {
    "isce2_s1": json.loads(json.dumps(asdict(config))),
    "export_mintpy": True,
    "connections": 2,
}

prepared = prepare_inputs(request, asset_root, selected_plan)
```

`connections` задає кількість наступних дат для ребер часової мережі. Конфігурація
`PairConfig`, запит HDF5-експорту і мережа входять у канонічний хеш підготовки.
Працівник відхиляє параметри, які відрізняються від підготовлених. Якщо потрібна
підмножина burst, спочатку підготуйте саме цей повний набір: адаптер не скорочує
обсяг уже схваленого маніфесту через `selected_bursts`.

Адаптер перевіряє `preparation_id` тим самим способом, що і наявний модуль:
SHA-256 від JSON без `preparation_id`, з `ensure_ascii=False`, сортуванням ключів,
компактними роздільниками та забороною NaN. Попередній маніфест не змінюється.

`expected_build_digest` порівнюється з довіреним pin застосунку. Адаптер не
стверджує, що може відновити хеш wheel із розпакованих файлів: перевірка
встановлення релізного пакета належить інсталятору/збирачу застосунку.

## Виклик із worker

```python
from insar_monitor.processing.isce2_embedded import execute_embedded_stack

record = execute_embedded_stack(
    prepared,
    acquisition_paths={
        "acquisition-id-1": {"safe": first_safe, "orbit": first_poeorb},
        "acquisition-id-2": {"safe": second_safe, "orbit": second_poeorb},
    },
    asset_root=asset_root,
    dem_file=ellipsoidal_dem,
    work_directory=new_run_directory,
    config=config,
    expected_build_digest=release_digest,
    export_mintpy=True,
    progress=report_progress,
    cancelled=cancellation_token,
)
```

Ключі `acquisition_paths` мають точно відповідати підготовленим acquisition ID.
Для кожного входу потрібен явний POEORB. Адаптер перевіряє його хеш, супутник,
часове покриття і зв'язок через `compatible_orbit_ids`. Restituted orbit або
автоматичний перехід на орбіти з annotation тут не допускаються, оскільки
наявний контракт програми вимагає precise orbit.

Вибраний `master_acquisition_id` зберігається і перетворюється на `YYYYMMDD`
для `process_stack`. Адаптер не замінює його найпершою датою. У результаті
зберігається відображення acquisition ID → дата, scene ID, absolute orbit,
підготовлений порядок burst і використані orbit ID.

## Прив'язка до реальних байтів

`asset_root` є обов'язковим. Для всіх заявлених ресурсів повторно перевіряються
`size_bytes`, `sha256`, `verified_size_bytes` і `verified_sha256`.
Шляхи залишаються відносними до цього кореня.

Фактично спожиті `manifest.safe`, annotation XML і measurement TIFF мають
збігатися за хешем із підготовленими ресурсами відповідного типу. SAFE перевіряється
також за супутником, IW/swath, поляризацією, relative orbit, напрямком, часом і
кількістю burst. Самого збігу назв або дати недостатньо.

Якщо burst2safe зібрав новий TIFF із кількох вихідних файлів, хеші вихідних файлів
не доводять ідентичність нового TIFF. Такий вхід отримує `STAGED_SAFE_NOT_BOUND`.
Потрібен новий явний запис підготовки для зібраних артефактів або окремо
реалізований і перевірений контракт збірки. Адаптер не вигадує цей зв'язок.

Наприкінці виконання ресурси перевіряються повторно, включно з масками та DEM,
які були застосовані до геометрії. Зміна вхідних байтів дає `INPUT_CHANGED`.

## DEM та маски

Адаптер приймає географічний GeoTIFF EPSG:4326 з явним WGS84 ellipsoidal height
у метрах, grid, pixel convention і NoData. Підготовлений ортометричний DEM,
невиконане `h = H + N` або геоїдна поправка відхиляються. Спочатку виконайте
конверсію і підготуйте результат окремо.

Наявний `prepare_inputs` вимагає `VALID_SAMPLE` mask, тому адаптер її фактично
споживає. Підтримуються `VALID_SAMPLE`, `WATER`, `GEOMETRIC_SUPPORT` та
`USER_EXCLUSION`, якщо вони мають ту саму географічну сітку і явні різні
значення `valid`, `invalid`, `nodata`.

Комірки, виключені будь-якою маскою, перетворюються на NoData у робочому DEM.
Вихідні DEM і маски не змінюються. Геометрична інтерполяція потребує чотирьох
допустимих сусідніх комірок, тому межа маски застосовується консервативно.
Порядок рядків маски узгоджується з нормалізованими широтами DEM.
Невідомі значення маски, інша сітка або pixel convention відхиляються.

Це географічні маски підготовки. Вони не замінюють пер-піксельну valid-sample
маску SLC з SAFE: обидві умови мають виконуватися. Для інших форматів масок
потрібен окремий явний перетворювач із перевірками.

## Вихід і наступний SBAS-етап

`embedded-host-execution.json` містить ідентичність підготовки, конфігурацію,
джерела, застосовані маски, стан і посилання на маніфест рушія. Він не є
topsStack execution record. Не передавайте нові результати старому
`verify_stack_outputs`, який очікує інший набір файлів і run scripts.

Для SBAS використовуйте шляхи з `record["exports"]`: кожен reference burst
має власний набір `ifgramStack.h5` / `geometryRadar.h5` на спільній геометрії.
Вхід нового SBAS-модуля повинен перевіряти datasets, одиниці, знак фази,
reference date і маски. Незалежні burst-сітки не можна автоматично склеювати
в одну часову серію.

Успішне виконання зберігає `scientific_readiness = NOT_VALIDATED` і
`scientific_acceptance = false`. Підключення рушія та завершений розрахунок
не змінюють науковий статус проєкту без окремих перевірок.

## Перевірки адаптера

`tests/test_host_adapter.py` перевіряє admission, канонічний хеш, конфігурацію,
master/date mapping, прив'язку SAFE/EOF/DEM, застосування маски та зміну файлів.
Виклик числового рушія ізольований лише в цих контрактних тестах. Реальний
синтетичний SAFE-to-stack шлях перевіряється основними end-to-end тестами пакета.
Це не підтвердження роботи на реальних супутникових сценах або Windows.

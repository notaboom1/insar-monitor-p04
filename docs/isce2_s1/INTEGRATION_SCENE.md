# Вбудований scene worker для insar-monitor

Новий адаптер знаходиться в `integration/isce2_scene_embedded.py`. Його слід
додати поруч із `integration/isce2_embedded.py` до
`insar_monitor/processing/`. Він використовує перевірки вже підготовлених
single-swath input manifests і викликає **один** `process_scene_stack` для
спільного географічного результату. Наявний ISCE2 adapter та попередній embedded
adapter не змінюються.

## Дані, які передає host

- `preparation_manifests`: `{ "IW1": manifest1, "IW2": manifest2, ... }`.
  Кожен manifest створений наявним preparation pipeline для відповідної
  підсмуги та engine `isce2-s1` із фактичним release digest.
- `acquisition_paths`: `{ swath: { acquisition_id: { "safe": path, "orbit": path } } }`.
  SAFE-шляхи різних підсмуг можуть бути різними. Адаптер не збирає штучний SAFE
  і не переписує перевірені файли.
- `asset_root`: один каталог перевірених assets або `{ swath: root }`.
- `dem_file`: фактичний підготовлений еліпсоїдальний GeoTIFF.
- `expected_build_digest`: pin із довіреної release-конфігурації host, а не
  значення, автоматично скопійоване з вхідного manifest.
- Явні `PairConfig`, `GeoGrid`, `MosaicConfig` для створення scene request.

Параметри `isce2_s1` у кожному старому preparation мають відповідати спільному
`PairConfig` після `replace(config, swath=name)`. Параметр `export_mintpy` та
`connections` також мають узгоджуватися. Старий engine identity `ISCE2` не
перейменовується у процесі виконання: preparation слід створити для фактично
вибраного нового engine.

## Створення контрольованого scene request

```python
from isce2_s1.pipeline import PairConfig
from isce2_s1.mosaic import GeoGrid, MosaicConfig
from insar_monitor.processing.isce2_scene_embedded import (
    prepare_scene_request,
    execute_embedded_scene_stack,
)

config = PairConfig(unwrap=True, coregistration="esd", memory_limit_mb=2048)
grid = GeoGrid(west=30.0, north=50.0, x_step=0.0003, y_step=-0.0003,
               width=1000, height=1000)  # замінити на фактичну AOI
mosaic = MosaicConfig(memory_limit_mb=2048, require_connected=True)

request = prepare_scene_request(
    preparation_manifests,
    config=config,
    grid=grid,
    mosaic_config=mosaic,
    expected_build_digest=trusted_release_digest,
    export_mintpy=True,
    atmospheric_files=atmospheric_files_or_none,
    qualification_policy=qualification_policy_or_none,
)

# Зберегти request як незмінну частину host job перед його запуском.
result = execute_embedded_scene_stack(
    request,
    preparation_manifests=preparation_manifests,
    acquisition_paths=acquisition_paths,
    asset_root=asset_root,
    dem_file=prepared_dem,
    work_directory=new_work_directory,
    expected_build_digest=trusted_release_digest,
    atmospheric_files=atmospheric_files_or_none,
    qualification_policy=qualification_policy_or_none,
    qualification_evidence=qualification_evidence_or_none,
    progress=job_progress_callback,
    cancelled=job_cancellation_token,
)
```

`prepare_scene_request` прив'язує підготовлені ідентифікатори до конкретної
сітки, mosaic-настройок, параметрів обробки, карт атмосфери та qualification
policy. Він повертає `scene_preparation_id`, обчислений із canonical JSON.
Статус `PARAMETERS_BOUND` означає зв'язування параметрів. Виконання SAR ще не
відбулося. У worker не потрібно вручну витягувати та переосмислювати настройки:
вони відновлюються з цього request і повторно звіряються з preparation.

Карти атмосфери прив'язуються за SHA-256 дескриптора і **всіх** NPY-залежностей,
якщо JSON містить зовнішні масиви. Зміна NPY при незміненому JSON також
інвалідовує request. Вхідні файли читаються локально; завантаження або
мережевий пошук даних відсутні.

## Що перевіряється перед обробкою

Worker перевіряє canonical preparation ID, engine version/release digest,
настройки, кожний заявлений source asset, фактичні SAFE annotations,
measurement TIFF та manifest, precise orbit EOF і його часову сумісність.
Кожний файл, з якого обчислюється результат, прив'язаний до фактичних байтів
за SHA-256. Після завершення ці hashes перевіряються ще раз.

Усі підсмуги повинні мати однакові фактичні epoch dates, master date,
platform, absolute orbit, relative orbit, напрямок проходу та polarization.
Для одного acquisition використовується той самий precise EOF за вмістом.
Різні acquisition ID у single-swath manifests допустимі: адаптер зберігає
окремі ID-мапи та перевіряє спільні фізичні дати й орбіти.

DEM має бути однаковим за байтами, сіткою та вертикальним datum. Маски мають
бути однаковими за байтами **і семантикою**. Підтримуються існуючі явні
`VALID_SAMPLE`, `WATER`, `GEOMETRIC_SUPPORT`, `USER_EXCLUSION` маски.
Вони застосовуються через консервативну допустиму підтримку DEM; відсутні
пікселі не замінюються нульовою висотою. Непідтримане перетворення висот не
виконується неявно.

## Виконання і результати

Це worker-функція. Її слід викликати з job worker або фонового task, а не
виконувати тривале SAR-обчислення всередині HTTP request. Функція не запускає
subprocess, WSL, conda, старий topsStack executable чи додатковий GUI.

Повернений результат містить `scene_preparation_id`, первинні preparation ID,
`master_acquisition_ids`, `acquisition_dates`, перевірені source fingerprints,
застосовані маски, engine manifest та комбінований HDF5 export. Той самий
запис зберігається у `embedded-scene-host-execution.json`.

Стан `COMPLETED` означає фактичне завершення engine і повторну перевірку
вхідних bytes. Scientific acceptance залишається окремим обмеженим висновком
qualification evaluator. Вона потребує явних exact-run evidence, визначених
до запуску числових критеріїв та окремого Windows execution evidence. Адаптер
не переносить цей висновок на старий ISCE2 adapter, інші сцени чи невказані
можливості.

Новий результат слід передавати host SBAS-шару через `result["exports"]`.
Старий `verify_stack_outputs`, який очікує файлову структуру topsStack, не
повинен автоматично приймати цей новий контракт за іменами файлів. GUI/job
виклик нового worker та приймання його HDF5-контракту залишаються точками
інтеграції host; runtime-модуль і перевірки входів уже реалізовані.

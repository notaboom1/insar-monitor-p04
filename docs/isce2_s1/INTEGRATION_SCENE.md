# Вбудований scene worker для insar-monitor

Адаптер знаходиться в `src/insar_monitor/processing/isce2_scene_embedded.py`.
Desktop worker викликає його через `scene_sbas` або `scene_ps`: один app job
перевіряє підготовлені manifests, запускає один `process_scene_stack` для
спільного WGS84 grid, а тоді передає географічний HDF5 у native SBAS або
спільний geographic PS stack у native PS. Per-burst SAFE маршрути залишаються
доступними окремо.

## Дані, які передає host

- `preparation_manifests`: `{ "IW1": manifest1, "IW2": manifest2, ... }`.
  Кожен manifest створений наявним preparation pipeline для відповідної
  підсмуги та engine `isce2-s1` із фактичним release digest.
- `acquisition_paths`: `{ swath: { acquisition_id: { "safe": path, "orbit": path } } }`.
  SAFE-шляхи різних підсмуг можуть бути різними. Адаптер не збирає штучний SAFE
  і не переписує перевірені файли.
- `asset_root`: один каталог перевірених assets або `{ swath: root }`.
- `dem_file`: фактичний підготовлений еліпсоїдальний GeoTIFF.
- `expected_build_digest`: app обчислює локально за встановленим ISCE2-S1
  fingerprint, PS engine та критичними desktop host-модулями. Його значення доступне в
  `/api/capabilities` як `scene_preparation.engine_build_digest`; prep manifests
  мають бути створені для цього digest у `engine.build_digest`.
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

Scene HDF5 тепер містить точний UTC instant кожної SAFE епохи та hash-bound
географічний `geometry_time_contract`: pixel-centre transform, measured
latitude/longitude, LOS angles, units, NoData/mask semantics і component datum.
Кожен subswath звіряє власний instant із SAFE; спільна часова вісь використовує
точний instant першого вибраного swath, а per-swath instants лишаються у scene
manifest/request. Native SBAS нормалізує календарний reference epoch до цього
instant; PS використовує exact elapsed seconds, якщо контракт їх містить.
Native SBAS повторно перевіряє цю геометрію проти grid, а observation CSV бере
координати з прив'язаного `geometryRadar.h5`. PS використовує той самий контракт,
WGS84 координати і стабільні global pixel IDs.

Для `scene_ps` поле `ps_points` явно обмежує AOI/window та stride до створення
PS stack. Це зменшує дисковий обсяг та дозволяє спільно з PS tiling оцінити
ресурсний бюджет до запуску. Reference ID має бути в межах вибраної grid і
stride; engine ще перевіряє, що ця точка фактично має необхідні вимірювання.

Resume повторно використовує лише повністю committed scene manifest та
hash-перевірені артефакти/джерела. Перерваний до commit scene етап вимагає нового
job, бо процесор не має внутрішнього resumable checkpoint. Native SBAS/PS
зберігають свої чинні окремі checkpoint правила.

`COMPLETED` означає структурне завершення computation. Scientific readiness
залишається `NOT_VALIDATED`; передача до валідатора окремо потребує реального
SAFE набору з двома чи більше bursts, AOI/grid, перевірених контрольних точок і
точного Windows package/commit acceptance evidence.

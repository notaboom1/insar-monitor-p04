# Native Desktop 0.2: інтегрований обчислювальний модуль

Цей документ описує поточний інкремент 0.2.0. Контракт SBAS 0.1.0 і звіти попередніх версій збережені як історичні. Версія основного Python-пакета `insar-monitor` залишається 0.3.0; це окремий номер від Native Desktop/SBAS.

## Що входить

Один локальний профіль застосунку з інтерфейсом у браузері, чергою задач, окремим обчислювальним процесом, Sentinel-1 SLC-процесором, SBAS-ядром, незалежним PS-ядром, поправками та переглядом результатів. Користувацький Windows-комплект містить власний CPython і чисельні бібліотеки. WSL, Ubuntu, MATLAB, conda, Docker, окрема інсталяція MintPy або ISCE2 для цих маршрутів не потрібні.

Профіль `local_desktop` вибраний на прямий запит користувача. Він не змінює погоджену архітектуру майбутнього серверного розгортання PostgreSQL/PostGIS + Celery/RabbitMQ. Локальна файловa черга не видається за реалізацію цих серверних сервісів.

| Попередня межа 0.1 | Що реалізовано у 0.2 | Що залишається фактичною передумовою |
|---|---|---|
| Лише готові unwrapped IFG | Інтегровані `safe_sbas` і `safe_ps`: SAFE, orbit, DEM, common-reference coregistration, IFG і подальша інверсія | Локальні Sentinel-1 IW SLC SAFE, коректні орбіти, еліпсоїдальний DEM; це не фокусування сирої Level-0 телеметрії |
| Немає поправок | Виконувані atmosphere/ionosphere/DEM/orbit/solid-Earth-tide моделі, manifest builder, HDF5-контракт та застосування у workflow | Реальні необхідні поля, геометрія, час і походження; відсутня поправка не стає нульовою |
| PS окремий | Вбудоване незалежне PS-ядро та SAFE → PS адаптер | Повна функціональна/числова відповідність StaMPS не встановлена |
| 256 епох / 512 IFG | Динамічні byte/index budgets, sparse LSMR, точні вибрані дисперсії | Пам'ять, диск, чисельна обумовленість і заданий обсяг роботи залишаються обмеженими ресурсами |
| Імпорт до 2 млн IFG×піксель | Потоковий імпорт усієї сітки ISCE та читання/запис 2D блоками | Неприпустимо великий HDF5 storage chunk відхиляється до декомпресії |
| Продуктивність повної сцени не виміряна | Повна prepared-IFG сітка Fernandina 102×450×600 розрахована і перевірена | Це один реальний набір, не оцінка всіх повнорозмірних Sentinel-1 SLC стеків |
| Немає GUI/черги/installer wiring | Локальний UI, worker jobs, cancel/resume, журнал, карта/часовий ряд; per-burst SAFE і зведені geographic scene → SBAS/PS jobs; Windows packaging | Реальний multi-burst scene та Windows package acceptance ще мають бути виконані на даних і точному commit |

## Запуск користувачем

Після встановлення Windows-комплекта запустити **InSAR Monitor Desktop** з меню Start. Launcher використовує лише приватний runtime з каталогу програми. Інтерфейс відкривається у стандартному браузері на `127.0.0.1` з випадковим портом; це локальна адреса.

1. Натиснути **Відкрити приклад Fernandina · справжні дані**, щоб заповнити форму фактичним bundled crop. Дані мають CC-BY attribution. Це підготовлені вимірювання, а не генератор синтетичної сцени.
2. Натиснути **Додати до черги**. Після завершення відкрити результат.
3. Натиснути піксель на карті для часового ряду. Карта показує LOS у мм/рік; додатний знак означає рух до супутника. Для per-burst SBAS це радарна сітка; scene SBAS використовує спільну WGS84 сітку та перевірений geometry lookup.
4. Для своїх даних вибрати потрібний маршрут і локальні файли. Файли не надсилаються в інтернет.
5. Для завершення застосунку натиснути **Завершити роботу**. Закриття вкладки саме по собі не є командою скасувати обчислення.

За замовчуванням задачі лежать у `%LOCALAPPDATA%\InSARMonitorDesktop\jobs`. Інсталяційний каталог і каталог результатів розділені. Жоден обчислювальний маршрут не перезаписує вхідні дані або наявний продукт.

Компоненти, що працюють з каталогом ASF або зовнішніми даними у старому серверному профілі, залишаються окремими маршрутами. Native Desktop не робить прихованих повних завантажень сцен і не потребує Earthdata-пароля для локального прикладу.

## API для наявної програми

```python
from insar_monitor.processing.native_pipeline import validate_native_job, run_native_job

checked = validate_native_job(specification)
result = run_native_job(
    checked,
    new_output_directory,
    progress=lambda event: host_progress(event),
    cancel=lambda: host_job_cancelled(),
)
```

`validate_native_job` повертає нормалізований запит. `run_native_job` повторно перевіряє його та виконує реальні алгоритми. Запуск має відбуватися у worker-процесі, не всередині HTTP handler або GUI thread.

Успіх має `schema_version="insar-native-job-result/1"`, `state="COMPLETED"`, список `products` і фінальний `job.json`. `products[].directory` є шляхом відносно output. Для помилки/скасування записується `failure.json`; відсутність фінального receipt означає незавершений продукт. Scientific status не виводиться з exit code.

### Prepared SBAS

```json
{
  "schema_version": "insar-native-job/1",
  "kind": "sbas",
  "input": "C:\\InSARData\\prepared.h5",
  "input_format": "native",
  "timeout_seconds": 3600,
  "parameters": {
    "reference_pixel": [188, 95],
    "reference_epoch": "2014-12-13",
    "uncertainty_mode": "residual_iid",
    "component_policy": "same_reference",
    "coherence_min": 0.3,
    "tile_rows": 8,
    "tile_columns": 128,
    "max_tile_bytes": 134217728,
    "store_residuals": true,
    "store_covariance": false,
    "correction_files": []
  }
}
```

Reference у прикладі відповідає повній Fernandina-сітці. Для bundled 32×32 crop це `[16,16]`. Для іншої сцени потрібно вибрати власний reference, а не переносити ці координати.

`input_format="mintpy"` читає `ifgramStack.h5` і переводить phase/sign/unit за явним контрактом. MintPy при цьому не запускається. `uncertainty_mode="provided"` потребує коваріації для того самого target-minus-reference контрасту; її не можна мовчки перенести до іншого reference.

### Prepared PS

```json
{
  "schema_version": "insar-native-job/1",
  "kind": "ps",
  "input": "C:\\InSARData\\ps_stack.h5",
  "parameters": {
    "reference_point_id": 1234,
    "max_working_memory_mb": 4096
  }
}
```

PS-вхід: canonical HDF5/NPZ або `stack.json` із локальними memmapped `.npy`. Потрібні wrapped phase, метричні координати, дати, DEM phase sensitivity, wavelength, reference epoch і amplitude або явно обчислена amplitude dispersion. `reference_point_id` означає реальний ID у вхідному файлі. Окремі просторові компоненти мають окремий datum.

Параметри selection/unwrap/estimation приймаються вкладеними об'єктами `PipelineConfig.from_dict`. Орбітальна площина PS потребує явно заданих стабільних controls. Файл зі StaMPS можна перетворити canonical importer із явною фазовою конвенцією та геометрією; це імпорт даних, не запуск MATLAB.

### Sentinel-1 SAFE → SBAS або PS

Обов'язкові поля: `acquisitions`, `dem`, `reference_date`, `pair_config`, `bursts`.

```json
{
  "schema_version": "insar-native-job/1",
  "kind": "safe_sbas",
  "acquisitions": [
    {"safe": "C:\\InSARData\\date1.SAFE", "orbit": "C:\\InSARData\\date1.EOF"},
    {"safe": "C:\\InSARData\\date2.SAFE", "orbit": "C:\\InSARData\\date2.EOF"}
  ],
  "dem": "C:\\InSARData\\ellipsoidal_dem.npz",
  "reference_date": "20240101",
  "connections": 2,
  "pair_config": {
    "swath": "IW2",
    "polarization": "VV",
    "coregistration": "esd",
    "backend": "auto",
    "looks": [3, 7],
    "unwrap": true
  },
  "bursts": {
    "0": {"parameters": {
      "reference_pixel": [100, 100],
      "reference_epoch": 0,
      "uncertainty_mode": "residual_iid"
    }}
  }
}
```

Це шаблон структури, не набір справжніх шляхів або рекомендований reference. Додайте конфігурацію для **кожного** фактично обробленого burst. Дати і burst IDs беруться з ваших SAFE. `orbit` можна опустити, якщо потрібні вектори вже присутні у SAFE і покривають обробку, або якщо auto-POEORB прапорець явно просить підготувати їх у worker. Для SAFE без окремого EOF можна задати `auto_fetch_precise_orbits: true`; Desktop checkbox створює це поле, а CLI вимагає окреме підтвердження:

```powershell
insar-monitor run-native-job work\safe-job.json --output-dir work\native-result --confirm-auxiliary-downloads
```

Worker отримує POEORB з офіційного ESA STEP, перевіряє платформу та часовий coverage, зберігає ZIP/EOF і hash-bound manifest поза native output, а потім повторює повний геометричний preflight. Resume перевіряє та використовує той самий manifest і EOF. Sentinel SAFE не завантажуються. Поки EOF не отриманий і не зафіксований, такий job не можна preregister-ити; для frozen protocol спершу задайте явні orbit paths.

SAFE має бути розпакованою директорією. Для однієї підсмуги/поляризації перевіряються спільна платформа, напрямок і relative orbit, різні acquisition dates та геометричне покриття. Слайси однієї дати не стають новими епохами. Формування повної сцени з довільних same-date slices або всіх IW1/IW2/IW3 тут не виконується.

`coregistration="esd"` потребує придатного overlap. `geometry` є явною альтернативою для геометричного суміщення; невдалий ESD не змінюється на неї мовчки. DEM має WGS84 ellipsoidal height. Ортометричний DEM без реального geoid перетворення не підміняється еліпсоїдальним.

Для `safe_ps` встановити `kind="safe_ps"`, `pair_config.unwrap=false`, а кожний burst записати у формі:

```json
{
  "parameters": {
    "reference_point_id": 100100,
    "max_working_memory_mb": 4096
  },
  "points": {
    "window": [0, 1000, 0, 1000],
    "stride": [2, 2]
  }
}
```

`point_id=row*full_width+column` належить **повній common-reference SLC сітці**, до multilooking. Указаний reference мусить потрапити до явного window/stride і мати потрібні спостереження. Жодного прихованого thinning немає. Вхід PS створюється з фактичних coregistered SLC, геометричної фази, signed baseline, range/incidence і координат WGS84. Правильність знака перевірена окремою геометричною похідною та тестами відомих зміщень.

### Зведений geographic scene → SBAS або PS

Для кількох bursts/swaths виберіть `scene_sbas` або `scene_ps` та вставте повний job JSON у розділ **Повний опис задачі**. Кожний swath має власний preparation manifest і exact map шляхів `{acquisition_id: {safe, orbit}}`; `asset_root` може бути спільним або окремим каталогом на swath. Одна сцена вимагає однакових UTC дат, master, DEM, datum і mask semantics на всіх swaths. Точний instant кожного swath зв'язується з SAFE; вісь зведеного продукту використовує instant першого swath у впорядкованому списку (`IW1`, `IW2`, `IW3`), а інші instants залишаються в замороженому scene request. `grid` є явним `isce2_s1.mosaic.GeoGrid` із WGS84 pixel centres; задайте його так, щоб він охоплював потрібне зведене AOI, бо застосунок не виводить AOI автоматично.

Перед створенням manifests отримайте точний digest цього desktop build із `/api/capabilities.scene_preparation.engine_build_digest` і запишіть його у кожний manifest як `engine.build_digest`. Preflight перевірить digest, конфігурації, дату/мережу, grid і ресурсний бюджет; сам worker повторно перевірить фактичні SAFE, EOF, DEM, masks та source hashes. Example нижче показує форму `scene_sbas`; шляхи, reference та grid треба замінити своїми:

```json
{
  "schema_version": "insar-native-job/1",
  "kind": "scene_sbas",
  "timeout_seconds": 86400,
  "preparation_manifests": {
    "IW1": "C:\\data\\prep\\IW1.json",
    "IW2": "C:\\data\\prep\\IW2.json"
  },
  "acquisition_paths": {
    "IW1": {
      "acq-20240101": {"safe": "C:\\data\\IW1\\20240101.SAFE", "orbit": "C:\\data\\20240101.EOF"},
      "acq-20240113": {"safe": "C:\\data\\IW1\\20240113.SAFE", "orbit": "C:\\data\\20240113.EOF"}
    },
    "IW2": {
      "acq-20240101": {"safe": "C:\\data\\IW2\\20240101.SAFE", "orbit": "C:\\data\\20240101.EOF"},
      "acq-20240113": {"safe": "C:\\data\\IW2\\20240113.SAFE", "orbit": "C:\\data\\20240113.EOF"}
    }
  },
  "asset_root": "C:\\data\\prepared-assets",
  "dem": "C:\\data\\prepared-assets\\dem.tif",
  "pair_config": {"swath": "IW1", "polarization": "VV", "coregistration": "geometry", "unwrap": true},
  "grid": {"west": 30.0, "north": 50.0, "x_step": 0.0003, "y_step": -0.0003, "width": 1000, "height": 1000},
  "mosaic_config": {"memory_limit_mb": 2048, "minimum_overlap_samples": 64},
  "connections": 2,
  "parameters": {"reference_pixel": [500, 500], "reference_epoch": "20240101", "uncertainty_mode": "residual_iid"}
}
```

For `scene_ps`, use `kind="scene_ps"`, at least four dates, PS `parameters.reference_point_id` (global common-grid ID), `ps_execution`, and `ps_points` in the top-level request. `ps_points` is `{"window": [row_start,row_stop,column_start,column_stop] or null, "stride": [dy,dx]}`; window limits are half-open. Window and stride are part of the frozen scene request and resource estimate. `scene_sbas` and `scene_ps` both export one common geographic grid; the scene processor measures cross-burst/swath phase ties and preserves disconnected component labels rather than inventing a gauge.

Scene export carries exact SAFE UTC instants, measured WGS84 lookup arrays, LOS-angle geometry, NoData/masks and component datum into native products. For `scene_sbas`, `parameters.reference_epoch` may be a `YYYYMMDD` label or an exact UTC instant; preflight resolves it to the exact instant stored in the geometry/time contract. SBAS map clicks and CSV exports resolve the selected row/column through the hash-bound geometry asset. `scene_ps` stores the same WGS84 coordinates with global grid point IDs and uses bound exact UTC instants when calculating elapsed years; stacks without an exact-time contract retain calendar-day timing. Resume may reuse a complete verified scene stage; an interruption before its commit requires a new job.

## Поправки

Докладні формули, вхідний manifest та незалежні чисельні перевірки наведено в `NATIVE_SBAS_CORRECTIONS_UK.md`.

```text
insar-native-sbas build-correction manifest.json new-correction.h5
```

Builder приймає `import-los-delay`, `zenith`, `ionosphere`, `dem-error`, `orbital-ramp`, `tides`. Поправка містить точний hash цільового стеку, dates/pairs/grid, одиниці, sign, provenance, effect ID і стан невизначеності. Просторове та часове референсування явно записані. Повторне віднімання того самого ефекту відхиляється, включно з total troposphere разом із wet/dry.

- Атмосфера: імпорт фактичного LOS delay або secant mapping наданого zenith delay. Від'ємний LOS delay ERA5 не проєктується вдруге через incidence.
- Іоносфера: split-spectrum із фактичних розгорнутих subbands, їхніми frequencies, спільним фазовим datum та явним статусом integer cycles. Це не автоматичне відновлення відсутніх subbands.
- DEM: спільна оцінка за signed baselines, range/incidence і явною часовою моделлю. Якщо DEM-похибка невіддільна від часової моделі, модель відхиляється за rank/conditioning.
- Орбіта: оцінка plane/ramp за явними controls; рух усієї сцени не оголошується орбітальною похибкою автоматично.
- Припливи: IERS solid-Earth body-tide kernel через pyTMD, усі ECEF/ENU компоненти і проєкція LOS. Потрібні точні UTC instants, UT1−UTC, TT−UT1, висоти, LOS і фактичні Sun/Moon vectors із походженням. Ocean loading, pole tide та довільна повна геодезична модель припливів цим одним kernel не замінюються.

За відомої незалежної зовнішньої дисперсії формуються й додаються повні корельовані IFG covariance після referencing. Незалежність від спостережень і від інших поправок є явною умовою. За невідомої або оціненої з тих самих спостережень похибки workflow повертає виправлені оцінки, але приховує formal std/C як `NaN`, крім детермінованого нуля gauge. Inferential `networkChiSquare` і `velocityChiSquare` також залишаються `NaN`; `dof` та `velocityDof` явно позначені як номінальні observation-minus-design-rank counts, без удаваного врахування fitted correction DOF. Scope: `UNQUANTIFIED_CORRECTION_UNCERTAINTY`. Це не твердження, що похибка поправки дорівнює нулю.

## Великі стеки та ресурси

Фіксовані caps 256/512 і importer cap 2 млн елементів прибрані. `StackReader.read_window(y0,y1,x0,x1)` і `NativeStackWriter.write_window(...)` працюють 2D блоками. Writer публікує HDF5 лише після повного впорядкованого покриття; incomplete/cancelled input не стає завершеним стеком.

Керуйте `max_input_bytes`, `max_output_bytes`, `max_header_bytes`, `max_tile_bytes`, `max_solver_bytes`, `max_covariance_bytes`, `max_covariance_solves`, `solver_max_iterations`, `timeout_seconds`. Це budgets, а не гарантія верхньої межі OS RSS. Runtime, HDF5/BLAS і native allocators мають додаткову пам'ять. Великий storage chunk потребує repacking або достатнього budget.

Для великих мереж `solver_backend="auto"` вибирає sparse path. LSMR оцінює timeseries без dense M×N design. Дисперсії обчислюються перевіреними unit-RHS solves; випадковий diagonal estimator не застосовується. Full temporal covariance потребує N² storage і доступного solver/output budget; diagonal output не видається за повну covariance. Корельована M×M input covariance зберігає off-diagonal terms і використовує явний bounded dense fallback.

`condition` має опис методу в `CONDITION_KINDS`: для sparse це консервативна graph bound, для малих dense мереж SVD. Нульові спостереження не приховують проблемну мережу. Rank/connectivity визначаються за структурою retained edges.

## Перевірена продуктивність та точність порівняння

Фактичний повний prepared Fernandina input: 36 епох, 102 IFG, 450×600. Повний імпорт: 16.23 s. Повний SBAS run: 178.760 s; весь benchmark із перевіркою: 179.045 s; peak RSS: 225652736 bytes; output: 108722698 bytes. Звіт: `reports/native-sbas-scale-20261130/full-grid-benchmark.json`.

Результат: 178894 SOLVED, 1 REFERENCE_ANCHOR, 41674 NO_DATA, 49431 DISCONNECTED, 0 ILL_CONDITIONED. Фінальний продукт пройшов hash/receipt verification. Source/target hashes записані у звіті.

Порівняння з frozen official MintPy kernel охоплює 32×32 контрольний фрагмент, 1024 пікселі, 36 епох. Маски/кількості retained IFG збігаються; максимальна різниця 4.378796023690734e-10 m при atol=1e-7 m. Повний raster run перевірений виконанням та integrity; upstream oracle не поширюється автоматично на кожний піксель поза фрагментом.

Реальний ERA5 regression input додано окремо. Його часові й просторові контрасти та скоригований timeseries перевірені незалежною арифметикою. Це не перевірка фізичної точності метеомоделі.

## Чесний статус готовності

Фінальний локальний тестовий прогін: **1656 passed, 7 skipped, 8 subtests passed**
на Python 3.14.10/Linux. Пропущені 2 live ASF перевірки та 5 Windows-only
перевірок. Реальний cross-build створив Setup.exe 61474945 bytes і portable ZIP
99857628 bytes. У payload 6485 файлів і 273 AMD64 PE binaries; archive hashes
та статична наявність несистемних DLL перевірені. Фактичні звіти:
`reports/native-desktop-20261130/validation.json` та
`reports/native-desktop-windows-20261130/`.

`COMPLETED` означає завершене обчислення. `INTEGRITY_VERIFIED` означає відповідність файлів receipt/hash/schema. Жоден із цих статусів не означає `scientific_acceptance=true`.

Цей інкремент не встановлює повну feature parity з MintPy/ISCE2/StaMPS. Sentinel-1 processor має pairwise overlap ESD, per-burst outputs і консервативний quality-guided unwrap; це не повний topsStack NESD, не SNAPHU/ICU та не автоматичний cross-burst/cross-swath mosaic. Просторове і часове integer aliasing може залишатися невизначеним. Відмова на непридатному unwrapping не повинна бути перетворена на PASS.

Реальний SAFE end-to-end benchmark із незалежним processor, clean-Windows installer/GUI execution, документовані незалежні GNSS/leveling controls, reference stability та product-specific uncertainty acceptance залишаються обов'язковими перед заявою про повністю науково прийнятий продукт. Поточний `scientific_readiness` залишається `NOT_VALIDATED`. Перевірки, які не запускалися, позначаються `NOT_RUN`, не `PASS`.

## Для розробника

```text
python -m pip install -e ".[desktop,test]"
python -m insar_monitor.desktop
python -m insar_monitor.processing.native_sbas_cli run-job job.json --output-dir NEW_OUTPUT --progress-json
python -m pytest -q
```

Перевірений Python для нового native desktop profile: 3.14.10 на Linux. У Windows bundle включено офіційний CPython 3.14.10 для x86-64 та відповідні Windows wheels. Експлуатаційний Windows статус наведений окремо в build report. Рецепти і фактичні packaging outputs: `packaging/native_desktop/`, `scripts/build_native_desktop_windows.py`.

Точні build inputs, команди завантаження wheels/toolchain і повторного складання:
`NATIVE_DESKTOP_WINDOWS_BUILD_UK.md`. Приймання вже зібраного комплекту на Windows:
`python scripts/check_native_desktop_windows.py --bundle-dir C:\\PATH_TO_PAYLOAD --output-dir C:\\NEW_ACCEPTANCE_REPORT`.

Для source-level перевірок браузера є `scripts/browser_native_desktop_smoke.py`. Поточне середовище не дозволило запустити Chromium: системна відмова socket(), а cloud browser не мав доступу до loopback сервера. Візуальний/browser acceptance не заявляється. API/child-process/job/result checks виконуються окремо й наведені у validation report.

Workflow `.github/workflows/native-desktop-acceptance.yml` збирає та приймає пакети з точного commit SHA на `main`/`release/**`/`v*`; ручний запуск може задати `candidate_sha`. Build artifact, Windows checkout і evidence artifact використовують SHA, реально checkout-нутий build job. Це package/runtime acceptance, а не реальна multi-burst наукова валідація.

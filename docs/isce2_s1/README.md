> **Release 0.4.0.** Додано S1C/D 3-path RAW internal calibration (включно з 20-packet layout), перевірений за SHA offline LatestValCover AUX selector та fail-closed реальний corpus runner. Пояснення чотирьох release gates: [docs/RELEASE_GATES_UK.md](docs/RELEASE_GATES_UK.md). Повний Windows execution та IPF scene parity поки не підтверджені.

# ISCE2 S1 Embedded 0.3.0

Вбудований Sentinel-1 модуль для `insar-monitor-p04`: SAFE/EOF, TOPS та ESD,
спільна географічна сітка IW1/IW2/IW3, native ICU, маски рельєфу, атмосферна
корекція, RAW-декодування/фокусування з внутрішнім калібруванням, антенною
моделлю й радіометрією, часові діагностики та HDF5.

Пакет викликається всередині Python-процесу вашої програми. Кінцевий користувач
встановлює один застосунок із приватним Python, цим модулем і його залежностями.
Для виконання обробки не потрібні окремі ISCE2, SNAP, conda, WSL чи зовнішній
процесор. Компілятор і build tools використовуються під час збирання релізу.

У `dist/` передано Windows wheel і вихідний sdist. Фактично зібрана Windows x64
DLL, її source hashes, PE imports/exports та журнал компіляції знаходяться в
`prebuilt/windows-x86_64/`. DLL скомпільовано на Linux через Zig; native Windows
виконання має окремий автоматизований workflow і не позначене як виконане тут.
Докази проведених перевірок: `reports/VALIDATION_UK.md`.

## Реалізовані можливості

| Частина | Код і поведінка |
| --- | --- |
| SAFE/EOF | Потокове читання XML і TIFF, complex int16/float, burst valid samples, перевірка місії, орбіти, swath і поляризації. |
| Геометрія | Оригінальне C-ядро Hermite з ISCE2 2.6.5, WGS84, DEM, range-Doppler, контроль покриття та збіжності. |
| TOPS/ESD | Carrier, deramp/reramp, native complex sinc із Doppler; виміряні overlap-спостереження, поправка суміщення й повторна перевірка залишку. |
| Повна сцена | Burst і IW1/IW2/IW3 проектуються на одну задану GeoGrid; вимірюються фазові зв'язки перекриттів, виконується комплексне злиття. |
| Стек | Усі дати мають одну опорну геометрію; спільна мережа epoch/swath фазових поправок зберігає узгодженість ребер. |
| ICU | Перенесені C++ residue/tree/neutron/grass ядра ISCE3. Підтримуються residues, branch cuts і компоненти з незалежними фазовими відліками. |
| Великі мозаїки | ICU обробляє частини з перекриттями. Цілочисельні фазові зсуви перевіряються на перекриттях і циклах графа, результат зберігається через memmap. |
| Shadow/layover | DEM line-of-sight occlusion, локальна геометрія схилу, backface, local incidence та окремий unknown-mask із reason codes. |
| Атмосфера | Часово й просторово прив'язані поля slant/zenith delay; правильний знак і одиниці; dry/wet/total. Окремий API інтегрує рефрактивність 3D pressure/temperature/vapour уздовж променя. |
| RAW | Streaming Sentinel-1 ISP, BAQ/FDBAQ/Huffman, історія RANK/PRI, chirp, linear range compression, native backprojection на DEM із рухом супутника та обертанням Землі. |
| Внутрішнє калібрування | S1A/B PCC, Tx/Rx/TA/EPDN/APDN, TXH isolation, measured replica, PG drift, затримка й attenuation з RAW calibration packets та оригінальних AUX_INS/AUX_PP1. |
| Антена | EAP/AAP із AUX_CAL, комплексна фаза, фіксована element pattern при steering, attitude, явна підтримка LUT, часових інтервалів та receive window. |
| Радіометрія RAW | AUX Kabs і processing gain, фактична replica та апертура, RCS і beta0/sigma0/gamma0 з окремими масками та записаною моделлю нормування. |
| Сумісні числові режими | Окремі ISCE2 8-tap/8192-phase table sinc та runIon phase-only coherence; прямі тести з pinned pristine джерелами. |
| Часові діагностики | Окремі растри для фундаментальних циклів мережі. Невідомі component gauges не підганяються до нульового замикання. |
| Вихід | Комплексні масиви, coherence, unwrap/components, видимість, геометрія/ECEF, фазові поправки, hashes; один geographic MintPy HDF5 bundle на сцену/стек. |
| Науковий допуск | `scientific_acceptance` обчислюється за зафіксованою до запуску політикою, фактичними reference outputs, hashes та окремими доказами Windows-виконання. |

Це вибіркове портування потрібного Sentinel-1 workflow з новими переносними
компонентами. Портування ICU базується на ISCE3; воно не є заявою про тотожність
усіх реалізацій ICU/SNAPHU або всього framework ISCE2. SNAPHU backend до цього
пакета не входить. Карта походження: `docs/SOURCE_AUDIT.md`, `native/icu/UPSTREAM.md`
і `third_party/S1ISP_PROVENANCE.json`.

## Основний API: одна сцена, три swath

```python
from isce2_s1 import process_scene_stack, PairConfig, GeoGrid, MosaicConfig, CancellationToken

cancel = CancellationToken()

result = process_scene_stack(
    acquisitions=[
        {"safe": r"D:\InSAR\date1.SAFE", "orbit": r"D:\InSAR\date1.EOF"},
        {"safe": r"D:\InSAR\date2.SAFE", "orbit": r"D:\InSAR\date2.EOF"},
        {"safe": r"D:\InSAR\date3.SAFE", "orbit": r"D:\InSAR\date3.EOF"},
    ],
    dem=r"D:\InSAR\ellipsoidal_dem.npz",
    output_directory=r"D:\InSAR\runs\scene_stack_001",
    grid=GeoGrid(
        west=30.0004, north=50.9996,
        x_step=0.0008, y_step=-0.0008,
        width=1250, height=1250,
    ),
    swaths=("IW1", "IW2", "IW3"),
    reference_date="20250113",
    connections=2,
    config=PairConfig(
        polarization="VV", coregistration="esd", backend="native",
        looks=(3, 7), unwrap=True, unwrap_method="icu_tiled",
        unwrap_tile_shape=(1024, 1024), unwrap_overlap=64,
        terrain_visibility=True, memory_limit_mb=1024,
    ),
    mosaic_config=MosaicConfig(require_connected=True),
    export_mintpy=True,
    progress=lambda event: print(event),
    cancelled=cancel,
)

print(result["exports"])           # Єдиний ifgramStack.h5 / geometryRadar.h5.
print(result["temporal_closure"])  # Фактично обчислені цикли.
print(result["qualification"])    # Посилання на acceptance.json та scope.
```

Шляхи, дати та координати в прикладі потрібно замінити на дані завдання.
`west` і `north` означають **центр** верхнього лівого пікселя. Кроки задаються в
градусах EPSG:4326, `x_step > 0`, `y_step < 0`. DEM повинен містити WGS84
ellipsoidal heights у метрах, які відповідають висотній системі орбіти.

Для пари є `process_scene_pair(reference_safe, secondary_safe, dem, output,
grid=..., ...)`. Якщо ваша підготовка має різні SAFE для swath, `acquisitions`
може бути словником `{"IW1": [...], "IW2": [...], "IW3": [...]}`. Дати, платформи,
орбіти й поляризації між списками перевіряються; новий штучний SAFE не створюється.

`process_pair` і `process_stack` залишені як нижчі API для роботи на burst radar
grid. Для єдиного продукту AOI використовуйте `process_scene_*`.

### Перекриття, unwrap і маски

Фазове злиття потребує фактичної спільної підтримки. `require_connected=True`
відхиляє сцену, якщо перекриття не дозволяють визначити одну спільну фазову
компоненту. Явне `False` зберігає окремі компоненти та їх невизначені зсуви.
Воно не означає, що ці зсуви визначено.

`icu_tiled` є типовим методом pipeline. `max_unwrap_pixels` обмежує один native
виклик, а не загальну площу tiled-сцени. Розмір tile, RAM, тимчасовий диск,
кількість компонент і tile мають явні межі. `icu` залишає одне зображення на
один native виклик. `quality_guided` зберігається лише як явно обраний старий
обмежений метод; автоматичного fallback між алгоритмами немає.

Невиміряна видимість не перетворюється на clear. Маски `shadowMask`,
`layoverMask`, `visibilityUnknown` і `visibilityReason` супроводжують дані.
Коли перевірка видимості увімкнена, shadow/layover/unknown вилучаються з
допустимої підтримки. Геометрія HDF5 містить консервативне об'єднання масок
усіх ребер стеку. `terrain_ceiling_m` можна задавати лише як реальну зовнішню
межу рельєфу; максимальна висота невеликого DEM сама по собі такою межею не є.

### Атмосферні поля

Передайте `atmospheric_files={"20250101": "delay1.npz", ...}` для всіх дат.
Поле зберігає `latitudes`, `longitudes`, `delays`, `epoch_id`,
`measurement_time`, `valid_from`, `valid_to`, `units`, `geometry`, `component`
і `positive_delay="increased_one_way_path"`. Підтримуються NPZ і JSON із NPY
масивами. Поле має покривати фактичний час та координати спостережень.

Для `reference * conjugate(secondary)` віднімається
`4*pi*(D_secondary/lambda_secondary - D_reference/lambda_reference)`.
У стеку використовуються різниці відносно спільної опорної дати, щоб не
відняти той самий внесок двічі. Поля є вхідними фізичними даними; їх відсутність
фіксується як `applied=false`. Модуль не завантажує та не вигадує метеодані.
Тропосферна затримка й іоносферне фазове випередження не змішуються в один знак.
Деталі та 3D weather API: `docs/TERRAIN_ATMOSPHERE.md`.

## RAW-фокусування

```python
from isce2_s1 import focus_raw, FocusConfig, RawSelection
import numpy as np

raw_result = focus_raw(
    path=r"D:\InSAR\L0\measurement.dat",
    orbit=r"D:\InSAR\precise.EOF",
    dem=r"D:\InSAR\ellipsoidal_dem.npz",
    output_directory=r"D:\InSAR\runs\raw_001",
    platform="S1A",
    latitudes=np.linspace(50.9, 50.8, 128),
    longitudes=np.linspace(30.1, 30.2, 128),
    selection=RawSelection(swath_number=2, first_packet=1000, stop_packet=5000),
    config=FocusConfig(bistatic_motion=True, memory_limit_mb=1024),
)
```

Це фактичний декодер і фокусувальне ядро для вибраної апертури на заданій
земній сітці. Instrument `swath_number` береться з packet inventory і не
підміняється припущенням про номер IW. Історія попередніх PRI читається також
перед `first_packet`, оскільки прийняте відлуння походить від RANK-ранішого
імпульсу. Неповну або суперечливу історію не можна заповнити поточним chirp.

Цей мінімальний приклад явно використовує nominal header chirp. Для
каліброваної обробки передайте три конфігурації:

```python
from isce2_s1 import InternalCalibrationConfig, AntennaConfig, AuxRadiometricConfig

internal = InternalCalibrationConfig(
    aux_ins=aux_ins_path, aux_pp1=aux_pp1_path,
    product_id="IW_SLC__1", ascending_node_time=actual_ascending_node_utc,
)
antenna = AntennaConfig(
    aux_cal=aux_cal_path, aux_ins=aux_ins_path,
    swath="IW1", polarization="VV",
    valid_from=auxiliary_valid_from_utc, valid_to=auxiliary_valid_to_utc,
    attitude_file=attitude_npz, steering_file=beam_steering_npz,
    reference_range_m=reference_range_m,
)
radiometry = AuxRadiometricConfig(
    aux_pp1_path, "IW_SLC__1", reference_range_m,
    reference_filter_file=verified_reference_filter_npz,
)

raw_result = focus_raw(
    raw_path, orbit_path, dem_path, output_path,
    platform="S1A", latitudes=latitude_centres, longitudes=longitude_centres,
    selection=selection, config=focus_config,
    internal_calibration=internal,
    calibration_raw_paths=[raw_path, initial_calibration_path, final_calibration_path],
    antenna=antenna, radiometry=radiometry,
    progress=on_progress, cancelled=cancel,
)
```

Змінні тут означають фактичні дані завдання. Вхідні AUX-файли та їхню
чинність вибирає підготовка даних вашої програми. RAW калібрування саме
знаходить і поєднує потрібні пакети, відновлює replica, PG і поправки часу.
Можна передати один measurement file, якщо він містить усі потрібні
калібрувальні послідовності. Зовнішній `calibration` залишається окремим
режимом для вже виміряних значень і не змішується з автоматичним.

За типового `require_absolute_scale=True` абсолютна радіометрія потребує
підтвердженого reference filter або незалежної шкали калібрувальних цілей.
Невідому форму IPF `ExtendedTapered` модуль не вгадує. Явний модельний режим
`require_absolute_scale=False` зберігає `absolute_backscatter_units=false`.
Внутрішнє калібрування та антенне фокусування працюють і без радіометрії.

Результат містить `slc.npy`, gain/delay/replica, `antenna_valid.npy`, фактичну
нормалізацію, `beta0.npy`, `sigma0.npy`, `gamma0.npy`, `rcs.npy` і маски.
Опис форматів, фізичних конвенцій та JSON-запиту: `docs/RAW_CALIBRATED_API.md`,
`docs/INTERNAL_CALIBRATION.md`, `docs/ANTENNA_RADIOMETRY.md`.
Backprojection має вартість, пропорційну числу імпульсів і пікселів; ROI,
апертура, RAM і максимальна кількість обчислень обмежуються до запуску.
Фокусований результат уже має геометричну фазу, зняту backprojection, тому
повторно застосовувати SLC flat-phase subtraction до нього не можна.
Деталі фізичної моделі: `docs/RAW_FOCUS_TIMING.md`.

### Числова сумісність з ISCE2

`PairConfig(resampling_kernel="isce2_table", coherence_estimator="isce2_phase_only")`
вмикає перевірені сумісні реалізації. Типові `lanczos` та
`amplitude_weighted` збережено як окремі задокументовані алгоритми.
Для table sinc потрібен `half_width=4`; phase-only coherence потребує
квадратного вікна непарного розміру. Усі вибрані режими записуються в manifest.
Прямі порівняння, включно з реальними EOF і IW1/IW2/IW3 метаданими:
`docs/UPSTREAM_SUBSET_VALIDATION.md` та `reports/ISCE2_SUBSET_REFERENCE_COMPARISON_V030.json`.

## Науковий статус без постійного false

`COMPLETED` означає завершення обчислення. `scientific_acceptance` є результатом
перевірки конкретного запуску, можливостей і вихідних масивів:

1. До запуску передайте `qualification_policy=...` із вашими заздалегідь
   обраними числовими допусками, scope, reference engine/revision та datasets.
2. Запустіть обробку. Manifest зафіксує policy, код, native DLL, runtime,
   inputs і outputs за SHA-256.
3. Отримайте незалежний еталон для тієї самої сцени, сітки, масок і стадії.
   Підготуйте evidence із фактичними масивами або HDF5 datasets, їх hashes,
   provenance та доказами native Windows виконання.
4. Виконайте `python -m isce2_s1 qualify RUN --policy POLICY --evidence EVIDENCE`.
   Метрики перераховуються з реальних файлів. Самого поля `passed=true` недостатньо.

Якщо всі потрібні перевірки пройшли, exact-run manifest може отримати
`scientific_acceptance=true` і `QUALIFIED_DECLARED_SCOPE`. Обсяг допуску
перелічено в `acceptance.json`. Synthetic fixtures, один успішний burst або
факт компіляції DLL не кваліфікують всю сцену чи всі алгоритми ISCE2.
Відсутні докази мають конкретні reason codes. Оригінальність наданого oracle
має зовнішнє provenance; локальна перевірка hashes не є незалежною атестацією
його автора. Схеми та приклади: `docs/QUALIFICATION.md`.

## CLI для розробника

```text
python -m isce2_s1 capabilities
python -m isce2_s1 self-test --require-native
python -m isce2_s1 scene examples/scene_pair_request.json --json-lines
python -m isce2_s1 scene-stack examples/scene_stack_request.json --json-lines
python -m isce2_s1 raw-inspect measurement.dat --platform S1A
python -m isce2_s1 raw-focus examples/raw_focus_request.json --json-lines
python -m isce2_s1 qualify RUN --policy POLICY --evidence EVIDENCE
```

Усі відносні шляхи в request JSON відраховуються від його папки. CLI не є
обов'язковим для роботи застосунку. API підтримує progress, cancellation,
timeout, перевірку ресурсів та окремий новий run directory.

## Збирання і передача в Codex

```text
python tools/build_native.py
python -m pytest -q
python -m isce2_s1 self-test --require-native
```

Windows x64, CPython 3.12/3.13:

```powershell
./tools/build_windows.ps1 -FreezeSmokeHost
```

`integration/isce2_scene_embedded.py` підключає цей модуль до наявного worker,
перевіряє байти підготовлених ресурсів і викликає один multi-swath stack.
`packaging/host.spec` збирає залежності разом із вашим entrypoint.
`CODEX_HANDOFF_UK.md` описує конкретні точки інтеграції.

Збережіть `LICENSE`, `NOTICE` та ліцензії всіх включених компонентів. Повний
інсталятор застосунку формується в host-репозиторії, для якого не передано
робочого write-доступу в цьому артефакті. Цей пакет містить модуль, native
бібліотеку, збірку, адаптери й перевірки для цього кроку.

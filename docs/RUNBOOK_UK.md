# Runbook M0.1

## Повний облік копіювання та нульових країв Deburst

```powershell
.\.venv312\Scripts\python.exe work\snap-windows-pair-20261009\check_deburst_borders.py
```

Скрипт читає збережені I/Q і метадані, перевіряє копійовану область й рахує всі
пікселі решти target raster як finite zero/nonzero/nonfinite. Межі відтворюються
з floating metadata ratios із truncation; initial annotation time origin і
sampling interval мають збігатися. Нові файли не завантажуються.
Звіт окремо показує ненульові mapped source samples за межами копіювання: їх
обрізання не ховається, але фізична придатність цих samples не стверджується.
Нульове заповнення не є доказом збереження фази.

## Перенесення фази під час TOPSAR-Deburst

Локальний аудит на вже збережених IFG і debursted IFG:

```powershell
.\.venv312\Scripts\python.exe work\snap-windows-pair-20261009\check_deburst_copy.py
```

Цей retained experiment використовує один IW2 і явно задану внутрішню область,
без clipped borders. Рядки джерела обираються за azimuthTime; на стику timestamp
precision може залишати два допустимі варіанти. Звіт зберігає такі рядки окремо
та не оголошує їх однозначно передбаченими. Точна рівність скопійованих I/Q
не підтверджує фізичну неперервність між burst-ами чи геометричну точність.

## Числова перевірка знаку й алгебри інтерферограми

Збережений експеримент `phase-audit-subset.xml` читає скориговану пару й експортує
IFG та flat-earth phase лише для прямокутника 128×1200. Після успішного запуску
SNAP із записаним `phase-audit-process-status.json` можна повторити підсумок:

```powershell
.\.venv312\Scripts\python.exe work\snap-windows-pair-20261009\check_interferogram_algebra.py
```

Скрипт використовує наявні файли, без мережі; output — окремий diagnostic JSON.
Перевіряється комплексна алгебра з поправкою, наданою SNAP. Похибка округлення
експортованої float32 фази не є похибкою переміщення або доказом accuracy.

## Точне порівняння I/Q після додавання орбіт

Для того самого TIFF відповідного SAFE можна повторити `compare-safe-snap-samples`
із I/Q файлами `reference-orbit.data` або `secondary-orbit.data` та параметром
`--target-stage orbit`. Використовуйте окремий output JSON. Параметр лише позначає
цільовий етап у звіті; він не перевіряє походження orbit files.

Збережений аудит часових меж орбітних метаданих:

```powershell
.\.venv312\Scripts\python.exe work\snap-windows-pair-20261009\check_orbit_metadata.py
```

Аудит не використовує мережу, перевіряє локальні DIMAP і зберігає окремий JSON.
Скінченні вектори та часові межі не підтверджують незалежну геометричну точність.

## Точне порівняння SAFE з I/Q після SNAP Split

```powershell
$env:PYTHONPATH='src'
$safe = (Get-ChildItem 'C:\Nick\insar\ref' -Directory -Filter '*.SAFE' | Select-Object -First 1).FullName
$tiff = (Get-ChildItem "$safe\measurement" -File -Filter '*.tiff' | Select-Object -First 1).FullName
.\.venv312\Scripts\python.exe -m insar_monitor.cli compare-safe-snap-samples $tiff work\snap-windows-pair-20261009\reference-split.data\i_IW2_VV.img work\snap-windows-pair-20261009\reference-split.data\q_IW2_VV.img --output work\snap-windows-pair-20261009\reference-sample-equality-repeat.json
```

Вибирайте явно відповідний TIFF і split bands: команда вимагає однакових розмірів,
не виконує обрізання або інтерполяції. Перевіряються всі зразки, а не вибірка.
За розбіжностей звіт зберігається, а CLI повертає nonzero exit. Успішна рівність
підтверджує читання supplied SAFE без змін I/Q; статус не приймає пару як InSAR-ready.

## Повторна ESD оцінка на скоригованій парі, Windows

Збережений локальний експеримент, потрібні SNAP 13 і готові complex bands
`work/snap-windows-pair-20261009/esd-corrected.dim` та відповідна `.data` папка:

```powershell
.\.venv312\Scripts\python.exe work\snap-windows-pair-20261009\run_post_esd.py
.\.venv312\Scripts\python.exe work\snap-windows-pair-20261009\summarize_post_esd.py
```

Runner має deadline 240 s, читає наявні дані й записує нові локальні діагностики.
Він перезаписує лише файли цього експерименту; вихідні complex bands не змінює.
Поточні числові звіти SNAP копіюються із `.snap/var/log` лише після перевірки
свіжості; справжній process exit зберігається окремо від повідомлень stderr.
Не запускайте паралельно інший ESD процес: SNAP використовує однакові імена JSON.
Comparison зберігає SHA256 evidence та відмовляється використовувати змінений DIMAP.
Оцінки після корекції не є незалежним доказом фізичної точності або прийманням пари.

## Локальні оцінки ESD із SNAP

У корені репозиторію, PowerShell:

```powershell
$env:PYTHONPATH='src'
.\.venv312\Scripts\python.exe -m insar_monitor.cli inspect-snap-esd work\snap-windows-pair-20261009\esd-corrected.dim --output work\snap-windows-pair-20261009\esd-import-20261009.json
```

Читається лише локальний DIMAP, без мережі та повторної обробки растрів.
Звіт зберігає знаки, одиниці pixel, індекси bursts/overlap/blocks і SHA256 джерела.
`SNAP_ESD_ESTIMATES_IMPORTED_NOT_INSAR_READY` підтверджує імпорт оцінок,
а не точність геоприв'язки чи залишковий зсув після корекції.

Актуальні installation/API/CLI приклади наведено у README.md. Вихідна архітектура M0 збережена у ARCHITECTURE_UK.md; вона не є переліком уже готових функцій.

1. Створити venv, установити поточний package із requirements-runtime.lock constraints. Для тестів додати extras test,geodesy.
2. Перевірити pytest без live. Немає потреби в Earthdata account для catalogue metadata.
3. Налаштувати config.example.toml через INSAR_CONFIG. Data directory має бути доступною для запису. AOI передається ASF і зберігається в локальних evidence files.
4. Запустити UI на localhost або CLI search із власним request JSON. При HTTP/DNS/schema failure не буде підставних сцен або successful result.json.
5. Переглянути selected_stacks, coverage, period gaps, rejected, missing_directions. Catalogued URL не означає підтверджений доступ до asset.
6. Виконати prepare-subset, перевірити PREPARED_METADATA_ONLY та відсутність preparation_errors. Single burst / cross-slice annotations / ESD warnings не означають наукову готовність.
7. Перевірити hashes і explicit replay завершеного metadata run.

## Явне збирання multi-burst SAFE

`insar-monitor acquire` — вимкнена застаріла команда. Для отримання й збирання пари
використовуйте `assemble-multiburst-pair`: програма сама виконає обидва запити через
ASF `burst2safe` і перевірить отримані SAFE. Це явна мережева дія; вона не запускається
автоматично через API або UI. Спочатку створіть перевірений ASF subset plan і
налаштуйте Earthdata авторизацію локально в SAR-середовищі.

Для окремого SAR-середовища upstream документує встановлення з conda-forge. У PowerShell
з кореня проєкту створіть середовище (потрібен встановлений `conda` або `mamba`),
активуйте його та перевірте, що команда доступна:

```powershell
conda create -n burst2safe -c conda-forge burst2safe
conda activate burst2safe
Get-Command burst2safe
```

Earthdata token, пара `EARTHDATA_USERNAME`/`EARTHDATA_PASSWORD` або локальний `.netrc`
налаштовується на цій машині окремо; не вставляйте секрет у команду чи звіт. `doctor`
показує, чи знайшовся виконуваний файл і чи є локально
налаштований матеріал авторизації, але не перевіряє пароль/token і не робить запитів для
завантаження:

```powershell
$env:PYTHONPATH = (Join-Path $PWD 'src')
.\.venv312\Scripts\python.exe -m insar_monitor.cli doctor --output work\doctor.json
Get-Content work\doctor.json
```

Якщо SAR-середовище не активоване в тому самому PowerShell-вікні, передайте повний шлях
до його `burst2safe.exe` через `--executable`. Команда нижче показує форму виклику; її
можна виконувати лише після підготовки й перевірки відповідного `work\subset.json`.

```powershell
$burst2safe = (Get-Command burst2safe).Source
.\.venv312\Scripts\python.exe -m insar_monitor.cli assemble-multiburst-pair work\subset.json --stack 0 --reference-epoch 0 --secondary-epoch 1 --output-dir work\pair --output work\multiburst-pair-report.json --executable $burst2safe
```

Команда перевіряє напрямок, relative orbit, swath, поляризацію та однаковий ordered
burst layout до початку завантаження. Вона запускає reference і secondary послідовно,
відмовляється перезаписувати наявний output, застосовує deadline/disk reserve/розмірні
межі з `[download]` і не зберігає stdout/stderr upstream-інструмента. Встановлюйте
`burst2safe` окремо від API venv; upstream приймає явні burst granule IDs і використовує
Earthdata token або локальні credentials. Не додавайте секрети до команди, JSON evidence,
Git чи чату. Документовані передумови сумісності burst наведені в
[ASF burst2safe](https://github.com/ASFHyP3/burst2safe).
Якщо потрібні локальні джерельні TIFF/XML для аудиту пікселів після складання,
додайте до команди прапорець `--keep-files`. Він зберігає вибрані burst-файли
в межах наявного disk/output ліміту; повні сцени не завантажуються.

`assemble-multiburst-pair` виконує реальні мережеві запити, створює SAFE та записує
результат у звіт. Це лише структурна перевірка SAFE;
вона не підтверджує AOI valid-sample coverage, parent-SLC equality, фазову неперервність
чи готовність до InSAR. Фактичні версії та повне середовище потрібно зафіксувати після
першого успішного integration run.

У звітах `validate-multiburst-safe`, `validate-multiburst-pair` та
`assemble-multiburst-pair` поле `annotation.burst_overlap_diagnostics` показує
перекриття придатних рядків сусідніх burst-ів за анотацією. Для pair це поле міститься
в `reference.annotation` та `secondary.annotation`. Значення
`COMMON_VALID_SUPPORT_MISSING` сигналізує відсутність спільного time/range support;
`COMMON_VALID_SUPPORT_PRESENT` означає лише його наявність. Діагностика не застосовує
мінімального processor threshold і не змінює структурний статус SAFE. Перед SAR
обробкою окремо перевіряйте достатність overlap, геометрію, AOI coverage та фазу.

## Оцінка підтримки AOI за анотаціями

Для вже зібраної пари виконайте офлайн-команду з тими самими SAFE та subset plan:

```powershell
# $ref і $sec — повні шляхи до явно вибраних reference/secondary .SAFE.
$env:PYTHONPATH = 'src'
& .\.venv312\Scripts\python.exe -m insar_monitor.cli inspect-multiburst-aoi-support `
  $ref $sec work\kyiv-pilot-2km-january-2021-2burst-subset.json `
  --stack 0 --reference-epoch 0 --secondary-epoch 1 --spacing-m 10 `
  --output work\aoi-support-inspection.json
```

Команда спочатку виконує структурну перевірку пари. Далі бере точний `query.aoi`,
виключає holes і перевіряє центри локальної метричної сітки за geolocation timestamps
та valid-sample masks. `aoi_support.reference/secondary` розрізняють придатні,
непридатні та неприв'язані центри. `pair_common_valid_support_sample_fraction` — частка
перевірених центрів із підтримкою в обох датах, а не точна частка географічної площі.
Навіть 1.0 не підтверджує phase/ESD, геометричну точність чи scientific readiness.
Сітка цієї перевірки відрізняється від GeoTIFF; кількість центрів може відрізнятися.
Повторіть оцінку з меншим кроком для діагностики вузьких пропусків. Ліміти: 250,000
bbox cells, 4,096 geolocation tie points і 50,000,000 sample/triangle combinations.
Непідтримувані чи помилкові сітки завершують команду помилкою; extrapolation немає.

## Діагностика

- 422: AOI/date/schema/policy error або неможливий subset plan.
- 503: ASF/transport/protocol failure. Не є успішним пошуком із нульовою кількістю сцен.
- FAILED у manifest: відтворювати як успішний result не можна.
- BLOCKED_TRUNCATED: звузити запит або обґрунтовано змінити budget; не використати перші N сцен як повний стек.
- PARTIAL_DIRECTIONS: немає придатного стека принаймні для одного з вибраних напрямів.
- INVALID_PROVIDER_METADATA: перевірити rejected і raw responses; не ігнорувати silently.

Dockerfile виправлений, але не збирався. Для production потрібні окремі auth, storage, jobs, operational limits та контейнерні image digests.


### Retained Windows AOI diagnostic interpretation (2026-10-09)

`work/snap-windows-pair-20261009/check_aoi_zero_provenance.py` traces sampled
complex zeros through corrected stack, IFG and Deburst without modifying bands.
`check_geotiff_support_semantics.py` reads the retained TIFF using GDAL in the
isolated burst2safe environment and inspects AOI membership and numeric support.
Reports are diagnostics, not the scientific acceptance gate. In particular,
`phase_valid_fraction` in older reports counts finite numbers; it is not an
amplitude validity mask. Do not mask phase value zero as NoData. The retained
TIFF is a bounding-box crop with finite pixels outside the AOI and no explicit
GDAL NoData value. The current UTM membership count is 41,002, compared with
41,001 in the historical report; preserve that discrepancy when comparing grids.


### Diagnostic signal-mask exports

The retained `user-aoi-signal-support.xml` graph copies phase/coherence and
computes a nonzero-I/Q flag before nearest-neighbour Terrain-Correction.
`run_aoi_signal_support.py` refuses existing outputs, checks source hashes,
actual process exit code and freshness of recursively enumerated output files.
`export_aoi_signal_support.py` verifies identical phase/coherence and raster
alignment, exports a 0/1 signal flag with 255 NoData outside the AOI, and writes
new phase/coherence products with NaN where signal is absent or outside AOI.
It reads exports back and checks values and NoData tags. Original products are
preserved. Never infer absence from phase==0, and never interpret this signal
flag as physical quality, a coherence acceptance threshold or validated motion.
The native graph ran in 17.813 seconds, exit 0; the original freshness-failed
status is retained because its guard mistakenly included a directory. All
output files were separately verified against the Windows log creation time.


### Canonical raster AOI membership

Use `insar_monitor.raster_support.aoi_pixel_centre_mask(aoi, raster_shape,
geotransform, raster_crs)` for bounded offline raster membership diagnostics.
Coordinates are pixel centres, with the full six-coefficient GDAL affine
transform, projected to WGS84 using longitude/latitude order. Outer and hole
boundaries are excluded; no tolerance buffer is applied. This rule does not
validate geolocation accuracy or physical phase support. Allocation is bounded
to 16 million cells and 131072 columns; larger rasters require explicit tiling.
The retained `reconcile_aoi_membership.py` compares the original GDAL rule,
canonical membership and stored signal-mask AOI membership. All agree at
41,002 centres (zero mask differences). The historical 41,001 value was assigned
from the coherence comparison, whose upstream counting procedure remains
unverified. Keep historical counts labelled rather than overwriting evidence.


### Offline raster signal-support command

The package command requires an unscaled single-band signed-int16 or float32
ENVI raster containing only binary complex-signal flags (0 absent, 1 present).
A separate bounded JSON grid declaration has exactly `aoi` (WGS84 polygon),
`crs` and six `geotransform` coefficients. Optional ENVI phase samples are
counted separately: numeric phase zero is preserved, and nonfinite values are
reported. Matching dimensions do not prove alignment; the grid and flag
provenance remain caller-declared. This command runs no SAR processor or network
calls and writes an explicitly non-scientifically-validated report.

```powershell
$env:PYTHONPATH = 'src'
.\.venv312\Scripts\python.exe -m insar_monitor.cli inspect-raster-aoi-support `
  work\snap-windows-pair-20261009\user-aoi-signal-support.data\complex_signal_present_VV.img `
  work\snap-windows-pair-20261009\declared-aoi-grid.json `
  --phase-band work\snap-windows-pair-20261009\user-aoi-signal-support.data\Phase_ifg_IW2_VV_01Jan2021_07Jan2021.img `
  --output work\raster-support-new.json
```

The example uses the retained local Windows diagnostic files; portable users
must supply their own grid and bands. Do not feed exported byte TIFF masks or
255/-1 NoData flags to this ENVI 0/1 command; unsupported flags fail explicitly.


### Strict ENVI grid alignment

Add `--require-georeferencing` to `inspect-raster-aoi-support` to require map
info and coordinate-system WKT in every band header. Available header metadata
is always checked; partially missing metadata is rejected rather than accepted
as alignment. The supported reader covers north-up WGS84 UTM in metres only;
rotated or alternative map-info layouts fail explicitly. The generic AOI helper
still supports full affine rotation, but this ENVI importer does not infer it.
Fractional ENVI reference pixels remain fractional; one-based tiepoints are
converted to the GDAL corner transform without rounding or a spatial tolerance.
Matching metadata is not independently validated physical geolocation. Older
metadata-free inputs can still be inspected without the strict flag, and their
report says `CALLER_DECLARED_NOT_VERIFIED`. The retained strict-run report is
`cli-raster-grid-verified-20261009.json`; its headers match the declared grid.

Reference: ENVI map information and GDAL affine conventions:
https://www.nv5geospatialsoftware.com/docs/ProgrammingGuideMapInformation.html
https://gdal.org/en/stable/tutorials/geotransforms_tut.html


### Explicit raster NoData declarations

The ENVI diagnostic now accepts `data ignore value` or explicit
`--signal-nodata 255` / `--phase-nodata -9999` (also `nan`). Overrides must match
header declarations. Signal values 0 and 1 retain their binary meanings and
cannot be declared NoData. Phase zero remains usable unless explicitly declared
phase NoData. Missing signal inside the AOI produces an INCOMPLETE status;
zero amplitude and outside-AOI NoData have separate counts. Finite phase values
can be declared NoData and must not be interpreted as usable phase. Numeric
nonfinite and declared phase NoData counts may overlap; usable numeric support
excludes both. This remains a diagnostic, not physical scientific validation.

The importer also accepts GDAL WGS-84 UTM map info with omitted metre units,
only when coordinate-system WKT verifies the metric WGS84 UTM CRS. Rotation is
still unsupported by this importer. GDAL may round affine origins when writing
ENVI headers: exact grid comparisons continue to reject differences. The
retained exported-mask report uses a separate declaration matching its own
serialized header, not the original SNAP declaration. Byte TIFFs still require
an explicit conversion to the supported signed-int16/float32 ENVI format.


### Recheck raster diagnostic evidence

```powershell
.\.venv312\Scripts\python.exe -m insar_monitor.cli verify-raster-report `
  work\snap-windows-pair-20261009\cli-exported-mask-nodata-20261009.json `
  --input-root work\snap-windows-pair-20261009 `
  --output work\raster-report-verification-new.json
```

Repeat `--input-root` for multiple explicitly allowed directories. The command
supports raster-support reports with absolute .img/.hdr/.json evidence paths,
checks at most 64 entries and 1 GiB, rejects symlinks/out-of-root paths and
writes reason codes for missing or changed inputs. A failed check returns a
nonzero exit code. Output cannot replace the source report or checked inputs.
Matching hashes only demonstrate consistency with the supplied report; someone
could edit both the report and hashes. They do not authenticate processor
provenance or validate physical phase/geolocation/deformation.


### Local raster-report viewer

The existing `/ui/` page has a local raster-support report picker. Select a
JSON report produced by `inspect-raster-aoi-support` (maximum 1 MiB). File
contents remain in the browser: no new API upload or server-side filesystem
access is added. The viewer checks report type, count reconciliation and grid
status before displaying signal, zero-amplitude and missing-data counts.
It does not verify current raster hashes or establish physical accuracy.
Use `verify-raster-report` separately to recheck local files. Native Windows
Chrome evidence and screenshot are retained in `work/diagnostic-view-20261009/`.
JavaScript contract checks: `node tests/js/test_diagnostic_report.cjs`.


### Display integrity verification beside a raster report

After loading a raster-support report in `/ui/`, optionally select the JSON
produced by `verify-raster-report`. Web Crypto hashes the exact loaded report
bytes and requires the verification report's report_sha256 to match. A report
from another analysis or an edited report is rejected. Changing the report
clears verification state. The browser does not rehash files on disk: the
result describes the saved verification only. Web Crypto must be available
(localhost or another supported secure context); otherwise the optional
verification picker remains disabled while the diagnostic viewer still works.


### Windows local launcher

From the repository root, run `scripts\start_windows.cmd`. The launcher selects
`.venv312` or `.venv` and opens the local service at http://127.0.0.1:8000/ui/.
Keep the terminal open; Ctrl+C stops it. It does not install dependencies or
start a SAR processor. To override the environment or port:

```powershell
.\scripts\start_windows.cmd -PythonPath 'C:\path\to\python.exe' -Port 8001
```

The CMD wrapper calls the supplied PowerShell script with an execution policy
for that process only; it does not change the Windows system policy. The actual
server starts against this repository's src directory, avoiding accidental
imports from another editable checkout. A conflicting port or missing
application dependency fails explicitly. A separate installed-wheel validation
also passes, but a clean-machine installer is not yet delivered.

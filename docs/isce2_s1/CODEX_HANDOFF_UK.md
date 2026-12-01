# Codex handoff: ISCE2 S1 Embedded 0.3.0

Цільовий host: https://github.com/notaboom1/insar-monitor-p04
Контракт підготовки досліджено на commit `b0451326f56f55b766a503870244790ea002cb5e`.
Файли цього артефакту не були автоматично записані в remote-репозиторій.

## Що вже реалізовано

У пакеті є числові реалізації та тести SAFE/EOF, geometry, TOPS/ESD,
multi-burst/multi-swath scene/stack, ICU та tiled ICU, shadow/layover,
тропосферної корекції, RAW decode/focus, closure products, geographic HDF5,
Windows build/bundle і evidence-based qualification.

Версія 0.3 додає відновлення внутрішньої калібровки S1A/B з RAW calibration
packets та AUX_INS/AUX_PP1, застосування AUX_CAL EAP/AAP у native фокусуванні,
файлові attitude/steering конфігурації й RCS/beta0/sigma0/gamma0. Орієнтація
читається з оригінальних CPOD AUX_PROQUA або RAW ancillary packets, із явними
EOP та фізичною матрицею antenna mount. I/Q і receiver-gain корекції
використовують перемикачі й таблиці оригінального AUX_PP1.
Збережено gain, delay, replica, antenna/PSF нормування та окремі validity
маски. Функції реалізовані в `raw_calibration.py`, `antenna.py`,
`raw_preprocessing.py`, `raw_models.py`, `attitude.py`, `radiometry.py`,
`focus.py` і `native/raw/backproject.cpp`.
Не замінюй їх stub-функціями. Контракт: `docs/RAW_CALIBRATED_API.md`.

Додано явні `PairConfig.resampling_kernel="isce2_table"` та
`coherence_estimator="isce2_phase_only"`, які перевіряються з оригінальними
алгоритмами pinned ISCE2. Зміст відмінностей типових режимів і межі
порівняння наведені в `docs/UPSTREAM_SUBSET_VALIDATION.md`.

Не замінюй ці компоненти заглушками або shell-викликами. Основний engine
викликається в процесі програми. Не створюй окремий GUI для процесора.

## Робота в host checkout

1. Прочитай `README.md`, `reports/VALIDATION_UK.md`,
   `docs/INTEGRATION_SCENE.md` та `docs/QUALIFICATION.md`.
2. Встанови wheel у build-середовище host або підключи джерела.
   Готові Windows CPython 3.12 залежності є в `wheelhouse/windows-cp312/`;
   офлайн-команди наведено в `docs/OFFLINE_BUNDLE_UK.md`.
   Runtime pins узгоджені з перевіреним host: NumPy 2.3.5, SciPy 1.17.0,
   tifffile 2026.5.15; h5py/bpack/bitstruct/pyerfa додаються модулем. Збережи
   LICENSE/NOTICE. Для Windows перевір actual platform tag та SHA-256 пакета.
3. Додай `integration/isce2_embedded.py` і
   `integration/isce2_scene_embedded.py` до `src/insar_monitor/processing/`.
   Другий використовує перевірені admission helpers першого, а числовий
   виклик виконує через `process_scene_stack`.
4. У наявному worker/engine selector підключи `isce2-s1`.
   Для кожного IW передай справжній preparation manifest і paths mapping.
   `prepare_scene_request` сформує окремий канонічний scene request, який
   зв'язує три підготовки, grid, конфігурацію, atmospheric files і policy.
   Попередні preparation IDs не переписуються.
5. Передай GeoGrid з AOI програми, progress, cancellation та нову run-папку.
   SAFE для swath можуть бути різними. Дати, master, DEM/masks, precise EOF
   і фактично спожиті байти перевіряє адаптер.
6. Передай один geographic `ifgramStack.h5` / `geometryRadar.h5` із
   `record["exports"]` у downstream SBAS. Перевір named datasets, координати,
   знак LOS, component masks та reference date через `inspect_mintpy_inputs`.
   Старий `verify_stack_outputs` очікує інший формат, тому потрібна гілка
   для формату цього рушія, а не створення порожніх файлів ISCE2.
7. Додай collections із `packaging/host.spec` до spec вашого entrypoint.
   Runtime включає Python, NumPy, SciPy, tifffile, h5py, bpack, bitstruct, pyerfa,
   пакет і одну native DLL. Кінцевий користувач встановлює лише host.
8. Запусти тести host і модуля. Окремо виконай
   `tools/build_windows.ps1 -FreezeSmokeHost` на Windows x64.
   Збережи JUnit, installed self-test та Windows execution receipts.
9. Перевір реальну пару й стек на реальних SAFE/EOF/DEM проти незалежного
   pinned oracle з вашими допусками. Налаштуй application admission за
   `acceptance.json.qualified_scope`, а не лише за статусом `COMPLETED`.

## Обсяг ручних змін

Залишаються підключення worker/selector, читання нового HDF5 output format,
перетворення AOI на GeoGrid та включення пакета в інсталятор. Точні шляхи
host можуть відрізнятися від дослідженого commit; адаптуй імпорти й типи,
зберігаючи реальну підготовку, маски й перевірки hashes.

Наукова й Windows-перевірка можуть виявити дефекти. Не вважай їх результат
наперед відомим і не послаблюй policy заради проходження. Не змінюй
`scientific_acceptance` вручну. `apply_qualification` сам перераховує метрики,
перевіряє scope/артефакти та оновлює статус конкретного запуску.

## Межа тверджень

Native ICU порівняно з pinned оригінальними ядрами ISCE3 на числових сценаріях.
Tiled stitching є окремою реалізацією з явними seam/cycle перевірками.
RAW decode має реальні ESA-derived packet references; фокусування перевірено
незалежним synthetic echo simulator. Повного real RAW-to-ESA-IPF еталонного
порівняння не виконано. Автоматичне внутрішнє калібрування й antenna/radiometry
реалізовані та проходять числові й інтеграційні тести. Фізичні AUX, attitude,
steering, orbit і DEM мають бути справжніми та відповідати acquisition.

Радіометрія використовує явний reference operator або незалежні вимірювання
відомих RCS та локальне Parseval-нормування фактичного backprojection.
Типовий `require_absolute_scale=True` відхиляє `ExtendedTapered` без
точного `reference_filter_file` або `absolute_scale_file`. Явний
`require_absolute_scale=False` дозволяє модельний результат із
`absolute_backscatter_units=false`. Формати й походження еталонів описані в
`docs/ANTENNA_RADIOMETRY.md`. Не перетворюй модельний результат на заяву про
абсолютну калібровку або битову еквівалентність IPF.

Cross-compiled Windows DLL не є доказом її виконання на Windows.
Повна тотожність всьому ISCE2 та всім сенсорам не заявляється. Scope допуску
обмежений фактично порівняними продуктами й вибраним Sentinel-1 workflow.

## Release 0.4.0: конкретні доповнення (2026-11-30)

Прочитайте `docs/RELEASE_GATES_UK.md` перед інтеграцією RAW S1C/D.
В основі залишається наявний Python/FastAPI host та один Windows installer.
Нова версія додає `src/isce2_s1/aux_selection.py`, розширює
`raw_auxiliary.py`/`raw_calibration.py` і містить
`tests/test_s1cd_calibration.py`, `tests/test_aux_selection.py`,
`tools/real_corpus_gate.py` та `tests/test_real_corpus_gate.py`.

Офлайн вибір AUX у вже наявному worker:

```python
from isce2_s1 import resolve_processor_aux_manifest

selection = resolve_processor_aux_manifest(
    'verified-aux-catalog.json',
    platform=actual_raw_platform,
    icid=actual_raw_packet_icid,
    sensing_start_utc=actual_raw_start_utc,
)
# selection['AUX_INS']['path'], selection['AUX_PP1']['path'],
# selection['AUX_CAL']['path'] - зафіксовані SHA-256 джерела.
```

Для I/Q-RAW калібрування передавайте ці шляхи в
`InternalCalibrationConfig`/`AntennaConfig` без змін host-архітектури.
`azimuth_time_bias_convention` підтримує `add_to_processing_epoch`,
`subtract_from_processing_epoch`, `reject_nonzero` для порівняльного аналізу;
не фіксуйте знак як IPF-підтверджений без real reference.

У `dist/isce2_s1-0.4.0-py3-none-win_amd64.whl` повторно використано
перевірений PE AMD64 ABI-1 DLL із 0.3.0. Python-модулі збігаються з 0.4
джерелами. Для release перевірки Windows виконати
`tools/build_windows.ps1` (новий MSVC native binary), потім реальний
інсталятор host. Windows execution, real RAW-to-IPF parity та точний
ExtendedFlat/ExtendedTapered synthesis **не оголошувати пройденими**.

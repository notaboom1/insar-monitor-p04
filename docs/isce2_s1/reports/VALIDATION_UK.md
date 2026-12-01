# Перевірка ISCE2 S1 Embedded 0.3.0

Дата: 30 листопада 2026 року. Виконання перевірок: Linux x86_64,
CPython 3.12.14. Ціль пакета: Windows AMD64. Комплект runtime wheels
призначений для CPython 3.12; Windows CI також має матрицю CPython 3.13.

## Фінальні результати

| Перевірка | Фактичний результат |
| --- | --- |
| Повний pytest у чистому virtualenv | **515 passed, 23 subtests passed in 24.94s** |
| Self-test встановленого Linux wheel поза source tree | **11 груп пройшли**, native backend 0.3.0 |
| Порівняння з оригінальними ISCE2 primitives | **66 випадків: 60 PASS, 6 MEASURED_DIFFERENCE, 0 FAILED** |
| Випадки на реальних Sentinel metadata/EOF | 29 із зазначених 66; реальних SLC samples у цьому наборі немає |
| Повторне декодування реальних packet references із встановленого пакета | 3 з 3 пройшли |
| Наскрізні синтетичні RAW calibration/antenna/radiometry сценарії | Обидва пройшли: явний relative model і незалежний known-RCS scale |
| Windows PE32+ AMD64 DLL | Зібрана, усі 8 C ABI exports перевірені |
| Windows wheel та офлайн staging | Зібрані; 7 runtime wheels, 2715 файлів, 165 163 896 bytes |
| Виконання на Windows | **Не виконувалося** |
| Повна реальна RAW-to-IPF / scene-to-ISCE2 кваліфікація | **Не виконувалася** |

Команда фінального набору:

```text
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 build/release-check-env/bin/python -m pytest -q --junitxml=reports/pytest-linux.xml
```

Журнал: `pytest-linux.log`. Машинний звіт: `pytest-linux.xml`.
Залежності: NumPy 2.3.5, SciPy 1.17.0, tifffile 2026.5.15, h5py 3.16.0,
bpack 1.3.1, bitstruct 8.24.0, pyerfa 2.0.1.5. `pip check` пройшов.
`environment.json` фіксує середовище без system site-packages.

Ці результати є інженерними доказами для фактично виконаних сценаріїв.
Вони не означають автоматичного наукового допуску будь-яких реальних даних.

## Новий калібрований RAW ланцюжок

| Частина | Реалізація та перевірки |
| --- | --- |
| Original AUX | Читання AUX_INS/AUX_PP1/AUX_CAL XML або розпакованих SAFE, channel identity, одиниці, часові межі та hashes. |
| Внутрішня калібровка S1A/B | Оригінальні calibration packets, PCC2 ordering, TXH isolation, RF-path combination, FFT replica reconstruction, PG drift, amplitude gain та fractional internal delay. |
| Preprocessing | AUX_PP1-перемикачі I/Q bias, gain imbalance, quadrature correction і GV1/GV2 receiver gain; застосування перед instrument gain і range compression. |
| Антена | Комплексний EAP, AAP та element pattern, direction-cosine steering, reference-range law; фактичні маски прийнятих native observations. |
| Орієнтація | Оригінальні CPOD DBL/TGZ і RAW ancillary words, різні SRF/SARF conventions, фізичний mount та offline EOP, ERFA celestial-to-terrestrial transformation. |
| Часові шкали | GPS/UTC/TAI/TT/UT1, leap-second межі, TAI-based SLERP, EOP gaps, CPOD quality і Start/End/Step headers. |
| Native focusing | Калібрований complex estimator, acceptance masks, denominator, noise covariance, PSF area та coherent RCS-gain sums. |
| Радіометрія | Per-replica response integrals, локальна beta-plane PSF area, RCS/beta0/sigma0/gamma0, фактичний reference-filter або незалежні known-RCS observations. |
| Ресурси та provenance | Бюджет пам'яті, pulse/point tiles, cancellation, очищення memmap навіть при помилці другої allocation; hashes physical inputs і збережених replicas. |

Детальні контракти: `docs/INTERNAL_CALIBRATION.md`, `docs/ATTITUDE.md`,
`docs/ANTENNA_RADIOMETRY.md` та `docs/RAW_CALIBRATED_API.md`.

### Незалежний синтетичний наскрізний сценарій

`RAW_CALIBRATED_VALIDATION.json` отримано командою:

```text
build/release-check-env/bin/python tools/verify_calibrated_raw.py
```

Незалежний forward simulator формує фізичні відбиття й справжню структуру
packet bytes. Production decoder, calibration, range compression, antenna
backprojection та radiometry обробляють ці bytes. Candidate outputs не
використовуються для формування prescribed reference powers.

| Показник | Значення |
| --- | ---: |
| Відновлена амплітуда / задана амплітуда | 0.997740025894101 |
| Абсолютна відносна похибка амплітуди | 0.002259974105899, близько 0.226% |
| Абсолютна похибка фази | 0.00033526869956 rad |
| Відносна похибка RCS у known-RCS сценарії | 0.00451484072884, близько 0.451% |
| Заданий RCS незалежного target | 100 m² |

Обидва сценарії синтетичні. Вони перевіряють числовий і файловий ланцюжок,
але не встановлюють точність реального Sentinel IPF або реальної антени.

### Абсолютна шкала

`AuxRadiometricConfig.require_absolute_scale=True` є типовим режимом.
Якщо AUX_PP1 визначає `ExtendedTapered`/`ExtendedFlat`, потрібний точний
`reference_filter_file` або незалежний `absolute_scale_file` із відомими RCS.
Без такого еталона повертається `RADIOMETRY_REFERENCE_REQUIRED`.

Сумісний `Unextended` DAD reference, фактичний reference operator або
незалежна фізична калібровка дають відповідно позначену абсолютну шкалу.
Явний `require_absolute_scale=False` дозволяє relative model estimate з
`absolute_backscatter_units=false`. Позначення одиниць не підміняє наукову
кваліфікацію. Повна генерація IPF ExtendedTapered reference coefficients
лише з annotation не реалізована й не заявляється.

## Порівняння з оригінальними ISCE2 алгоритмами

Фінальний звіт: `ISCE2_SUBSET_REFERENCE_COMPARISON_V030.json`.
Pinned upstream commit:
`b7702cfbd571681a133ebc5c3b23a10c78d52706`.

До вихідного пакета включено перевірений незмінений snapshot original
primitives, ліцензії та metadata-only fixtures. Reference runner працює
без мережі, Git checkout або встановленого ISCE2; потрібний build-time C/C++
compiler і CMake. SHA-256 manifest pinned у runner. Окремі Git attributes
зберігають байти pinned файлів при Windows checkout із core.autocrlf.

Порівнюються Hermite orbit, TOPS carrier/deramp, interferogram/flatten sign,
sinc interpolation та coherence primitives. 29 випадків використовують
реальні Sentinel-1 IW1/IW2/IW3 annotation й precise EOF. Наявний SAFE fixture
має порожні measurement TIFF, тому його не названо real-SLC тестом.

Шість `MEASURED_DIFFERENCE` є явними діагностичними порівняннями різних
математичних алгоритмів: п'ять Lanczos проти original cosine-table sinc і
один amplitude-weighted coherence проти phase-only coherence. Для них не
встановлено фіктивних PASS thresholds. Окремі режими
`resampling_kernel="isce2_table"` та `coherence_estimator="isce2_phase_only"`
перевірені проти відповідних оригіналів і підключені до pair/TOPS workflow.

Результат не охоплює весь Fortran resamp_slc, CUDA execution, повний
real-SLC TOPS/ESD, full topo/geo2rdr, full-scene mosaicking або RAW-to-IPF.
Матриця покриття й відмінностей: `docs/UPSTREAM_SUBSET_VALIDATION.md`.

## Реальні RAW packet references

Виконано повторне декодування із встановленого wheel 0.3.0 через ізольований
Python. Pinned s1isp commit:
`b40ba344c5871e90034cef62387417458f714e2b`.

| Packet | Complex samples | Максимальна абсолютна похибка |
| --- | ---: | ---: |
| 000008-txcal | 3034 | 0 |
| 000000-noise | 21558 | 0 |
| 000408-echo | 21558 | 2.6973982585e-6 |

Допуски: `rtol=2e-7`, `atol=3e-6`. Hashes, installed package path і статус
ізоляції: `RAW_PACKET_COMPARISON.json`. Це перевірка sample decoding.

## Попередні компоненти й регресії

Повний фінальний pytest також охоплює SAFE/EOF, range-Doppler geometry,
TOPS/ESD, multi-burst/multi-swath scene/stack, ICU/tiled ICU, рельєфні маски,
атмосферну корекцію, phase closure, HDF5 export, host adapters і qualification.

Раніше виконані original ICU residue/tree/grass comparisons і великий
3072×3072 tiled benchmark збережено в `ICU_UPSTREAM_COMPARISON.json` та
`ICU_TILED_BENCHMARK.json`. Це попередні окремі вимірювання незмінених ядер,
а не новий benchmark усієї версії 0.3.0. SNAPHU backend до пакета не входить.

## Встановлений пакет і комплектування

Self-test запущено через `python -I` із `/tmp`, поза source tree.
Import походить із `site-packages`. Пройшли 11 груп: orbit, Doppler sinc,
FFT, ICU, Huffman/bpack/bitstruct, RAW focusing, calibrated antenna native,
ERFA rotation, ISCE2 compatibility profiles, terrain, TIFF/HDF5/Unicode.
Звіт: `installed-self-test-linux.json`.

Байти всіх **45 Python-файлів** встановленого пакета та Windows/Linux
verification wheels збігаються з фінальним `src/isce2_s1/`. Hashes native
source files збігаються з Windows cross-build report. Встановлений self-test,
ISCE2 subset runner і calibrated RAW report мають однаковий engine hash:

```text
d498f11ef70b3fa11284402ba8ed15dfed4d33cb381285960a9b9f8646a60d7b
```

Windows DLL: PE32+ AMD64, **399360 bytes**, Zig 0.15.2.
SHA-256:

```text
69f6a7f6e75ca715af6b0703ea0500a4a099e85ff8bf0b1acd1ed44867ebeb00
```

Усі 8 C ABI symbols присутні, включно з `s1_backproject_calibrated`.
Власна DLL імпортує лише Windows system libraries. Runtime wheels
NumPy/SciPy/h5py/ERFA містять власні native dependencies і notices.

Windows wheel: `isce2_s1-0.3.0-py3-none-win_amd64.whl`, **463660 bytes**.
SHA-256:

```text
aec284fd2546754ae7ef52a807bfb4a7c21649308da49411c83b4f74ebd33b1b
```

`Root-Is-Purelib: false`. Власна DLL використовує C ABI/ctypes, тому wheel
має `py3-none-win_amd64`; bundled dependency wheels відповідають CPython 3.12.
Офлайн payload містить **2715 файлів, 165163896 bytes**. Python interpreter
і фінальний host installer до цього payload не входять. Host має включити
приватний Python або frozen runtime, як описано в `packaging/host.spec`.
Під час обробки немає pip, WSL, сторонніх SAR subprocess або downloads.

Докази: `PACKAGING_INSPECTION.json`, `WINDOWS_PAYLOAD_MANIFEST.json`,
`SOURCE_DISTRIBUTION_INSPECTION.json` та `prebuilt/windows-x86_64/build-report.json`.

## Залишкові межі й необхідні перевірки host

1. Автоматична RF-chain калібровка реалізована для S1A/B. Окрема S1C/D
   RF-chain reconstruction ще не реалізована. Ненульовий AUX azimuthTimeBias
   відхиляється, доки не встановлено його підтверджену sign convention.
2. Для IPF ExtendedTapered/ExtendedFlat потрібний фактичний filter profile
   або незалежний фізичний RCS еталон. Точну форму не підмінено припущенням.
3. Antenna mount, EOP, steering та відповідні AUX/orbit/DEM мають описувати
   конкретне acquisition. LUT не містить повної 2D antenna coupling; diffuse
   radiometry використовує задокументовану локальну beta-plane апроксимацію.
4. DLL не виконувалася на Windows. `tools/build_windows.ps1` та Windows CI
   мають перевірити native build, pytest, installed self-test й frozen host.
5. Повний real RAW/IPF та real scene/stack ISCE2 oracle набір не надано.
   Науковий допуск має спиратися на фактичні product arrays, незалежні
   еталони, preregistered tolerances і потрібні execution receipts.

Host `insar-monitor-p04` досліджено read-only на commit
`b0451326f56f55b766a503870244790ea002cb5e`. Worker/selector, downstream HDF5
reader, AOI→GeoGrid та installer integration ще потрібно підключити у host.
Готові адаптери й порядок роботи містяться в `CODEX_HANDOFF_UK.md`.

`scientific_acceptance` не змінюється вручну. У коді є qualification mechanism
для конкретного перевіреного scope; synthetic reports закономірно лишаються
false. Повна тотожність усім алгоритмам ISCE2 не заявлена. Наявний пакет
можна імпортувати для інтеграції, але цей звіт не називає його універсально
валідованим на 100% або готовим інсталятором host-застосунку.

Історичні версії звітів збережено в `reports/v0.1.0/` і `reports/v0.2.0/`.
Їхні результати не підміняють фінальні перевірки 0.3.0, наведені вище.

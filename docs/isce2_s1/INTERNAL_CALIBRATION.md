# Автоматичне внутрішнє калібрування Sentinel-1 RAW

Версія 0.3.0 читає справжні калібрувальні packets Sentinel-1A/B,
оригінальні AUX_INS та AUX_PP1 і формує комплексні replica, поправки
інструментального drift, receive attenuation та затримки для кожного
вибраного імпульсу. Функції працюють усередині процесу програми. Вони не
запускають IPF, ISCE2, conda, WSL чи мережеві завантаження.

`raw_auxiliary.py` читає початкові XML-поля, `raw_calibration.py` відновлює
калібрування, `raw_preprocessing.py` вимірює статистику I/Q та виконує
корекцію receiver gain variation. `focus_raw` викликає всі три частини та
зберігає їхні фактичні вхідні дані й результати у manifest.

## Вхідні дані та виклик

```python
from isce2_s1.focus import FocusConfig, focus_raw
from isce2_s1.raw import RawSelection
from isce2_s1.raw_calibration import InternalCalibrationConfig

calibration = InternalCalibrationConfig(
    aux_ins="prepared/S1A_AUX_INS.SAFE",
    aux_pp1="prepared/S1A_AUX_PP1.SAFE",
    product_id="IW_SLC__1",
    ascending_node_time=acquisition_ascending_node_utc,
    replica_source="aux",
    maximum_sequence_seconds=30.0,
    maximum_interpolation_gap_seconds=30.0,
    maximum_extrapolation_seconds=0.0,
    memory_limit_mb=1024,
)

result = focus_raw(
    "prepared/measurement.dat",
    orbit,
    ellipsoidal_dem,
    "work/focused",
    platform="S1A",
    latitudes=output_latitudes,
    longitudes=output_longitudes,
    selection=RawSelection(swath_number=instrument_swath_code),
    config=FocusConfig(),
    internal_calibration=calibration,
    calibration_raw_paths=[
        "prepared/measurement.dat",
        "prepared/calibration_initial.dat",
        "prepared/calibration_final.dat",
    ],
)
```

Імена тут позначають підготовлені файли, а змінні - виміряні дані
acquisition. Не підставляйте прикладний час або номер swath у реальний
запуск. `product_id` - точний запис AUX_PP1, включно з подвійним
підкресленням. `ascending_node_time` - UTC POSIX seconds справжнього
ascending-node crossing, що задає початок часової осі PG model AUX_INS.
Це не час початку обрізаного RAW-файла.

Для AUX дозволені data XML або SAFE-папка з одним відповідним XML у
`data/`. Дані AUX мають належати конкретному acquisition. Читач перевіряє
місію в стандартному імені файла, структуру, cardinality, скінченність
значень і точний product ID, але сам не встановлює дату заміни auxiliary
release. XML не містить повного інтервалу чинності. Такий вибір належить
підготовці acquisition, а фактично прочитані bytes мають SHA-256.

`calibration_raw_paths` за замовчуванням містить основний RAW-файл. Якщо
провайдер розділив measurement, initial/final calibration або receive
channels, передайте потрібні файли явно. Допускаються до 16 різних файлів.
Для VH/HV потрібні відповідні co-polarization TX/TA/EPDN/APDN та фактичний
RxCal цільового receive channel. Відсутній RF-шлях не замінюється одиницею.

Параметр `internal_calibration` взаємовиключний із зовнішнім словником
`calibration`. `replica_source="aux"` читає `chirpReplicaSource` AUX_PP1.
Явні `"extracted"` і `"nominal"` змінюють тільки джерело image replica й
фіксуються у provenance. Nominal replica береться з AUX_INS, а measured
PG та Image RxCal однаково потрібні. Nominal режим не використовується як
автоматична заміна невдалої реконструкції.

## Packet selection, PCC та RF-реконструкція

Instrument swath codes зіставляються з логічними IW1/IW2/IW3 через
`timelineList/swathMapList` оригінального AUX_INS. Номер 2 у header сам по
собі не означає IW2. ECC, data-take ID, instrument-configuration ID,
поляризація, PRI counters та waveform parameters перевіряються перед
використанням samples.

Реалізовані original-schema PCC methods:

| AUX method | Комплексна операція |
| --- | --- |
| `PCC2` | Чергування знаків у заданому AUX-порядку і ділення на кількість вибраних pulses. |
| `Average` | Комплексне середнє вказаних pulses, зокрема APDN. |
| `Isolation Subtraction` | TXH мінус виміряний TXH isolation, без зайвого ділення на 2. |
| `PCC2 And Isolation Subtraction` | PCC2, після якого віднімається відповідний isolation signal. |

`order` має індексацію від 1 всередині цілісного run одного типу signal.
Header `tx_pulse_number` позначає waveform selector і не використовується
замість PCC ordinal. Тривалість run і Image/Full bandwidth беруться з
timeline. Обірваний, неоднозначний або несумісний run відхиляється.

Для S1A/B у частотній області реалізовано DAD 4-32/4-33:

```text
replica = IFFT( FFT(TxCal) * FFT(RxCal) * FFT(TaCal)
                / (FFT(EpdnCal) * FFT(ApdnCal)) )
```

Перед діленням перевіряється спектральна підтримка chirp band. Нульовий
або надто слабкий знаменник усередині неї дає `RAW_CAL_SPECTRAL_NULL`.
Непідтримані позасмугові bins виключаються з явним лічильником. Штучної
epsilon-регуляризації виміряного RF-шляху немає. Bypass saturation має
окремий контроль; за замовчуванням насичені calibration samples заборонені.

Підтримуються imaging calibration modes 0 і 1 за packet specification.
Characterization modes PCC32 і RF672 мають інші послідовності та
відхиляються. Коди mode не переіменовуються на вигадані PCC1/PCC3.
RF-мережа S1C/D відрізняється; поточний автоматичний reconstruction для
неї повертає `RAW_CAL_PLATFORM`. Це не обмежує окремий декодер їхніх packets.

## Replica, PG та часові конвенції

Linear correlation має достатнє zero padding; уточнення fractional peak
зберігає комплексну фазу. Image replica зіставляється з nominal chirp,
перевіряється за IRW, PSLR та ISLR, після чого початок chirp переноситься
до індексу 0. Амплітуда та residual phase апроксимуються поліномами зі
заданими межами похибки. Це окрема обчислювальна реалізація, а не заява
про побітове відтворення IPF phase-unwrapping implementation.

PG визначається за першим валідним виміряним Full-band reference. DAD
4-36..4-38 задає `PGref / complex_correlation_peak` із множником
`meanRxCalPow(reference_swath) / meanRxCalPow(target_swath)`. Це саме
відношення power з опублікованого рівняння. Додатковий квадратний корінь
або нормування correlation peak для отримання бажаного числа не вводяться.
`PGref` походить з offline calibration AUX_INS.

Виміряні PG проходять relative та absolute validation. Чинна AUX
specification 3/14, Table 4-10, виправляє старі коментарі XSD:

| Параметр | Фактично використані одиниці |
| --- | --- |
| `maxXCorrPulseIrw` | 3-dB width у початкових samples. |
| `maxXCorrPulsePslr`, `maxXCorrPulseIslr` | dB. |
| `maxPgAmpError` | Абсолютна різниця dimensionless amplitude, без dB. |
| `maxPgPhaseError` | Radians; circular phase difference. |
| `maxNumInvalidPgValFraction` | Частка всіх PG candidates, включно з відхиленими Full-band sequences. |

Валідні PG інтерполюються лінійно в комплексній площині. Реалізація
використовує часові мітки received pulses, а не окрему інтерполяцію
wrapped angles. Це відповідає line interpolation за сталої PRI; при
змінній PRI часова параметризація явно відрізняється від буквального
IPF absolute-line-number правила. Довгі gaps і extrapolation обмежені
конфігурацією. За замовчуванням extrapolation заборонена. Якщо AUX_PP1
вибирає PG model або валідних measured points недостатньо, запуск
завершується з reason code; PG model не стає прихованою заміною.

RX attenuation береться з header. Відмінність Echo/Image RxCal gain
враховується амплітудним множником
`10**((ImageRxCal_gain_db - Echo_gain_db)/20)`.

| Результат для focuser | Конвенція |
| --- | --- |
| `instrument_gain` | RAW після preprocessing ділиться на цей комплексний gain. |
| `range_delay_bias_seconds` | Додається до fast-time origin; дорівнює `-measured_internal_delay - AUX_swstBias - trimmed_chirp_origin`. |
| `transmit_time_bias_seconds` | Узгоджує actual RANK-earlier TX latch з AUX_INS `deltaTXLatch`. |
| `replica_for_pulse(i)` | Complex64 chirp-start template на receive sample rate цього pulse. |
| `quality` | Біт 1: measured PG; біт 2: явно дозволена extrapolation; біт 4: змінена RX attenuation. |

Focuser використовує unit-RMS replica та linear matched filter, поділений
на її energy. Ця filter convention відокремлена від початкових одиниць
RF-реконструкції та PG correlation. Саме внутрішнє калібрування не
встановлює absolute backscatter scale. Для цього потрібні фактичні
antenna response, acquisition geometry та radiometry, описані в
`ANTENNA_RADIOMETRY.md`.

Ненульовий `azimuthTimeBias` наразі дає `RAW_CAL_AZIMUTH_BIAS`. AUX
specification визначає його у секундах, але переглянуті DAD 2.2/2.5 та
оригінальна XSD не визначили однозначно знак застосування до цієї TX
датування. Знак не виводиться за аналогією зі SWST або підгонкою цілі.
Перевірений поточний AUX-приклад має нульове значення. Підтримка іншого
значення потребує підтвердженої конвенції, а не відкидання самого поля.

## RAW preprocessing із початкових AUX flags

`prepare_raw_preprocessing(raw_path, *, platform, selected_pulses, config,
cancelled=None)` повертає план з `correct_samples(pulse_index, samples)`,
`metadata` і `input_paths`. `focus_raw` вже застосовує його перед PG
division. Повторно викликати його у host adapter не потрібно.

Параметри `statistics_maximum_lines=128`, `statistics_minimum_samples=1024`
та `preprocessing_chunk_samples=16384` належать тому самому
`InternalCalibrationConfig`. Вибираються рівномірно розташовані повні
echo lines для кожного swath, polarization, receive sample rate та
attenuation. Декодується один packet за раз. Зберігаються фактичні
sample counts, means, variances, correlation support і packet hashes.

Використовуються всі чотири оригінальні `commonProcParams` flags:

1. `correctIQBiasFlag`: віднімаються measured means I і Q. Документ
   друкує додавання μ в equations 9-1/9-2, хоча section 9.2.1 вимагає
   zero mean. Тому implementation явно задає additive offset як
   `-measured_mean` і фіксує цю конвенцію у manifest.
2. `correctIQGainImbalanceFlag`: Q множиться на `sigmaI/sigmaQ`.
3. `correctIQOrthogonalityFlag`: для кожної sampled line обчислюється
   centred I/Q correlation, потім Fisher transform, середнє transform і
   `theta=asin(tanh(meanZ))` за DAD 4-10..4-23. Корекція має порядок
   `Q = Q/cos(theta) - I*tan(theta)` після gain correction.
4. `correctRxVariationFlag`: застосовується GV1/GV2 оригінального
   `rxVariationCorrectionParamsList`, окремо для H/V receive channel.

Statistical significance зберігається як діагностика. Старі ASAR nominal
replacement constants, які не надані в Sentinel AUX, не вигадуються.
Вихід за actual AUX mean/stddev limits або сингулярна enabled I/Q
correction дає явну помилку. Виміряний RAW mean може містити coherent
scene contribution; statistics subset і її придатність залишаються
частиною реальної qualification, а не припущенням про незалежну істину.

Для GV використовується час від кінця TX у поточній PRI, який визначає
відновлення receiver. Це інший TX, ніж RANK-earlier pulse, що створив
echo. `Delta = SWST + decimation_suppression - current_TX_duration`;
`ts = sample_index / sample_rate`. Обидві осі переводяться у microseconds.
`gainTrendCoefficients` мають порядок `p0..p4,q0..q2`, а
`gainOvershootCoefficients` - `a,b,c,d,phi`:

```text
t1 = ts + Delta
GV1_dB = (p4*t1**4+p3*t1**3+p2*t1**2+p1*t1+p0)/(q2*t1**2+q1*t1+q0)
GV2_dB = a*exp(-b*ts)*sin(d*ts+phi)+c
corrected = complex_samples * 10**(-(GV1_dB+GV2_dB)/20)
```

Останній знаменник 20 виникає з inverse square root power gain у DAD
9-16. Корекція обчислюється блоками зі збереженням абсолютного sample
index. Сингулярна polynomial denominator, невизначений часовий support
чи numeric overflow не маскуються.

## Перевірки та межі результату

Dedicated tests охоплюють complex RF transfer functions, PCC scale,
isolation leakage, fractional correlation phase, temporal support,
original XML counts/units, malformed modes, saturation, cancellation,
memory limits, усі чотири polarization combinations, current-PRI GV
timing та I/Q correction order. Test writer незалежно кодує CCSDS headers
і 10-bit bypass payload. Він позначений `SYNTHETIC` і не доступний як
runtime fallback.

`tests/test_raw_calibration_focus.py` пропускає encoded calibration
sequences та фізично змодельований point echo через справжній decoder,
calibration, RAW preprocessing, range compression і native focus. До
echo додані ненульові I/Q bias, GV1/GV2, measured drift, attenuation та
delay. Перевіряються target amplitude/phase, gain/delay artifacts, hashes,
replica masks і manifest. Окремо зчитано справжні початкові AUX_INS та
AUX_PP1: 88 channel records, 30 timelines, 46 receiver models. Це
перевірка реального layout, а не повна real-acquisition calibration.

Ці тести не підміняють незалежний RAW/SLC reference comparison, перевірку
реальної calibration target чи запуск DLL у Windows. `scientific_acceptance`
не стає true лише тому, що reconstruction і фокусування завершилися.
Thermal-noise estimation/removal, повна еквівалентність IPF та S1C/D RF
reconstruction не випливають із підтримки цього S1A/B calibration chain.

## Первинні джерела

- [Sentinel-1 Level 1 Detailed Algorithm Definition, issue 2/5](https://sentiwiki.copernicus.eu/__attachments/1673968/DI-MPC-IPFDPM%20-%20Sentinel-1%20Level%201%20Detailed%20Algorithm%20Definition%202022%20-%202.5.pdf?inst-v=4318c067-be91-4544-be2e-16af66246c9f): sections 4.1, 4.2, 6.1, 9.2, 9.4.
- [DAD issue 2/2, independently inspected equation rendering](https://sentinels.copernicus.eu/documents/247904/1877131/Sentinel-1-Level-1-Detailed-Algorithm-Definition): correlation and PG equations 4-36..4-38.
- [Sentinel-1 IPF Auxiliary Product Specification, issue 3/14](https://sentiwiki.copernicus.eu/__attachments/1673968/S1-RS-MDA-52-7443%20-%20Sentinel-1%20IPF%20Auxiliary%20Product%20Specification%202024%20-%203.14.3.pdf?inst-v=9f656354-53b4-4d2a-9723-0ba1bdefc2fd): Table 4-10 and AUX_INS section 6.
- [Sentinel-1 packet protocol, issue 13](https://sentiwiki.copernicus.eu/__attachments/1673968/S1-IF-ASD-PL-0007%20-%20Sentinel-1%20SAR%20Space%20Packet%20Protocol%20Data%20Unit%202014%20-%2013.0.pdf): signal types, calibration modes, dynamic headers, receive gain and RANK.
- [SAR-MPC original auxiliary products](https://sar-mpc.eu/sar-mpc-products/): files used to inspect actual XML/XSD layout. The processor requires the user's acquisition-specific files; downloaded research examples are not built-in calibration defaults.

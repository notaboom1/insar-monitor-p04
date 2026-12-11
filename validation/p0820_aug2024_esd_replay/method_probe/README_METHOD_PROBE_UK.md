# Виклик фактичного SNAP Average без GPT та растрів

Цей probe запускає **справжній метод установленого JAR** `SpectralDiversityOp.estimateAzimuthShiftWithAverage` через Java reflection. Він не створює GPF graph, не викликає `initialize()` або `getTargetProduct()`, не читає DIMAP/SAFE та не змінює встановлені JAR.

Режим результату: `method_only_sparse_replay`. Це не capture історичного dense block 4 і не наукова валідація рушія.

## Передумови

- Python із NumPy.
- Наявна інсталяція SNAP із JAR та залежностями.
- Сумісний повний JDK із source-file launcher та модулем `jdk.compiler`; для підготовки перевірено Java 21. Окремий `javac.exe` не потрібен. Bundled runtime SNAP може не містити compiler, тому шлях до Java задається явно.
- Розпакований серпневий replay bundle, каталог із `diagnostics/`.

Probe перевіряє JAR проти зафіксованого SHA-256 `b8d705e941840d96ef9a9bda798909acbabbc51ac6e51f8229ba888a6684ee2b`. Ідентичність фактично завантаженого класу перевіряється повторно через CodeSource. Підміна копією формули замість installed class не проходить ці перевірки.

## Один запуск у PowerShell

Із каталогу, де лежать `run_snap_average_probe.py` та `SnapAverageProbe.java`, виконайте команду нижче, підставивши **наявні локальні шляхи**. Шлях до JDK наведено як приклад, його існування на вашому комп'ютері не перевірено.

```powershell
python run_snap_average_probe.py --bundle-dir "C:/path/to/unpacked/validation/p0820_aug2024_esd_replay" --snap-home "C:/Program Files/esa-snap" --operator-jar "C:/Program Files/esa-snap/microwavetbx/modules/eu-esa-microwavetbx-sar-op-sentinel1.jar" --java "C:/Program Files/Java/jdk-21/bin/java.exe" --output-dir "C:/path/to/output/snap_average_method_probe" --timeout-seconds 90
```

Для кожного запуску потрібен новий або порожній output directory. Попередні результати не перезаписуються й не можуть бути прийняті за результат нового виклику. `--timeout-seconds` має бути від 1 до 90. Шляхи з пробілами й Unicode передаються окремими argv, а довгий список JAR читається самим Java-кодом як UTF-8. Повний classpath не вставляється в командний рядок Windows.

## Що виконується

Python зберігає три контрольні та один реальний sparse набір у простому big-endian binary. Формат: magic `P0820AVG`, version=1, case count; для кожного набору UTF-8 назва, dt, N і три double[] у порядку phase, raw weight, spectral separation. Нульові ваги та повна довжина N збережені.

Java створює URLClassLoader для JAR установленого SNAP, перевіряє actual CodeSource та hash, конструює фактичний operator object, задає його `azimuthTimeInterval` та викликає публічний Average-метод. Приватне поле встановлюється лише в цьому тимчасовому об'єкті.

| Набір | N | Очікувана Python source-формула, px |
|---|---:|---:|
| phase=0.2, df=2500 Hz, dt=0.002 s, weight=1 | 16 | 0.006366197723675814 |
| Ті самі дані, всі weights=0.5 | 16 | 0.012732395447351628 |
| Перший набір плюс одна нульова вага | 17 | 0.006764085081405552 |
| Збережені SNAP DD / raw Linear weights / spectral separation | 2330 | -0.005952568489871962 |

Це **очікувані значення за pinned source-формулою**. Фактичні returns окремого sparse method-only запуску збережені в `probe_result.json`; цей запис не є dense block 4 replay.

Для sparse набору normalized resultant близько 0.06958576. Збіг Java/Python Average тут встановить поведінку методу на збережених числах; він не зробить слабкий ESD сигнал якісним.

## Вихід і діагностика

- `probe_result.json`: підсумок, очікувані Python values, Java values та різниці.
- `java_method_result.json`: фактичний результат Java, лише якщо процес зміг його записати.
- `java_stdout.log`, `java_stderr.log`: повний вихід і `PROBE_STAGE` timestamps.
- `average_method_inputs.bin`: точні аргументи всіх чотирьох викликів.
- `classpath_jars.txt`, `classpath_jars.json`: шляхи залежностей; requested operator JAR перший.
- `java_command.json`: точний argv запуску.

Чисельний допуск порівняння `1e-10 px` застосовується лише до замкнутої Average-формули. Статус `completed` означає, що фактичний installed method викликано і всі чотири повернення збіглися в цьому допуску. `scientific_acceptance` завжди залишається false.

Коди завершення: 0 - Java/Python збіглися; 2 - проблема шляхів, hashes, loading, constructor, reflection або timeout; 3 - виклики завершені, але числове порівняння не пройшло. У разі timeout процес завершується, часткові stdout/stderr зберігаються. Останній `PROBE_STAGE` локалізує loading/constructor/method етап, наскільки дозволяє журнал.

Плоский список JAR може не відтворити всю модульну структуру конкретної SNAP-інсталяції. Якщо class loading або constructor потребує додаткового bootstrap, probe збереже точну помилку. Це не є відмовою ESD і не привід повертатися до повного GPT-прогону без з'ясування помилки.

## Що вже перевірено під час підготовки

- Java source-file launch успішно скомпілював увесь файл та зайшов у `main`; без required arguments отримано очікувану контрольовану відмову.
- Python-форми трьох аналітичних контролів перевірено за незалежними замкнутими виразами.
- Binary export/round-trip точно зберіг усі масиви, N і нульову вагу.
- Реальний NPZ дає 2330 семплів та відомий fingerprint.
- Відсутній JAR спричиняє швидку відмову до Java invocation.

Sparse method-only прогін у цьому каталозі виконав встановлений SNAP JAR із SHA-256 `b8d705e941840d96ef9a9bda798909acbabbc51ac6e51f8229ba888a6684ee2b`; усі чотири окремі набори збіглися з Python у межах `1e-10 px`. Він не захоплював dense overlap block і не є науковою валідацією.

## Окремий dense array replay

Для нового повного block input передавайте `--dense-input <npz> --dense-only`. У цьому режимі runner не відкриває попередній sparse fixture і не повторює чотири завершені method-only перевірки. NPZ має містити `dd_phase_rad`, `raw_linear_weights`, `spectral_separation_hz` і scalar `azimuth_time_interval_s`; значення не проріджуються, raw weights не нормуються, нульові ваги лишаються у повному N. Runner зберігає hash NPZ та окремі canonical float64 fingerprints.

За наявності historical SNAP log додайте `--historical-block-log <path>`. Порівняння з block 4 буде числовим: воно не доводить, що історичний оператор бачив ті самі I/Q arrays, rectangles чи spectral indexing.

Якщо SNAP runtime не містить `jdk.compiler`, JAR helper можна скомпілювати окремим сумісним Java-компілятором і передати каталог класів через `--compiled-class-dir`; інакше лишається звичайний Java source-file launcher.

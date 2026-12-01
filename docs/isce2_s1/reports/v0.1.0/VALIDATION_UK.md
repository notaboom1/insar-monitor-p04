# Звіт перевірок ISCE2 S1 Embedded 0.1.0

Дата: 30 листопада 2026 року.

## Фактичний результат

Підготовлено вихідний пакет вбудованого Sentinel-1 IW процесора, адаптер до
контрактів `insar-monitor-p04`, Windows x64 DLL і wheel
`dist/isce2_s1-0.1.0-py3-none-win_amd64.whl`.

Повний набір тестів на Linux: **208 passed, 8 subtests passed**, без пропусків,
помилок або падінь. JUnit містить 216 записів з урахуванням subtests.
Окремо встановлено Linux wheel та всі чотири runtime-залежності у нове ізольоване
Python-середовище. Встановлений модуль успішно виконав `self-test --require-native`.

Windows DLL фактично скомпільована, але не виконувалася на Windows.
Реальні сцени Sentinel-1 та контрольний процесор ISCE2 не запускалися.
Повний інсталятор застосунку не збирався, його репозиторій не змінювався.
Тому це перевірений пакет коду для інтеграції, а не підтверджений науковий
реліз або готовий інсталятор усього застосунку.

## Матриця перевірок

| Перевірка | Результат | Межа висновку |
| --- | --- | --- |
| Увесь pytest набір | 208 тестів і 8 subtests пройдено | Linux, Python 3.12.14, контрольовані дані |
| Native Hermite та sinc | Native і NumPy перевірки пройдено | Числові тотожності й контрольовані сигнали |
| SAFE/EOF | Перевірки XML, орбіт, TIFF, масок і staging пройдено | Згенеровані fixtures, включно з complex int16 TIFF |
| Наскрізна пара | SAFE -> геометрія -> суміщення -> IFG/coherence -> unwrap | Синтетична фізично узгоджена сцена |
| ESD | Відновлення внесеної часової поправки, повторне суміщення, контроль залишку | Контрольоване перекриття burst |
| Спільний стек | Три дати, master посередині часу, пари без master, фазове замикання | Синтетичний стек |
| HDF5 | Схема, знак, datasets, masks, bperp, хеші, потоковий запис | Контракт файлів, не фактичний запуск MintPy |
| Скасування і помилки | Cancellation/deadline, стан manifest, закриття memmap/HDF5 | Перевірені програмні сценарії |
| Host-адаптер | Master, preparation digest, SAFE/EOF/DEM хеші, masks | Контракти перевіреного host commit |
| Wheel policy | 16 перевірок платформи, native файлів і metadata | Забороняє універсальний native wheel та змішані бібліотеки |
| Встановлений Linux wheel | Native self-test пройдено в ізольованому venv | Запуск поза деревом коду, всі залежності всередині venv |
| Windows cross-build | PE32+ AMD64 DLL з трьома потрібними exports | Збирання та інспекція, без Windows execution |
| Windows wheel | py3-none-win_amd64, Root-Is-Purelib: false | 19 Python-файлів і DLL збігаються з вихідними байтами |
| Запуск на Windows | Не виконано | Потрібен Windows runner або машина розробника |
| Frozen host / інсталятор | Не виконано | Є spec, PowerShell recipe та CI workflow |
| Реальна пара/стек проти ISCE2 | Не виконано | Потрібні реальні SAFE, EOF, DEM та фактичний oracle |

## Відтворюваність

Повний запуск тестів:

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=src python -m pytest -q --junitxml=reports/pytest-junit.xml
```

Відключено автозавантаження сторонніх pytest plugins середовища; тести цього
пакета і native backend не відключалися. `reports/environment.json` містить
версії, JUnit summary, кількість рядків і підтвердження хешів native джерел.

Встановлення перевірено в новому `venv` без `system-site-packages`.
Встановлено побудований Linux wheel і точні версії з
`requirements-windows.lock`. `PYTHONPATH` було прибрано, робочий каталог
знаходився поза вихідним деревом. Шляхи імпорту `isce2_s1`, NumPy, SciPy,
tifffile і h5py перевірено: усі походили з цього нового середовища.

Self-test перевірив орбітну інтерполяцію, Doppler-aware sinc, SciPy FFT та
TIFF/HDF5 у каталозі з пробілами й кирилицею. Він явно записує
`synthetic_only: true` та `scientific_acceptance: false`.

Початкова спроба перевірки в venv зі спільними system packages не побачила
`tifffile`, встановлений у user site основного середовища. Це зафіксовано в
`installed-linux-wheel.txt`. Завершальна перевірка використовувала повністю
ізольовані залежності і пройшла; її журнал має назву
`installed-isolated-linux-wheel.txt`. Помилкову початкову спробу не приховано.

## Native Windows artifact

Компілятор: Zig 0.15.2, ціль `x86_64-windows-gnu`, C/C++17, `-fno-fast-math`.
Повні команди і SHA-256 джерел є в
`prebuilt/windows-x86_64/build-report.json`.

SHA-256 DLL:

```text
3ab546f507ac7805b6259597b7c17e4177897d553aed609f5d03c58b6a70a866
```

Exports: `s1_native_version`, `s1_orbit_interpolate`, `s1_resample_complex`.
Інспекція таблиці imports виявила лише `KERNEL32.dll` та системні UCRT DLL.
Це не замінює запуск і перевірку залежностей у цільовому Windows host.

Wheel містить цю DLL, усі runtime Python-модулі та LICENSE/NOTICE і повідомлення
toolchain. `reports/windows-wheel-inspection.json` містить його остаточний
SHA-256, розмір, metadata та перелік ліцензій. Залежності NumPy/SciPy/tifffile/h5py
і Python-інтерпретатор не вкладені в сам wheel; їх збирає host packaging.

## Походження і відмінності

ISCE2: release 2.6.5, commit `b7702cfbd571681a133ebc5c3b23a10c78d52706`.
Незмінний `orbitHermite.c` збережено з upstream, разом з його походженням і
ліцензіями. Carrier та фазові формули перенесено за відповідними вихідними
файлами. SAFE reader, геометричний solver, Lanczos resampler, ESD fit та
quality-guided unwrap реалізовані в цьому пакеті. Детальна карта відповідності:
`docs/SOURCE_AUDIT.md`.

Host-контракти перевірено за `notaboom1/insar-monitor-p04`, commit
`b0451326f56f55b766a503870244790ea002cb5e`. Новий engine не підміняє старі
ISCE2 manifests і не генерує порожні контрольні outputs для обходу перевірок.

## Що ще необхідно перед випуском застосунку

1. Підключити адаптер до worker і новий engine до preparation/selection у host.
2. Виконати `tools/build_windows.ps1 -FreezeSmokeHost` на Windows x64, зберегти
   реальні build/test logs і перевірити зібраний host у потрібному інсталяторі.
3. Провести порівняння реальної пари та стеку з pinned ISCE2, використавши
   однакові дані, маски, datum, grid, етап обробки та наперед визначені допуски.
4. Для workflow, який потребує складного unwrap, shadow/layover або злиття
   multi-swath, реалізувати та перевірити відповідні компоненти чи явно
   обмежити підтримуваний сценарій. Поточний пакет цього не імітує.

`COMPLETED` у manifest означає виконану обробку і структурну перевірку.
Науковий допуск залишається `false` незалежно від успіху синтетичних тестів.

## Файли доказів

- `pytest.txt`, `pytest-junit.xml`: повний результат тестів.
- `environment.json`: середовище, кількість тестів і статистика коду.
- `installed-isolated-linux-wheel.txt`, `installed-selftest-linux.json`:
  встановлений модуль з ізольованими залежностями.
- `windows-wheel-build.txt`, `windows-wheel-inspection.json`: збирання wheel
  і перевірка його складу.
- `prebuilt/windows-x86_64/build-report.json`, `cross-build.log`: фактичне
  cross-збирання DLL та інспекція PE.

# Перевірка ISCE2 S1 Embedded 0.2.0

Дата: 30 листопада 2026 року. Платформа виконаних перевірок: Linux x86_64,
CPython 3.12.14. Ціль поставки: Windows AMD64, вбудований процесор на базі
CPython 3.12; рецепт Windows CI також охоплює CPython 3.13.

## Підтверджений результат

Фінальний прогін у чистому virtualenv без system site-packages:

```text
381 passed, 23 subtests passed in 17.49s
```

Команда:

```text
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 build/release-check-env/bin/python -m pytest -q --junitxml=reports/pytest-linux.xml
```

Журнал: `pytest-linux.log`. Машинний звіт: `pytest-linux.xml`.
Встановлені залежності: NumPy 2.3.5, SciPy 1.17.0, tifffile 2026.5.15,
h5py 3.16.0, bpack 1.3.1, bitstruct 8.24.0. `pip check` не виявив
пошкоджених залежностей. Повне середовище зафіксовано в `environment.json`.

Це інженерна перевірка реалізації. Вона не означає автоматичної наукової
кваліфікації довільних реальних Sentinel-1 продуктів.

## Що охоплюють тести

| Область | Виконана перевірка |
| --- | --- |
| SAFE/EOF і геометрія | XML/TIFF, дійсна підтримка burst, точні орбіти, native Hermite, range-Doppler, DEM coverage, Doppler-aware sinc. |
| TOPS/ESD і пари | Carrier/deramp/reramp, виміряні перекриття, повторна перевірка residual ESD, coherence, фазовий знак, маски та ресурсні межі. |
| Scene/stack | Єдина GeoGrid, burst/swath фазові зв'язки, спільна опорна геометрія, стек із master усередині списку дат, фазова узгодженість мережі. |
| ICU | Residues, branch cuts, компоненти, winding/noise, детермінізм, маски, некоректні входи, cancellation. |
| Tiled ICU | Цілочисельні зсуви компонент, seams, непідтверджені перекриття, fractional/mixed offsets, суперечливі цикли, memmap та ліміти. |
| Рельєф | Occlusion за DEM, схил/layover, backface, локальний кут падіння, недостатнє покриття та unknown reason codes. |
| Атмосфера | Знак і одиниці затримки, час/epoch, просторове покриття, одноразове віднімання, master-relative stack closure; 3D weather ray integration. |
| RAW | Реальні packet references, обмежений Huffman decoder, BAQ/FDBAQ, PRI/RANK history, chirp/rate transitions, range compression і native backprojection. |
| Часова мережа | Фундаментальні цикли, підтримка component masks, виявлення помилок на ціле число 2*pi без підгонки фазових відліків. |
| HDF5 і ресурси | Geographic bundle, одиниці й маски, chunked export без повносценових копій, пізні NaN, cancellation і очищення тимчасових даних. |
| Host adapter | Канонічна підготовка для трьох IW, ідентичність SAFE/EOF/DEM, hashes, конфігурація, спільний master та формат downstream. |
| Qualification | Заздалегідь задана policy, фактичні NPY/HDF5 масиви, engine/runtime fingerprints, змінені дані, неповний scope та Windows receipts. |

Host repository було прочитано на commit
`b0451326f56f55b766a503870244790ea002cb5e`. Автоматичного внесення змін
або end-to-end запуску GUI/інсталятора host не виконували. Перевірки
адаптерів застосовують відтворений контракт цього commit.

## Native ICU: пряме порівняння з оригінальними ядрами

`ICU_UPSTREAM_COMPARISON.json` містить окрему компіляцію pristine і ported
residue/tree/grass ядер з ISCE3 commit
`edc76bfdc03259b69c265997fe24d5f2250c516d`. Hashes upstream джерел перевірено.

У п'яти числових сценаріях отримано точний збіг phase, components,
branch cuts і residues: багатосмугова ramp, пара residues, winding із
маскованим отвором, шум із багатьма residues та upstream Buckley example.
Reference harness змінює лише зайвий GDAL include, стандартні portability
headers і спосіб подавання масивів у пам'яті.

Ця перевірка стосується названих ядер і сценаріїв. Tiled stitching є окремим
драйвером; він не заявляє тотожності одному глобальному ICU-виклику.
SNAPHU backend не входить до пакета.

## Велика tiled ICU сцена

Окремий фактичний synthetic benchmark, `ICU_TILED_BENCHMARK.json`:

| Показник | Значення |
| --- | ---: |
| Розмір | 3072 x 3072 |
| Пікселів | 9 437 184 |
| Частин | 16 |
| Найбільший native tile | 1 048 576 пікселів |
| Час виконання | 4,16 с |
| Піковий RSS процесу | 269,4 MiB |
| Максимальна похибка ramp після одного глобального фазового відліку | 1,03e-6 rad |
| Максимальна похибка ребра seam | 1,85e-6 rad |

Так перевірено роботу за межами колишнього суцільного ліміту в 4 млн
пікселів. Час та пам'ять належать цьому Linux-середовищу й synthetic ramp,
а не прогнозу швидкості довільної сцени на Windows.

## RAW: реальні packets та незалежний симулятор

Повторне декодування виконано з **встановленого** пакета. Усі три
ESA-derived references з pinned s1isp commit
`b40ba344c5871e90034cef62387417458f714e2b` пройшли порівняння:

| Packet | Комплексних samples | Максимальна абсолютна похибка |
| --- | ---: | ---: |
| 000008-txcal | 3034 | 0 |
| 000000-noise | 21 558 | 0 |
| 000408-echo | 21 558 | 2,6974e-6 |

Допуски порівняння: `rtol=2e-7`, `atol=3e-6`. SHA-256 вхідних packets і
еталонів наведено в `RAW_PACKET_COMPARISON.json`; походження та ліцензія
знаходяться в `third_party/S1ISP_PROVENANCE.json` і `S1ISP_LICENSE.txt`.

Фокусування перевірено незалежним synthetic echo simulator, який формує
packet bytes, після чого використовується production decoder і focuser.
Сценарії охоплюють RANK, змінні PRI/chirp/sample rate, калібрувальний gain і
delay, bistatic light path, cancellation, неповну історію та memmap cleanup.

Повне real RAW-to-ESA-IPF порівняння не виконано. Автоматичне отримання
внутрішньої калібровки, antenna illumination та absolute radiometry не
реалізовані; RAW API приймає зовнішні виміряні калібрувальні дані. Для S1C/D
потрібний явно підтверджений latch-to-transmit offset. Це не оголошується
повною заміною Sentinel IPF.

## Перевірка встановленого пакета

Linux verification wheel встановлено в чистий virtualenv. Self-test
запущено через `python -I` із `/tmp`, поза деревом вихідного коду;
фактичний import походить із `site-packages`.

Пройшли вісім груп: Hermite orbit, Doppler sinc, FFT runtime, ICU residues/
branch cuts, RAW Huffman/bpack/bitstruct, range compression/backprojection,
terrain visibility, TIFF/HDF5 і Unicode paths. Звіт:
`installed-self-test-linux.json`.

Байти всіх **37 Python-файлів** встановленого пакета й обох зібраних wheels
порівняно з фінальним `src/isce2_s1/`. Усі збігаються. Хеші native source
файлів також відповідають Windows cross-build report.

## Windows DLL, wheel та автономний payload

Windows DLL фактично скомпільовано Zig 0.15.2 для `x86_64-windows-gnu`.
Розмір: **394 752 bytes**. SHA-256:

```text
457101e4e37c47963e0c292e1f9dac559ac78eb3c9012c960b590441666d7441
```

Перевірено PE32+ AMD64, усі сім C ABI exports і import table. Власна DLL
залежить лише від `KERNEL32.dll` та перелічених у build report Windows UCRT
system libraries. Це твердження стосується власної DLL; NumPy/SciPy/h5py
постачають свої native dependencies всередині відповідних wheels.

Модульний wheel:

```text
isce2_s1-0.2.0-py3-none-win_amd64.whl
389584 bytes
SHA256 f439d2279f2af01734b60ad578c09e9822f7c67e5794fa7bb241945de1eff7af
```

У wheel встановлено `Root-Is-Purelib: false`, міститься перевірена DLL,
поточний Python-код та upstream/toolchain notices. Його тег не залежить
від CPython ABI, оскільки власна бібліотека підключається через C ABI/ctypes;
runtime dependencies мають окремі CPython/platform tags.

Офлайн staging цього wheel і шести locked runtime wheels для CPython 3.12
виконано: **2691 файл, 163 364 315 bytes**. Python interpreter до payload
не входить. Він має постачатися приватно host-застосунком або frozen build.
Команди: `docs/OFFLINE_BUNDLE_UK.md`.

Докази: `PACKAGING_INSPECTION.json`, `WINDOWS_PAYLOAD_MANIFEST.json`,
`prebuilt/windows-x86_64/build-report.json` і `cross-build.log`.

**Windows DLL не завантажували й не виконували на Windows у цьому
середовищі.** Наявні `tools/build_windows.ps1` та `.github/workflows/windows.yml`
мають виконати native Windows build, pytest, installed self-test,
execution receipts та frozen smoke-host. Успіх цих майбутніх запусків
не підмінено результатом cross-compilation.

## Науковий допуск конкретного запуску

Постійне програмне `scientific_acceptance=false` усунуто з workflow.
`acceptance.py` може обчислити `true` для точно визначеного запуску після
перевірки його output arrays, preregistered policy, незалежних еталонів,
hashes і доказів native Windows виконання. Scope залишається явним.

Для цього релізу не надано повного реального SAFE/EOF/DEM oracle набору й
фактичного Windows execution receipt, тому **жоден реальний scene/stack
workflow тут не оголошено науково кваліфікованим**. `false` у synthetic
звітності означає межу цього конкретного доказу, а не постійну заборону
qualification у коді. Повна еквівалентність усім алгоритмам ISCE2 не заявлена.

Історичні звіти 0.1.0 збережені окремо в `reports/v0.1.0/`.
Їхні числові результати не використовуються як фінальна перевірка 0.2.0.

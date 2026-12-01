# Передача в Codex: вбудований Sentinel-1 модуль

Цільовий репозиторій: https://github.com/notaboom1/insar-monitor-p04
Перевірений під час підготовки commit: `b0451326f56f55b766a503870244790ea002cb5e`.
Пакет не записувався автоматично в цей репозиторій.

## Завдання

Вбудуй цей пакет у чинний застосунок як engine `isce2-s1`. Кінцевий користувач
встановлює лише застосунок, який уже містить Python, модуль, native DLL і
runtime-залежності. Збережи старий ISCE2 adapter для контрольних порівнянь.

## Послідовність

1. **Підключення модуля.** Прочитай README і звіт перевірок. Додай пакет до
   vendor/dependencies вашого checkout, збережи LICENSE/NOTICE. Збери native
   library, виконай pytest і `self-test --require-native`. Окремий commit.
2. **Контракт worker.** Додай `integration/isce2_embedded.py` у
   `src/insar_monitor/processing/`. Підключи engine selector, progress і
   cancellation до наявного worker. Не виконуй SAR усередині HTTP handler.
   Підготовлений manifest має містити реальну identity `isce2-s1` і digest
   обраного релізу. Старий manifest з engine `ISCE2` не перейменовуй вручну.
3. **Downstream.** Приймай прямі HDF5 inputs або coregistered SLC. Старий
   `verify_stack_outputs` очікує іншу структуру ISCE2; не обходь його порожніми
   `filt_fine.unw`, XML або `shadowMask`. Для нового формату використовуй
   `inspect_mintpy_inputs` і чинні наукові admission gates застосунку.
4. **Windows artifact.** Запусти `tools/build_windows.ps1 -FreezeSmokeHost`
   на Windows x64. Підключи `packaging/host.spec` до наявного entrypoint.
   Перевір запуск установленого/frozen host у шляху з пробілами й кирилицею,
   прогрес, скасування, повторний запуск у новому run, відсутність зовнішніх
   середовищ. Збережи фактичні JUnit/build reports. Окремий commit.
5. **Реальна пара.** На явних SAFE/EOF/DEM порівняй geographic lookup,
   coregistered SLC, phase/coherence й overlap residual з pinned ISCE2 2.6.5.
   `tools/compare_reference.py` читає фактичний oracle, не створює його.
   Межі прийнятності задаються до порівняння і не послаблюються для проходження.
6. **Реальний стек.** Порівняй однакові дати, pair network, master, masks і
   spatial support. Перевір часові замикання, connected components, знак LOS
   та незалежну геодезичну валідацію. Лише після цих даних змінюй release gates.

## Важливі відмінності

Лише вказане Hermite-ядро скопійоване з upstream без змін. Carrier/formulas
перенесені, а range-Doppler solver, sinc Lanczos, ESD fit і unwrap реалізовані
в цьому пакеті. Повна еквівалентність TOPS/NESD/SNAPHU не заявлена.
Результат по burst не можна мовчки називати повним multi-swath AOI продуктом.
`unwrap=True` відхиляє residues; для складних сцен потрібен окремо перевірений
unwrap-компонент або обмеження допустимого workflow.

Працюй послідовно. Виконуй реальні відповідні перевірки на кожному етапі.
Зберігай конкретну причину блокування, стан і всі фактичні результати.

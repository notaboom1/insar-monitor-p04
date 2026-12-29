# SARVEX v3 · Windows · 2026-12-27

## Результати

- Повний pytest на Windows, Python 3.11 та Edge — **2467 пройшли, 27 пропущено, 0 помилок**, 29 підперевірок пройшли.
- Цільові файли без пропусків — test_initial_dem — 12, test_joint_iw — 14, test_multi_iw — 9, test_native_geometry — 25.
- У приватному Python зібраного пакета пройшли **35 тестів**, пропусків 0, помилок 0. Перевірено Multi-IW, спільні PS/SBAS та DEM.
- Windows Desktop Launcher, приватні native S1/PS бібліотеки, тестовий фрагмент Fernandina, HTTP-черга й синтетичний маршрут порівняння пройшли автоматичну перевірку.
- Portable ZIP пройшов CRC. NSIS Setup зібрано без попереджень. Інсталяцію й видалення Setup на чистій машині не перевірено. Підпис видавця відсутній.
- Desktop запущено з окремою папкою _sv3_live_data, щоб зберегти попередні дані.

## Зміни

- Інтеграція SARVEX v3, автоматичний вибір IW і burst, спільна сітка та фазові зв’язки для PS/SBAS, початковий DEM.
- Виправлено читання батьківського каналу Windows worker, довжину імен ZIP-кешу та застарілі шляхи контракту релізу EOx.
- Атомарні журнали мають окремі тимчасові файли, обмежені повтори при Windows sharing violation та підтримку довгих Windows-шляхів.
- Оновлено браузерні регресії та додано офлайн тести EOx і атомарного запису.

## Збірки й докази

Збірка відповідає локальному робочому дереву з базовим HEAD dec26136cfeb97dce8c3872ee9682f3965e2c840. Точні хеші джерел зафіксовано в _s5/source-snapshot.json. Зміни не комітилися й не публікувалися.

- _s5/InSARMonitor-0.3.0-windows-x86_64-portable.zip — SHA-256 77d6743cc916f208ad133e36d8f64164508a80061610dde5e0feb9526f755d88.
- _s5/InSARMonitor-0.3.0-windows-x86_64-Setup.exe — SHA-256 cc552e979abb4675d3e299d54be52c95ae344fd42a295aaba4fc3bbb8a417a43.
- _s5/build-report.json — звіт збірки.
- _sarvex_v3_runtime/full-long-final.xml — SHA-256 2c5edc362125198ec2c5fae93bba2cce2d13226c1368787cf14d1fd2b2c1898c.
- _sv3_test_support/packaged-fixed-tests.xml — SHA-256 e3c51eed4e2111da23781c25b6da05afad2b4547eb58b846c18633f4c3ced131.
- _sv3_desktop_acceptance_fixed/acceptance.json — Windows runtime acceptance.

Науковий статус NOT_VALIDATED. Синтетичні перевірки та регресія Fernandina не встановлюють незалежної точності на місцевості. Реальні великі SLC не завантажувалися.

## Пропуски

27 пропусків охоплюють відсутній CMake, вимкнені live ASF перевірки, необов’язкові pyTMD та зовнішні набори, обмеження Windows щодо symlink і платформні сценарії. Повні причини наведено в _sarvex_v3_runtime/full-long-final.xml.

Свіжа S1 DLL та її джерела описані в _sv3_native_release/build-report.json. У payload manifest зафіксовано SHA-256 DLL.

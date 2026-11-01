# Межі рев’ю Git-копії p04

Цей коміт зберігає поточні зміни коду, тестів, скриптів відтворення діагностик і документації: SAFE validation, multiburst/cache/resume, preprocessing, diagnostics CLI/UI та Windows launcher.

Локальні caltops14/, SAFE_files.txt та isce.log виключені через .gitignore і залишені на диску. SAR-архіви, робочі продукти, середовища та секрети до коміту не додаються.

Важливо: insar-monitor-codex є окремою робочою копією без .git. Цей коміт не є підтвердженням перенесення всіх її пізніших компонентів до p04. Великий локальний аудит ZEGV/CBW1 поза цим репозиторієм також не входить у коміт.

Науковий статус NOT_VALIDATED. Структурна перевірка SAFE, тотожність вибірок та узгодженість процесорів не доводять точність переміщень. Історичні кількості пройдених тестів у документах не слід трактувати як новий запуск.

Для рев’ю перевірити: коректність контрактів і статусів помилок, cache/resume та обмеження завантажень, вибір primary annotation XML, одиниці/знаки/NoData, provenance, відтворюваність скриптів і межі наукових висновків. Почати з README.md, docs/CURRENT_CAPABILITIES_UK.md та docs/P1.2_PREPROCESSING_CONTRACT_UK.md.

## Свіжа перевірка перед комітом — 2026-11-01

Команда: `.venv312/Scripts/python.exe scripts/run_workspace_pytest.py -q`. Результат: 568 passed, 15 failed, 4 skipped (127.25 s). Із 15 падінь 14 спричинені відсутніми `requests` / `asf_search` у вибраному середовищі (tests/test_parent_slc_burst_compare.py). Одне падіння — tests/test_safe_validation_m02.py::test_manifest_repeated_current_directory_prefix_is_normalized: тест очікує SAFE_VALIDATED, валідатор повертає SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED. Це відкрита неузгодженість очікування тесту з контрактом; під час підготовки коміту її не маскували.

`git diff --cached --check` пройдено після прибирання трьох зайвих порожніх рядків у кінці файлів. Перевірка типових шаблонів секретів у підготовлених файлах знайшла лише навмисний негативний тестовий URL user:password. Це обмежена перевірка шаблонів, не гарантія відсутності всіх секретів.

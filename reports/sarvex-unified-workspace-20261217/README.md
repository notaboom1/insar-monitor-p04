# Параметри й обробка SARVEX

## Виконано

Об’єднано навігацію та робочу область налаштувань і запусків. Підтвердження початкових полів відкриває наступний блок налаштувань. Після запуску наявний локальний рушій виконує етапи послідовно. Інтерфейс показує отриманий стан, частку роботи за доступними лічильниками та помилки. Невідома частка лишається невідомою.

На карті прямокутник задається двома клацаннями або перетягуванням. Новий прямокутник замінює попередній. Контрольні точки доступні окремим інструментом.

## Перевірки

- `python -m pytest tests/test_desktop_web_contract.py tests/test_desktop_result_map_metadata.py tests/test_place_labels.py tests/test_desktop_workflow_api.py -q -p no:cacheprovider` — 16 пройдено.
- `python scripts/browser_unified_workbench_smoke.py` — пройдено в Edge. Перевірено прямокутник, фокус вибору методу, послідовне налаштування, відмову попередньої перевірки та стани запуску.
- `python scripts/browser_processing_workbench_smoke.py --output <temporary-directory>` — пройдено в Edge для двох розмірів вікна.
- `python scripts/browser_place_labels_smoke.py` — пройдено в Edge.

Браузерні перевірки використовували тестові стани й тайли. Реальні обчислення SAR і зовнішні завантаження не запускалися.

## Змінені файли

Інтерфейс у `src/insar_monitor/desktop_web/` — `index.html`, `app.js`, `geo-map.js`, `processing-workbench.js`, `project-workflow.js`, `workspace.js`, `workspace.css`. Перевірки — `tests/test_desktop_web_contract.py` і браузерні сценарії `scripts/browser_unified_workbench_smoke.py`, `scripts/browser_processing_workbench_smoke.py`.

## Обмеження та наступний крок

Після старту етапи виконуються автоматично. Окреме ручне призупинення перед кожним обчислювальним етапом не реалізовано. Для перевірки на реальних даних потрібен окремий запуск із відповідними вхідними файлами.

InSAR Monitor Native Desktop для Windows x86-64

СТАТУС RELEASE AUDIT 2026-12-05
Поточні зміни source-кандидата ще не включені в portable ZIP або Setup.exe та не
пройшли exact-artifact acceptance. Попередній пакет 0.3.0 приймався окремо за
ранішим SHA; він не містить нових фінальних SAFE/scene comparison маршрутів і
validation protocol /2. Див. docs/SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md.

Після приймання нового пакета:

Portable:
1. Розпакуйте весь ZIP в окрему постійну теку.
2. Запустіть InSARMonitor.exe. Інтерфейс відкриється у стандартному браузері.
3. Worker і Python runtime постачаються в комплекті. Сервер слухає тільки
   127.0.0.1; не переміщуйте окремі файли всередині каталогу bundle.

Встановлення:
Запустіть InSARMonitor-<version>-windows-x86_64-Setup.exe для поточного
користувача. Python, пакети, числові модулі та runtime входять до комплекту;
окремі Python, WSL, conda, MATLAB і Docker для bundled desktop не потрібні.

Дані користувача:
%LOCALAPPDATA%\InSARMonitorDesktop
Задачі та журнали — jobs; comparison reports — comparison-reports.
Видалення програми зберігає ці дані.

Підтримувані native jobs: prepared PS/SBAS, SAFE PS/SBAS та scene PS/SBAS.
Файли SAFE, orbit, DEM, scene manifests, corrections та зовнішні reference
подаються користувачем локально. Preflight показує вхідний інвентар до submit.
Confirmatory comparison вимагає candidate з validation protocol /2,
прив'язаним до запуску; PS reference має бути незалежним hash-bound descriptor,
а SBAS reference може бути native product або MintPy export adapter.

Точні джерело, версії, SHA-256, payload manifest і acceptance докази мають
зберігатися біля кожного зібраного пакета. Не називайте source tests або CI на
host Python перевіркою встановленого runtime. PASS numerical comparison,
успішна інсталяція та завершений worker не дорівнюють науковій валідності:
scientific_readiness залишається NOT_VALIDATED до незалежної кампанії.

Публікацію release виконуйте лише після окремого рішення власника проєкту.

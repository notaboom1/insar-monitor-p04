InSAR Monitor Native Desktop для Windows x86-64

СТАТУС RELEASE AUDIT 2026-12-05
Portable ZIP і Setup 0.3.0 збираються з pinned CI toolchain. Перевіряйте точний
source revision і Windows acceptance у GitHub Actions перед використанням або
передачею пакета. Докази R7 і межі package acceptance: docs/SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md.
Package acceptance не означає наукову валідність. Перший numerical pilot має
статус BLOCKED_INPUTS_NOT_SUPPLIED; потрібні campaign input, повний незалежний
MintPy export і зафіксовані policy/support:
docs/FIRST_NUMERICAL_PILOT_MANIFEST_2026-12-05_UK.json.

Portable:
1. Розпакуйте весь ZIP в окрему постійну теку.
2. Запустіть InSARMonitor.exe. Інтерфейс відкриється у стандартному браузері.
3. Worker і Python runtime постачаються в комплекті. Сервер слухає тільки
   127.0.0.1; не переміщуйте окремі файли всередині каталогу bundle.

ASF multi-date SAFE assembly є окремою можливістю. Вона доступна лише коли
payload-manifest.json має asf_stack_runtime_included=true і комплект містить
asf_runtime з окремим Python, pinned burst2safe 2.0.3 та GDAL/PROJ DLL/data.
Builder вимагає заздалегідь підготовлений локальний
asf-runtime-windows-x86_64.zip; він не завантажує runtime сам і завершується
помилкою без цього input, щоб не видати неповний portable/Setup пакет.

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

За замовчуванням preregistration checkbox вимкнений і новий candidate є
exploratory. Для confirmatory запуску відкрийте preregistration, заповніть
Protocol ID, policy та observation plan, а checkbox увімкніть до submit. Якщо
будь-яке поле порожнє, UI блокує bind і постановку в queue. Після успішної
прив'язки exact protocol `/2` записується у JSON форми, checkbox вимикається;
повторне подання того самого bound JSON зберігає його SHA й не виконує новий
bind. «Скинути форму» повертає чернетки до початкового стану; «Відкрити приклад
Fernandina» перемикає в exploratory режим і прибирає bound JSON та Protocol ID.

Точні джерело, версії, SHA-256, payload manifest і acceptance докази мають
зберігатися біля кожного зібраного пакета. Не називайте source tests або CI на
host Python перевіркою встановленого runtime. PASS numerical comparison,
успішна інсталяція та завершений worker не дорівнюють науковій валідності:
scientific_readiness залишається NOT_VALIDATED до незалежної кампанії.

Публікацію release виконуйте лише після окремого рішення власника проєкту.

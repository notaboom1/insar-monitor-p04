SARVEX InSAR Desktop для Windows x86-64

СТАТУС RELEASE AUDIT 2026-12-13
Portable ZIP і Setup 0.3.0 зібрані з pinned Windows toolchain та перевіреного
private ASF runtime. Точну source revision і SHA-256 артефактів наведено у
build-report.json. Windows bundle runtime acceptance пройшов; повний JSON-звіт
і дочірні журнали зберігаються у
windows-acceptance/acceptance.json поруч із файлами цього release.

Цей acceptance запускав private Python, offline synthetic two-epoch
burst2safe assembly, bundle native worker, loopback Desktop, pinned Fernandina
regression і експорти. Live Earthdata download не виконувався. Він не
перевіряв інсталяцію/видалення Setup, clean-machine image чи ручний запуск GUI
у браузері. Наукова готовність залишається NOT_VALIDATED; потрібні campaign
input, незалежний MintPy export, зафіксована policy/support і фізична перевірка.

Portable:
1. Розпакуйте весь ZIP в окрему постійну теку.
2. Запустіть InSARMonitor.exe. Інтерфейс відкриється у стандартному браузері.
3. Worker і Python runtime постачаються в комплекті. Сервер слухає тільки
   127.0.0.1; не переміщуйте окремі файли всередині каталогу bundle.

ASF burst download:
У проєкті можна вибрати завершену епоху та один burst, пройти offline preflight
і окремо підтвердити завантаження його SAFE з ASF. Для live download потрібні
дійсні ASF/Earthdata credentials, налаштовані через захищене сховище Windows;
не додавайте токени до project files. Ця дія завантажує один burst і не є
повною епохою, стеком, автоматичним PS/SBAS handoff або науковим прийманням.
Кожен запуск зберігає локальний request, preflight та report.

ASF multi-date SAFE assembly є окремою можливістю. Вона доступна лише коли
payload-manifest.json має asf_stack_runtime_included=true і комплект містить
asf_runtime з окремим Python, pinned burst2safe 2.0.3 та GDAL/PROJ DLL/data.
Assembly приймає сплановані локальні burst assets; вона не завантажує ASF
runtime сама. Builder вимагає заздалегідь підготовлений hash-pinned
asf-runtime-windows-x86_64.zip і завершується помилкою без нього, щоб не видати
неповний portable/Setup пакет.

Встановлення:
Запустіть InSARMonitor-<version>-windows-x86_64-Setup.exe для поточного
користувача. Python, пакети, числові модулі та runtime входять до комплекту;
окремі Python, WSL, conda, MATLAB і Docker для bundled desktop не потрібні.

Дані користувача:
%LOCALAPPDATA%\InSARMonitorDesktop
Задачі та журнали — jobs; comparison reports — comparison-reports.
Видалення програми зберігає ці дані.

Підтримувані jobs: confirmed single-burst ASF download, prepared PS/SBAS,
SAFE PS/SBAS, scene PS/SBAS і спланована ASF multi-date assembly. Для PS/SBAS
файли SAFE, orbit, DEM, scene manifests, corrections та зовнішні references
подаються локально. Preflight показує вхідний інвентар перед submit.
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

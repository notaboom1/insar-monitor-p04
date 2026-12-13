# SARVEX: реалізація desktop UI та межі приймання

Дата фіксації стану: 13 грудня 2026 року. Документ описує код робочої гілки `codex/fix-asf-extraction-path-errors`, її локальний desktop workflow, перевірки та обмеження. SARVEX у цій гілці — локальна однокористувацька програма; це не production web service.

## 1. Межі продукту

Цей інкремент об’єднує проєктний інтерфейс, пошук Sentinel-1 burst metadata в ASF, контрольовану чергу локальних робіт та наявні локальні InSAR інструменти. Сам факт, що інтерфейс показує ASC/DESC дані чи має режими PS/SBAS, не означає повністю автоматизований і науково прийнятий ланцюг від AOI до осідання.

У маніфесті проєкту зафіксовано `scientific_readiness: NOT_VALIDATED` і `scientific_acceptance: false`. Код відхиляє спробу змінити ці поля на прийнятий науковий статус. Поточні перевірки підтверджують програмні контракти, обмежений Windows runtime і окремі числові регресії; вони не є незалежною геодезичною валідацією.

## 2. Екрани та робочий потік

Головний екран показує недавні локальні проєкти та дає змогу створити проєкт у вибраній користувачем папці або відкрити наявний. Після відкриття навігація проєкту має чотири етапи:

1. **Дані** — область інтересу на карті або GeoJSON, точки, часовий діапазон, напрямок, поляризація, relative orbit та ліміт результатів. Пошук у ASF повертає metadata й окремі допустимі стеки; сам по собі він не завантажує радарні файли.
2. **Метод** — вибір доступного способу обробки та його параметрів. Після складання багатодатного ASF стека окрема дія передає локальні SAFE шляхи у форму SAFE → PS/SBAS без копіювання файлів. Користувач має перевірити orbit, DEM, reference/master, burst support та ESD prior, пройти preflight і окремо додати обробку до черги; автоматизований end-to-end сценарій тут не заявлено. Інші локальні рушії приймають підготовлені HDF5/NPZ/GeoTIFF входи.
3. **Обробка** — фактичні локальні записи черги з можливістю переглянути стан і керувати запуском.
4. **Результати** — доступні результати запуску, карта/піксельний перегляд і дані експорту, якщо конкретна задача їх створила.

Окремі екрани показують локальні артефакти, звіти й експорт, доступність компонентів та сторінку про SARVEX. Розділ злиття геометрій LOS → E/U у цій збірці доступний для перегляду, але обчислення заблоковане.

Пошук ASF допускає вибір ASCENDING, DESCENDING або обох напрямків, причому обидва формуються окремими стеками. Попередня перевірка показує план, ліміти та доступність runtime. Завантаження починається лише після окремого підтвердження користувача. Завантаження одного burst — окрема операція: результат структурно перевіряється як один burst SAFE і не прирівнюється до повної епохи, стека чи готового входу PS/SBAS. Складання повного burst-стека має окрему чергу й pinned `burst2safe` runtime. Відкриття проєкту не повторює пошук, завантаження чи обчислення; незавершені після перезапуску застосунку worker jobs відновлюються як перервані й можуть бути продовжені окремою дією. Це також не є науковим прийманням.

## 3. Архітектура реалізації

```mermaid
flowchart LR
  UI[Локальний HTML/CSS/JavaScript UI] <-->|loopback HTTP та bootstrap token| API[Python desktop server]
  API --> Projects[Файли проєктів та індекс recent projects]
  API --> Queue[Локальна черга робіт та артефактів]
  Queue --> Worker[Ізольовані локальні workers]
  UI -->|лише після дії користувача| ASF[ASF metadata / вибрані burst assets]
  Worker --> Cache[Обмежений локальний cache та SAFE output]
```

Desktop server запускається через `python -m insar_monitor.desktop` або штатний launcher. Він відкриває loopback endpoint і видає приватний bootstrap URL через локальний connection file; браузер завантажує статичні ресурси з `src/insar_monitor/desktop_web/`. Цей профіль не вимагає React/Next.js frontend bundle, PostgreSQL чи Celery.

`LocalProjectStore` зберігає `sarvex-project.json` у папці кожного проєкту, обраній користувачем; індекс нещодавніх шляхів зберігається в каталозі даних desktop-застосунку. Маніфест має версіоновану схему, ревізію, AOI, пошукові налаштування, обраний метод, етап і пов’язані запуски. Зміни перевіряють ревізію, аби не перезаписати іншу версію проєкту. Поля токенів, паролів та інші секрети заборонені в маніфесті.

Earthdata та basemap credentials налаштовуються окремо в локальному застосунку. Перевірка Earthdata використовує Bearer токен для обмеженого ASF cookie bootstrap, потрібного downloader-у, але не читає продуктовий asset. Вона розрізняє відмову авторизації та мережеву помилку; успішний bootstrap не підтверджує доступ до вибраного продукту чи повне SLC-завантаження. Токен не зберігається у проєкті/job JSON та передається worker-процесу лише для ASF завантаження; короткий auth check виконує локальний backend. Browser OAuth не реалізований: для нього потрібні зареєстрований Earthdata client і узгоджений redirect URI. NASA документує керування user-токенами через окремі API, які для списку токенів вимагають Basic credentials; SARVEX не просить пароль NASA і не покладається на undocumented token-introspection endpoint.

Картографічний ключ ArcGIS — окрема від Earthdata настройка, зберігається локально у Windows Credential Manager або лише в сеансі та передається сервісу через Authorization header. Підкладки мають офіційні ArcGIS attribution. Без ключа явно показується схематична OpenStreetMap карта. Результат накладається на базову карту тільки за наявності перевіреної географічної affine трансформації EPSG:4326; локальні ENU PS точки не видаються за географічний шар.

USER режим наразі надає обмежені SBAS рекомендації за перевіреними заголовками: першу епоху, наявність uncertainty product і component labels. Він навмисно не обирає стабільну reference точку чи coherence threshold, а також не формує data-specific рекомендації для SAFE/PS pipeline. ADVANCED режим відкриває підтримувані backend поля та JSON, а обидва режими проходять той самий preflight. Це часткова реалізація повної вимоги до рекомендацій USER режиму.

## 4. Відповідність дизайн-набору

Набір `SARVEX-FINAL-design-kit.zip` зіставлено з ресурсами desktop UI за SHA-256. Збіглися сім релевантних ресурсів: 32 px іконка, `.ico`, installer header і welcome BMP, CSS design tokens, темний і світлий SVG wordmark. UI бере кольори з `design-tokens.css`, підтримує світлу/темну тему та перемикач української/англійської мови.

Для англійської локалізації доповнено placeholders форм створення проєкту, пошуку та параметрів; контрактний тест перевіряє їхні українські й англійські значення. Важливо: цей тест підтверджує текстові контракти, а не повну UX/accessibility сертифікацію.

## 5. Перевірки коду та CI

Початковий push 19 комітів запустив CI, але він зупинився на зборі тестів: три регресійні тести посилалися на відсутні шляхи `tests/patched/...` і `replay/...`, хоча скрипти були у `validation/p0820_aug2024_esd_replay/`. Коміт `10537fb` виправив шляхи на tracked scripts і зробив перевірку необов’язкового зовнішнього SNAP `.dim` bundle умовною. Локальна цільова перевірка дала 22 passed, 1 skipped.

Наступний CI-прохід виявив старий browser smoke для metadata API UI. Після переходу на project-first UI smoke ще стартував неправильний ASGI застосунок. Коміт `9073717` переключив smoke на `insar_monitor.desktop`, приватний bootstrap URL і реальний project-home. Поточний smoke створює проєкт у тимчасовій теці, зберігає дати, повертається до home, відкриває проєкт повторно та перевіряє, що повторне відкриття не подає запит пошуку, завантаження чи обчислення. Він не вводить облікові дані й не звертається до ASF.

У GitHub Actions run **49138007170 (№ 101)** повний test suite і browser smoke пройшли на Ubuntu та macOS. Windows test suite теж пройшов, але browser smoke завершився `WinError 32`: `TemporaryDirectory` намагався видалити `queue.lock`, поки desktop server ще працював. Виправлення переносить зупинку server process перед очищенням тимчасового каталогу. `py_compile` пройшов локально; локальний браузерний запуск недоступний, бо системний Python не має Playwright. GitHub Actions run **49139124344 (№ 102)** після виправлення завершився успішно на Windows, Ubuntu та macOS, включно з browser smoke і Docker metadata API job.

## 6. Windows package evidence

Наявний кандидат `SARVEX-Windows-Release-20261213-final3` містить Portable ZIP і Setup, побудовані з source revision `34f4595fdd5b25496f364ff2a7a19b9c8336c213`. Його `windows-acceptance/acceptance.json` має статус `WINDOWS_BUNDLE_RUNTIME_ACCEPTANCE_PASSED`; перевірено приватний Python runtime, Windows launcher, pinned ASF assembly offline integration і числову регресію з максимальною абсолютною різницею `4.3788e-10 m` за допуску `1e-7 m`.

Цей evidence **не належить поточному HEAD**: source manifest `final3` не збігається з робочим деревом для `desktop.py` та `desktop_web/index.html` (а також smoke/test файлів). Тому цей кандидат не є збіркою commit `9073717` і його acceptance не підтверджує поточний проектний UI. Перед публікацією current-head Windows артефакт потрібно зібрати заново й прийняти окремо.

Хеші збереженого кандидата:

| Файл | SHA-256 |
|---|---|
| `build-report.json` | `9f4ef106bae8909a0dc577bf8b3be538a85c2bad1617baf779dbb7e99fda6c26` |
| `InSARMonitor-0.3.0-windows-x86_64-portable.zip` | `0cc635ef2c7303e7728ea4446642b9b32caa5927d81885a4d7d8c3cb29851a44` |
| `InSARMonitor-0.3.0-windows-x86_64-Setup.exe` | `7d9a9f17c0ec051b1b1b54ccecf92d2b8ca5c924e706ad0640ec5591079dbe26` |

Кандидат не має publisher signature. Install/uninstall acceptance, ручний запуск у браузері за замовчуванням і чиста Windows image acceptance не виконувалися. Runtime integration була офлайн (`network_started=false`); живе завантаження ASF та повна обробка не перевірялися. У звіті явно лишаються `scientific_acceptance=false` та `scientific_readiness=NOT_VALIDATED`.

## 7. Основні файли реалізації

- `src/insar_monitor/desktop.py` — loopback desktop server та локальні API.
- `src/insar_monitor/local_projects.py` — versioned project manifest, індекс і перевірки безпеки файлів.
- `src/insar_monitor/desktop_jobs.py`, `desktop_worker.py`, `asf_local_worker.py` — черга, виконання й ASF stack worker.
- `src/insar_monitor/desktop_web/index.html`, `app.js`, `project-workflow.js`, `geo-map.js`, `style.css`, `workflow.css`, `design-tokens.css` — UI.
- `tests/test_desktop_web_contract.py`, `tests/test_native_desktop.py` та інші `tests/test_*desktop*` — UI, проєкти, queue та launcher contracts.
- `scripts/browser_smoke.py` — локальна браузерна перевірка проектного home без мережі ASF.

Для запуску й налаштування див. `docs/QUICKSTART_UK.md` та `docs/NATIVE_DESKTOP_WINDOWS_BUILD_UK.md`.

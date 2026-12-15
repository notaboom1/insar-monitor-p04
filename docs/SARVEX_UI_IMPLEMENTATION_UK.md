# SARVEX: реалізація desktop UI та режим альфа-тестування

Дата фіксації стану: 15 грудня 2026 року. Документ описує код робочої гілки `codex/fix-asf-extraction-path-errors`, її локальний desktop workflow, перевірки та обмеження. SARVEX у цій гілці — локальна однокористувацька програма; це не production web service.

## 1. Межі продукту

Режим роботи: альфа-тестування.

Поточні перевірки підтверджують окремі програмні контракти, обмежений Windows runtime і числові регресії. Їхній обсяг не закриває всіх інтеграційних та випускних сценаріїв.

## 2. Екрани та робочий потік

Головний екран показує недавні локальні проекти та дає змогу створити проект у вибраній користувачем папці або відкрити наявний. Після відкриття навігація проекту має чотири етапи:

1. **Дані** — область інтересу на карті або GeoJSON, точки, часовий діапазон, напрямок, поляризація, relative orbit та ліміт результатів. Пошук у ASF повертає metadata й окремі допустимі стеки; сам по собі він не завантажує радарні файли.
2. **Метод** — вибір доступного способу обробки та його параметрів. Після складання багатодатного ASF стека окрема дія передає локальні SAFE шляхи у форму SAFE → PS/SBAS без копіювання файлів. Користувач має перевірити orbit, DEM, reference/master, burst support та ESD prior, пройти preflight і окремо додати обробку до черги; автоматизований end-to-end сценарій тут не заявлено. Інші локальні рушії приймають підготовлені HDF5/NPZ/GeoTIFF входи.
3. **Обробка** — фактичні локальні записи черги з можливістю переглянути стан і керувати запуском.
4. **Результати** — доступні результати запуску, карта/піксельний перегляд і дані експорту, якщо конкретна задача їх створила.

Окремі екрани показують локальні артефакти, звіти й експорт, доступність компонентів та сторінку про SARVEX. Розділ злиття геометрій LOS → E/U у цій збірці доступний для перегляду, але обчислення заблоковане.

Пошук ASF допускає вибір ASCENDING, DESCENDING або обох напрямків, причому обидва формуються окремими стеками. Попередня перевірка показує план, ліміти та доступність runtime. Завантаження починається лише після окремого підтвердження користувача. Завантаження одного burst — окрема операція: результат структурно перевіряється як один burst SAFE і не прирівнюється до повної епохи, стека чи готового входу PS/SBAS. Складання повного burst-стека має окрему чергу й pinned `burst2safe` runtime. Відкриття проекту не повторює пошук, завантаження чи обчислення; незавершені після перезапуску застосунку worker jobs відновлюються як перервані й можуть бути продовжені окремою дією.


## 3. Архітектура реалізації

```mermaid
flowchart LR
  UI[Локальний HTML/CSS/JavaScript UI] <-->|loopback HTTP та bootstrap token| API[Python desktop server]
  API --> Projects[Файли проектів та індекс recent projects]
  API --> Queue[Локальна черга робіт та артефактів]
  Queue --> Worker[Ізольовані локальні workers]
  UI -->|лише після дії користувача| ASF[ASF metadata / вибрані burst assets]
  Worker --> Cache[Обмежений локальний cache та SAFE output]
```

Desktop server запускається через `python -m insar_monitor.desktop` або штатний launcher. Він відкриває loopback endpoint і видає приватний bootstrap URL через локальний connection file; браузер завантажує статичні ресурси з `src/insar_monitor/desktop_web/`. Цей профіль не вимагає React/Next.js frontend bundle, PostgreSQL чи Celery.

`LocalProjectStore` зберігає `sarvex-project.json` у папці кожного проекту, обраній користувачем; індекс нещодавніх шляхів зберігається в каталозі даних desktop-застосунку. Маніфест має версійовану схему, ревізію, AOI, пошукові налаштування, обраний метод, етап і пов’язані запуски. Зміни перевіряють ревізію, аби не перезаписати іншу версію проекту. Поля токенів, паролів та інші секрети заборонені в маніфесті. Індекс також зберігає малий, перевірений список останніх відомих полів картки: назву, територію, період, метод, етап, час зміни та наявність результатів. Якщо тека недоступна, картка показує ці поля як останні відомі, ставить стан обробки `UNKNOWN` і пропонує знайти теку. Старий індекс без цього snapshot лишається читабельним; якщо manifest і тека вже недоступні, програма не вигадує відсутні метадані.

Earthdata та basemap credentials налаштовуються окремо в локальному застосунку. Перевірка Earthdata використовує Bearer токен для обмеженого ASF cookie bootstrap, потрібного downloader-у, але не читає продуктовий asset. Вона розрізняє відмову авторизації та мережеву помилку; успішний bootstrap не підтверджує доступ до вибраного продукту чи повне SLC-завантаження. Токен не зберігається у проекті/job JSON та передається worker-процесу лише для ASF завантаження; короткий auth check виконує локальний backend. Browser OAuth не реалізований: для нього потрібні зареєстрований Earthdata client і узгоджений redirect URI. NASA документує керування user-токенами через окремі API, які для списку токенів вимагають Basic credentials; SARVEX не просить пароль NASA і не покладається на undocumented token-introspection endpoint.

Картографічний ключ ArcGIS — окрема від Earthdata настройка, зберігається локально у Windows Credential Manager або лише в сеансі та передається сервісу через Authorization header. Підкладки мають офіційні ArcGIS attribution. Без ключа явно показується схематична OpenStreetMap карта. Результат накладається на базову карту тільки за наявності перевіреної географічної affine трансформації EPSG:4326; локальні ENU PS точки не видаються за географічний шар.

USER режим надає версійовані рекомендації `sarvex-user-guidance/1.0.0`. Для підготовленого SBAS стека читаються лише заголовки й оголошені шари; програма не обирає стабільну reference точку, coherence threshold чи uncertainty модель без прямої підстави. Для підготовленого PS стека обмежено читаються форми/типи масивів і вісь дат, далі розраховується робочий бюджет за оцінкою backend; рекомендація може перемикнути standard/tiled режим, але не призначає reference ID і не сканує фазові значення. Для SAFE після перевірки SHA-256 звіту ASF автоматично підставляються точні swath/polarization зі стека, а перша дата, geometry coregistration і SBAS connections показані окремими прийнятними рекомендаціями. DEM, точні орбіти, burst support, просторові reference-точки та ESD prior залишаються явними ручними рішеннями; недостатня кількість епох блокується до preflight.

Прийняті рекомендації та ручні зміни зберігаються у project snapshot і в `job.json` як `sarvex-parameter-decisions/2` з `policy_version`; читання попередніх provenance `/1` лишається сумісним. Snapshot відновлює рекомендації лише за тієї самої сигнатури входу у формі. ADVANCED режим відкриває підтримувані backend поля та JSON, а обидва режими проходять той самий preflight.

## 4. Відповідність дизайн-набору

UI бере кольори з design-tokens.css, запускається у темній темі за замовчуванням і підтримує вибір між темною та світлою темами, а також українську й англійську мови.

Для англійської локалізації доповнено placeholders форм створення проекту, пошуку та параметрів; контрактний тест перевіряє їхні українські й англійські значення. Важливо: цей тест підтверджує текстові контракти, а не повну UX/accessibility сертифікацію.

## 5. Перевірки коду та CI

Початковий push 19 комітів запустив CI, але він зупинився на зборі тестів: три регресійні тести посилалися на відсутні шляхи `tests/patched/...` і `replay/...`, хоча скрипти були у `validation/p0820_aug2024_esd_replay/`. Коміт `10537fb` виправив шляхи на tracked scripts і зробив перевірку необов’язкового зовнішнього SNAP `.dim` bundle умовною. Локальна цільова перевірка дала 22 passed, 1 skipped.

Наступний CI-прохід виявив старий browser smoke для metadata API UI. Після переходу на project-first UI smoke ще стартував неправильний ASGI застосунок. Коміт `9073717` переключив smoke на `insar_monitor.desktop`, приватний bootstrap URL і реальний project-home. Поточний smoke створює проект у тимчасовій теці, зберігає дати, повертається до home, відкриває проект повторно та перевіряє, що повторне відкриття не подає запит пошуку, завантаження чи обчислення. Він не вводить облікові дані й не звертається до ASF.

У GitHub Actions run **49138007170 (№ 101)** повний test suite і browser smoke пройшли на Ubuntu та macOS. Windows test suite теж пройшов, але browser smoke завершився `WinError 32`: `TemporaryDirectory` намагався видалити `queue.lock`, поки desktop server ще працював. Виправлення переносить зупинку server process перед очищенням тимчасового каталогу. `py_compile` пройшов локально; локальний браузерний запуск недоступний, бо системний Python не має Playwright. GitHub Actions run **49139124344 (№ 102)** після виправлення завершився успішно на Windows, Ubuntu та macOS, включно з browser smoke і Docker metadata API job.

## 6. Windows package evidence

Наявний кандидат `SARVEX-Windows-Release-20261213-final3` містить Portable ZIP і Setup, побудовані з source revision `34f4595fdd5b25496f364ff2a7a19b9c8336c213`. Його `windows-acceptance/acceptance.json` має статус `WINDOWS_BUNDLE_RUNTIME_ACCEPTANCE_PASSED`; перевірено приватний Python runtime, Windows launcher, pinned ASF assembly offline integration і числову регресію з максимальною абсолютною різницею `4.3788e-10 m` за допуску `1e-7 m`.

Цей evidence **не підтверджує поточний checkout**: source manifest `final3` не збігається з робочим деревом для `desktop.py` та `desktop_web/index.html` (а також smoke/test файлів). Пакет зібрано з revision `34f4595`; поточний `HEAD` — `ca3f0c9`, і в дереві є незакомічені зміни. Тому acceptance старого кандидата не підтверджує поточний проектний UI. Для цього checkout потрібні нова збірка Portable/Setup і окреме приймання.

Хеші збереженого кандидата:

| Файл | SHA-256 |
|---|---|
| `build-report.json` | `9f4ef106bae8909a0dc577bf8b3be538a85c2bad1617baf779dbb7e99fda6c26` |
| `InSARMonitor-0.3.0-windows-x86_64-portable.zip` | `0cc635ef2c7303e7728ea4446642b9b32caa5927d81885a4d7d8c3cb29851a44` |
| `InSARMonitor-0.3.0-windows-x86_64-Setup.exe` | `7d9a9f17c0ec051b1b1b54ccecf92d2b8ca5c924e706ad0640ec5591079dbe26` |

Кандидат не має publisher signature. Install/uninstall acceptance, ручний запуск у браузері за замовчуванням і чиста Windows image acceptance не виконувалися. Runtime integration була офлайн (network_started=false); живе завантаження ASF та повна обробка не перевірялися.

## 7. Основні файли реалізації

- `src/insar_monitor/desktop.py` — loopback desktop server та локальні API.
- `src/insar_monitor/local_projects.py` — versioned project manifest, індекс і перевірки безпеки файлів.
- `src/insar_monitor/desktop_jobs.py`, `desktop_worker.py`, `asf_local_worker.py` — черга, виконання й ASF stack worker.
- `src/insar_monitor/desktop_web/index.html`, `app.js`, `project-workflow.js`, `geo-map.js`, `style.css`, `workflow.css`, `design-tokens.css` — UI.
- `tests/test_desktop_web_contract.py`, `tests/test_native_desktop.py` та інші `tests/test_*desktop*` — UI, проекти, queue та launcher contracts.
- `scripts/browser_smoke.py` — локальна браузерна перевірка проектного home без мережі ASF.

Для запуску проектного Desktop checkout див. [SARVEX_DESKTOP_QUICKSTART_UK.md](SARVEX_DESKTOP_QUICKSTART_UK.md); історичні CLI-кроки M0.2 — у [QUICKSTART_UK.md](QUICKSTART_UK.md). Відтворення Portable/Setup описано в `docs/NATIVE_DESKTOP_WINDOWS_BUILD_UK.md`.

## 8. Перевірка продовження 2026-12-15

Поточний Windows браузерний прогін через `.venv` Playwright зупинився до запуску Chromium: середовище заборонило створити процесний pipe (`WinError 5`). Це не позначено як успішний автоматизований browser smoke. Натомість вручну перевірено саме desktop UI у локальному браузері без облікових даних і без зовнішніх пошуків: створення проекту з домашнього екрана, збереження AOI та діапазону дат, вибір PS, перехід між етапами, повторне відкриття, закриття й перезапуск desktop server, а також відновлення тих самих параметрів і методу без нового пошуку чи запуску.

Окремо переміщено створений для перевірки проект: картка показала його старі відомі назву, AOI, період, метод і етап, водночас показала `UNKNOWN` для поточного стану обробки. Після повторної прив’язки через «Знайти теку» відкрився той самий manifest зі збереженим PS та AOI. ArcGIS key і Earthdata token не були налаштовані, тому перевірка не підтверджує супутникові тайли, Earthdata авторизацію чи ASF завантаження; підкладкою була чесно позначена схема OpenStreetMap.

Після додавання last-known картки та регресії збереження результатів пройшли 29 цільових тестів: `test_local_projects.py`, `test_desktop_credentials.py`, `test_desktop_workflow_api.py`, `test_desktop_guidance.py`, `test_desktop_web_contract.py`, `test_desktop_result_map_metadata.py` і три вибрані desktop worker/UI round-trip тести (`29 passed`, одне попередження Starlette про deprecation). `py_compile`, Node syntax checks для desktop UI та `git diff --check` також пройшли.

Повний локальний suite у наявному `.venv` не приймається як успішний: collection `test_wheel_policy.py` не проходить через `setuptools 65.5.0` без `setuptools.command.bdist_wheel`, хоча `requirements-dev.txt` задає тестові залежності. Suite без цього модуля на довгому `work/...` temp path дав 2054 passed і 58 failures; їхній розбір виявив `MAX_PATH`/`FileNotFoundError` для тимчасових файлів і відсутні `requests`/`asf-search`. Повтор десяти проблемних модулів із коротким temp path пройшов 309 тестів; 14 тестів comparator модуля зупинилися на відсутніх імпортах `requests`/`asf_search`. Цільовий SARVEX suite окремо пройшов 29/29. GitHub Actions run 49143497599 для батьківського HEAD `ca3f0c9` пройшов повний Linux/macOS/Windows suite і browser smoke, але не містить локального коміту `1a25e5f`.

Поточний checkout ще не має приватного ASF stack-assembly runtime: інтерфейс це показав незалежно від статусу credentials. Перевірений Portable/Setup кандидат з попередньої ревізії не є збіркою поточного дерева. Builder вимагає Linux host; повторна перевірка WSL завершилася `Wsl/Service/CreateInstance/E_ACCESSDENIED`. Тому Windows Portable/Setup acceptance для цих змін і реальне завантаження стека залишаються відкритими.

## 9. Додаткове виправлення карти й перевірки (2026-12-15)

Звірка з [офіційним переліком стилів ArcGIS Static Basemap Tiles](https://developers.arcgis.com/documentation/mapping-and-location-services/mapping/basemaps/introduction-static-basemap-tiles-service/) виявила хибний ідентифікатор гібридної підкладки. Endpoint `satellite-labels` виправлено з `open/hybrid/detail` на підтримуваний `open/hybrid-detail`; регресійний тест тепер перевіряє саме документований шлях. Цільові локальні перевірки після виправлення: **34 passed**. Лишилися попередження Starlette про deprecated alias і pytest cache `WinError 5`; вони не вплинули на результат тестів.

Додатково оглянуто старий локальний Portable із ревізії `bf838f3a67224e83cbc97a431e7bb0dc65f71316`. Його приватний ASF runtime має ідентичність pinned `burst2safe 2.0.3` (upstream commit `b5436cea79885bf95bc49114060b906392741917`), однак готовий payload не є повним вхідним ZIP для поточного builder: у ньому відсутні чотири `mkl_blacs_*` DLL, які лишилися в його runtime manifest. Усі 16 403 файли, що є в Portable ZIP, збіглися з власними SHA-256 маніфесту; наявні у локальному середовищі копії відсутніх DLL мають інші хеші. Тому старий архів не використано як доказ чи збірковий вхід для поточного checkout.

Актуальні обмеження: ArcGIS key і Earthdata token не налаштовані для живої перевірки; поточний checkout не має потрібного pinned stack-assembly runtime; Windows Portable/Setup для цього HEAD не зібрані та не прийняті.

## 10. Робоча карта й перевірка UI (2026-12-15)

- Основна навігація після перемикання мови тепер лишає етап **Результати / Results**; стара назва «Карта й аналіз» не повертається.
- У карті AOI додані кнопки **Вмістити територію**, **Довідка карти** й динамічна масштабна лінійка. Порожній стан карти не займає постійним банером: короткий статус показується лише для помилки підкладки або конфігураційного fallback, із переходом до налаштувань. Інструментальні інструкції відкриваються з довідки, вибір на вже наявній геометрії не починає нове малювання.
- Тема за замовчуванням — темна; доступні тільки темна й світла. Legacy `system` переноситься у світлу. У системних повідомленнях інтерфейсу використовується режим альфа-тестування; точні поля `scientific_readiness` і `scientific_acceptance` залишаються в технічних даних результату та експорту.
- `test_desktop_web_contract.py`: 5 passed. Разом із `test_native_desktop.py`: 49 passed, 1 failed. Єдиний збій — SBAS worker fixture не створив каталог для `localIncidenceAngle.npy`; worker повернув `FileNotFoundError`. Це не змінювалось у межах UI роботи.
- Повторний `scripts/browser_smoke.py` у Windows не дійшов до Chromium: Playwright не зміг створити процесний pipe (`PermissionError [WinError 5]`). Отже, саме нові кнопки не отримали браузерного візуального підтвердження. Попередня ручна перевірка проектного UI не замінює цю перевірку.
- У перевірених `reports/` і `validation_data/` не виявлено готового числового продукту для реального вибору точки та часового ряду. Реальний результатний сценарій і груповий/відфільтрований/повний експорт залишаються неперевіреними; наявний endpoint експортує одну підтверджену точку або піксель за раз.
- Поточні Windows інсталяторні інструменти (`pyinstaller`, `ISCC`, `signtool`) та `work/native-desktop-inputs` відсутні. Тому Portable/Setup для поточного checkout не зібрані; попередні архіви з інших ревізій не є доказом цього дерева.

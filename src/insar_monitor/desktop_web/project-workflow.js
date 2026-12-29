'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const STATUS = {QUEUED:'У черзі',RUNNING:'Виконується',CANCELLING:'Скасовується',COMPLETED:'Завершено',FAILED:'Помилка',CANCELLED:'Скасовано',INTERRUPTED:'Перервано',NOT_STARTED:'Не запускали'};
  const STAGES = ['data','method','processing','results'];
  const state = {project:null, saving:false, savePromise:null, pending:{}, saveTimer:null, restoring:false, generation:0, screen:'data', language:document.documentElement.lang||'uk'};
  let saveRetryDelay=200;
  window.sarvexActiveProjectId = null;

  async function api(path, body, method) {
    const requestMethod = method || (body === undefined ? 'GET' : 'POST');
    const response = await fetch(path, {method:requestMethod, credentials:'same-origin',
      headers:body === undefined ? {} : {'Content-Type':'application/json','X-Insar-Request':'1'},
      body:body === undefined ? undefined : JSON.stringify(body)});
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail ?? data));
    return data;
  }
  const projectNotice = (text, error=false) => {
    const box = $('project-home-message'); box.textContent = translate(text); box.hidden = !text;
    box.classList.toggle('error', error);
  };
  const appNotice = (text, error=false) => {
    const box = $('message'); if (!box) return;
    box.textContent = translate(text); box.hidden = !text; box.classList.toggle('error', error);
  };
  const dateLabel = value => {
    if (!value) return '—';
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? String(value).slice(0,10) : date.toLocaleDateString(document.documentElement.dataset.language==='en'?'en-US':'uk-UA');
  };
  const copyText = {
    '#ps-dem-open':['Модель висот PS','PS height model'],
    '#ps-dem-title':['Модель висот PS','PS height model'],
    '#ps-dem-close':['Закрити','Close'], '#ps-dem-browse':['Вибрати файл','Choose file'],
    '#ps-dem-submit':['Додати до черги','Add to queue'], '#ps-dem-refresh':['Оновити','Refresh'],
    '#ps-dem-dialog .panel-heading h3':['Запуски DEM','DEM runs'],
    '#ps-dem-dialog > p.hint':['CSV має містити абсолютні висоти у метрах, координати та когерентність. Поправка dem_error_m не є абсолютною висотою.','CSV must contain absolute heights in metres, coordinates and coherence. dem_error_m is a correction.'],
    '#ps-dem-form label:nth-of-type(1)':['CSV з висотами','Height CSV'],
    '#ps-dem-form label:nth-of-type(2)':['Ідентифікатор джерела','Source identifier'],
    '#ps-dem-form label:nth-of-type(3)':['Горизонтальна CRS','Horizontal CRS'],
    '#ps-dem-form label:nth-of-type(4)':['Вертикальна система відліку','Vertical reference'],
    '#ps-dem-form label:nth-of-type(5)':['Вихідна метрична CRS','Output metric CRS'],
    '#ps-dem-form label:nth-of-type(6)':['Режим','Mode'],
    '#ps-dem-form label:nth-of-type(7)':['Походження наземних міток для DTM','Ground label provenance for DTM'],
    '#ps-dem-form label:nth-of-type(8)':['Розмір комірки, м','Cell size, m'],
    '#ps-dem-form label:nth-of-type(9)':['Мінімальна когерентність','Minimum coherence'],
    '#ps-dem-form label:nth-of-type(10)':['Інтерполяція','Interpolation'],
    '#ps-dem-form label:nth-of-type(11)':['Максимальна відстань до опори, м','Maximum support distance, m'],
    '#ps-dem-form label:nth-of-type(12)':['Максимальна довжина ребра, м','Maximum edge length, m'],
    '#viewer-import-title':['Імпорт продуктів','Import products'],
    '#viewer-import-close':['Закрити','Close'], '#viewer-import-browse':['Вибрати файл','Choose file'],
    '#viewer-import-submit':['Імпортувати','Import'], '#viewer-import-link':['Відкрити переглядач','Open viewer'],
    'a[href="/result-viewer/"]':['Переглядач продуктів','Product viewer'],
    '.project-home-brand>span':['ЛОКАЛЬНИЙ INSAR WORKSPACE','LOCAL INSAR WORKSPACE'],
    '#project-home .project-home-hero>div>p:not(.eyebrow)':['Оберіть проект або створіть новий. Дані, налаштування, запуски й результати зберігаються разом.','Choose a project or create one. Data, settings, runs, and results stay together.'],
    '#project-home .recent-projects-panel .step':['RECENT','RECENT'],
    '#create-project-dialog .eyebrow':['НОВИЙ WORKSPACE','NEW WORKSPACE'],
    '#create-project-dialog label:first-of-type':['Назва проекту','Project name'],
    '#create-project-dialog label:nth-of-type(2)':['Зберегти в','Save in'],
    '#create-project-dialog .fine':['SARVEX створить окрему теку проекту й версійований файл стану. Earthdata та картографічні ключі до нього не потраплять.','SARVEX creates a separate project folder and a versioned state file. Earthdata and map keys are never stored in the project.'],
    '#settings-eyebrow':['НАЛАШТУВАННЯ · ДЖЕРЕЛА ДАНИХ','SETTINGS · DATA SOURCES'],
    '#earthdata-explanation':['Токен використовується локально лише для авторизації ASF. Він не зберігається у проекті чи черзі.','The token is used locally to authenticate with ASF. It is not stored in the project or queue.'],
    '#earthdata-token-label':['Токен NASA Earthdata для ASF','NASA Earthdata token for ASF'],
    '#earthdata-session-label':['Лише на поточний сеанс','For this session only'],
    '#earthdata-computer-label':['Зберегти у Windows Credential Manager','Save in Windows Credential Manager'],
    '#earthdata-warning':['Від’єднання видаляє токен із SARVEX, але не відкликає його в NASA. «Перевірити підключення» створює ASF-сесію через Bearer-токен, без доступу до облікових даних NASA і без завантаження burst. Cookie залишається в пам’яті worker; стан завантажувача, перевірки одного SAFE та складання повного стека показано окремо.','Disconnecting removes the token from SARVEX but does not revoke it at NASA. “Test connection” establishes an ASF session with the Bearer token, without NASA account credentials or downloading a burst. The cookie stays in worker memory; downloader, one-SAFE validation, and full-stack assembly status are shown separately.'],
    '#browser-login-explanation':['Повернення через OAuth потребує реєстрації застосунку Earthdata з узгодженим redirect URI. SARVEX не вбудовує client secret; додавання кнопки відкриття сторінки без callback не вважатиметься входом.','OAuth sign-in requires an Earthdata application registered with a matching redirect URI. SARVEX does not embed a client secret; opening a page without handling its callback does not count as sign-in.'],
    '.sidebar>nav[aria-label]':['Основна навігація','Primary navigation'],
    '.project-stepper[aria-label]':['Етапи проекту','Project stages'],
    '#alpha-testing-status':['РЕЖИМ АЛЬФА-ТЕСТУВАННЯ','ALPHA TESTING MODE'],
    '.topbar-title>span:nth-child(2)':['Локальне середовище','Local environment'],
    '#asf-stack-panel .panel-heading .eyebrow':['ПРОСТОРОВИЙ ПОШУК','SPATIAL SEARCH'],
    '.map-tools[aria-label]':['Інструменти карти','Map tools'],
    '.map-basemap-toggle[aria-label]':['Підкладка карти','Map basemap'],
    '.map-crs-note':['Зона інтересу та контрольні точки: WGS84 longitude/latitude · EPSG:4326. Підкладка відображається в Web Mercator · EPSG:3857.','AOI and control points: WGS84 longitude/latitude · EPSG:4326. The basemap uses Web Mercator · EPSG:3857.'],
    '#asf-product-count':['Каталог ще не запитували','Catalogue not queried yet'],
    '#place-search-title>span:first-child':['ПОШУК МІСЦЯ','PLACE SEARCH'],
    '#place-search-title .fine':['Явний запит · Nominatim','Explicit request · Nominatim'],
    '#catalogue-filter-title>span:first-child':['ПАРАМЕТРИ КАТАЛОГУ','CATALOGUE FILTERS'],
    '#asf-file-type-label':['Тип файлу','File type'],'#asf-beam-label':['Режим знімання','Beam mode'],
    '#asf-group-label':['Group ID · необов’язково','Group ID · optional'],
    '#asf-burst-pol-field':['Канал поляризації','Polarization channel'],
    '#asf-frame-label':['Frame ID (ESA) · необов’язково','Frame ID (ESA) · optional'],
    '#asf-slc-pol-field':['Точний набір поляризацій SAFE','Exact SAFE polarization set'],
    '#asf-start-label':['Початок','Start date'],'#asf-end-label':['Кінець · включно','End date · inclusive'],
    '#asf-file-type option[value="BURST"]':['SLC Burst · окремі burst','SLC Burst · individual bursts'],
    '#asf-file-type option[value="SLC"]':['L1 SLC · повний SAFE','L1 SLC · full SAFE'],
    '#asf-slc-polarization option[value="ANY"]':['Будь-який','Any'],
    '#asf-platform-label':['Супутники Sentinel-1','Sentinel-1 satellites'],
    '#asf-subswath-label':['Підсмуги IW для пошуку burst','IW subswaths for burst search'],
    '#asf-subswath-help':['IW1, IW2 та IW3 — підсмуги одного IW SLC. Для повного SAFE використайте окремий пошук нижче.','IW1, IW2 and IW3 are subswaths of one IW SLC. Use the separate search below for full SAFE.'],
    '#asf-full-slc-search':['Шукати повні IW SAFE','Search full IW SAFE'],
    '#asf-full-slc-help':['Повний IW SLC містить доступні підсмуги IW1–IW3 в одному оригінальному SAFE. Пошук повних SAFE використовує всю сцену.','A full IW SLC contains the available IW1–IW3 subswaths in one original SAFE. Full SAFE search uses the entire scene.'],
    '#asf-full-slc-heading':['Повні IW SAFE','Full IW SAFE'],
    '#asf-full-slc-map-reset':['Повернути burst на карту','Return to burst footprints'],
    '#project-home h1':['Проекти','Projects'], '#project-home .project-home-hero .eyebrow':['ПОЧНІТЬ ІЗ ПРОЕКТУ','START WITH A PROJECT'],
    '.screen-panel-heading .eyebrow':['SARVEX · ЛОКАЛЬНИЙ ПРОЕКТ','SARVEX · LOCAL PROJECT'],
    '.result-product-picker':['Запуск / шар','Run / layer'],'#storage-panel span:first-child':['Усі результати й числові продукти зберігаються локально.','All results and numerical products are stored locally.'],
    '#create-project-open':['Створити проект','New project'], '#open-project-browse':['Відкрити проект','Open project'],
    '#settings-open':['Налаштування','Settings'], '#project-home .recent-projects-panel h2':['Нещодавні та доступні','Recent projects'],
    '#project-list-nav':['Проекти','Projects'], '[data-project-stage="data"]':['Територія та SAR','Area and SAR'],
    '[data-project-stage="method"]':['Метод і параметри','Method and settings'],
    '[data-project-stage="processing"]':['Параметри і обробка','Settings and processing'], '[data-project-stage="results"]':['Результати','Results'],
    '#settings-sidebar-open':['Налаштування','Settings'], '#settings-topbar-open':['Налаштування','Settings'],
    '#workspace-export-action':['Експорт CSV','Export CSV'], '#workspace-export-xlsx-action':['Експорт XLSX','Export XLSX'],
    '#workspace-report-action':['Створити звіт','Create report'],
    '#result-status-badge':['Стан запуску','Run state'],
    '#viewer-empty h3':['Карта та часовий ряд','Map and time series'],
    '#viewer-empty p':['Після завершення відкрийте результат у черзі. Натисніть на карті, щоб побачити вимірювання точки.','After a run completes, open its result from the queue. Select a map location to inspect its measurement.'],
    '#results-table-empty':['Виберіть точку результату, щоб переглянути фактичні спостереження.','Select a result point to inspect its observed measurements.'],
    '#results-series-table th:nth-child(1)':['Дата','Date'], '#results-series-table th:nth-child(2)':['Зміщення LOS, мм','LOS displacement, mm'],
    '#results-series-table th:nth-child(3)':['Невизначеність, мм','Uncertainty, mm'],
    '#result-provenance summary':['Деталі обробки та походження','Processing details and provenance'],
    '#point-extra-heading':['Додаткові показники та референс','Additional metrics and reference'],
    '.series-heading h3':['Часовий ряд','Time series'],
    '[data-results-pane="table"]':['Таблиця ряду','Series table'], '[data-results-pane="quality"]':['Перевірки','Quality checks'],
    '[data-results-pane="log"]':['Журнал','Log'], '[data-results-pane="artifacts"]':['Файли','Files'],
    '[data-results-pane="reports"]':['Звіти й експорт','Reports and exports'], '[data-results-pane="fusion"]':['Комбінація','Fusion'],
    '.legend>span:last-child':['мм/рік · LOS до супутника +','mm/year · LOS positive toward satellite'],
    '#shutdown':['Завершити роботу','Exit'], '#home .intro h1':['Огляд територій і обчислень','Area and processing overview'],
    '#home .intro p:not(.eyebrow)':['Знайдіть дані, перевірте план і переглядайте результати локально.','Find data, review the plan, and inspect results locally.'],
    '#inspect-ps':['Перевірити заголовки PS','Inspect PS headers'],
    '#ps-input-summary':['Фаза не сканується; аналізуються лише масиви й вісь дат.','Phase values are not scanned; only array metadata and the date axis are inspected.'],
    '#ps-guidance .side-title strong':['PS: ресурсна рекомендація','PS: resource recommendation'],
    '#safe-guidance .side-title strong':['Підказки за ASF stack report','Guidance from ASF stack report'],
    '#sbas-connections-field':['Кількість хронологічних зв’язків SBAS','Number of chronological SBAS connections'],
    '#asf-stack-panel h2':['Територія та дані Sentinel-1','Area and Sentinel-1 data'],
    '#asf-place-coordinates-heading':['Місце й координати','Place and coordinates'], '#asf-filters-heading':['Параметри каталогу','Catalogue filters'],
    '#map-aoi-label-caption':['Назва території','Area name'],
    '#map-west-caption':['Захід · довгота','West · longitude'], '#map-south-caption':['Південь · широта','South · latitude'],
    '#map-east-caption':['Схід · довгота','East · longitude'], '#map-north-caption':['Північ · широта','North · latitude'],
    '#map-bounds-apply':['Застосувати координати','Apply coordinates'],
    '#map-place-size-caption':['Розмір навколо знайденого місця, км','Size around selected place, km'],
    '#map-place-create':['Створити прямокутник навколо місця','Create rectangle around place'],
    '#map-advanced-heading':['Координати прямокутника','Rectangle coordinates'],
    '#map-marker-options':['Параметри прямокутника','Rectangle settings'],
    '#asf-advanced-heading':['Додаткові фільтри','Additional filters'],
    '#map-geojson-heading':['GeoJSON або BBOX','GeoJSON or BBOX'],
    '#asf-geometry-heading':['Координати прямокутника','Rectangle coordinates'],
    '#asf-results-heading':['Результати пошуку ASF','ASF search results'], '#asf-stack-heading':['Підготувати стек ASF','Prepare ASF stack'],
    '#map-available-key':['Доступні burst-и','Available bursts'], '#map-selected-key':['Вибраний burst','Selected burst'],
    '#asf-pair-label':['Автопідбір найближчої дати','Automatic nearest-date selection'],
    '#asf-overlap-label':['Автопідбір за перетином','Automatic overlap selection'],
    '#asf-pair-help':['За перетином обирається знімок протилежного напрямку з найбільшим спільним покриттям. Обидва перемикачі враховують дату й перетин. Без перетину просторова пара не додається.','Overlap selects the opposite-direction scene with the greatest shared coverage. Both switches balance date and overlap. No spatial pair is added without overlap.'],
    '#asf-filter-all':['Усі','All'],
    '#asf-stack-explanation':['План створюється автоматично після пошуку ASF. Оберіть стек у результатах і перевірте квоти перед завантаженням. Метод PS або SBAS обирається пізніше в обробці.','The plan is generated after the ASF search. Select a stack in the results and check limits before downloading. Choose PS or SBAS later in processing.'],
    '#asf-plan-caption':['Технічний план ASF · JSON','Technical ASF plan · JSON'],
    '#asf-plan-input-caption':['Автоматично створений план пошуку','Automatically generated search plan'],
    '#asf-catalogue-caption':['Деталі каталогу · JSON','Catalogue details · JSON'],
    '#asf-catalogue-hint':['Дані відповіді ASF, кількість результатів, покриття та причини блокування підготовки. Корисно для діагностики пошуку.','ASF response data, result counts, coverage and reasons preparation was blocked. Useful for search diagnostics.'],
    '#asf-plan-hint':['Містить ідентифікатори знімків, епохи та перевірки для підготовки стека. Зазвичай створюється автоматично.','Contains scene IDs, epochs and checks for stack preparation. It is normally generated automatically.'],
    '#asf-return-to-search':['До параметрів пошуку','Go to search settings'],
    '#asf-open-stack':['Підготувати вибраний стек','Prepare selected stack'],
    '#asf-tools-heading':['Діагностика й ручні операції ASF','ASF diagnostics and manual operations'],
    '#asf-tools-hint':['Для звичайного пошуку й обробки ці інструменти не потрібні.','These tools are optional for regular search and processing.'],
    '#method-map-heading':['Вибрана територія','Selected area'],
    '#method-back-to-area':['↩ До території та SAR','↩ To area and SAR'],
    '#parent-directory':['↩ Назад','↩ Back'],
    '#result-run-picker':['Запуск','Run'],
    '.result-product-picker:has(#product-select)':['Шар','Layer'],
    '#asf-stack-panel>.hint':['Оберіть територію на карті або введіть координати. Пошук звертається до ASF лише за метаданими; завантаження починається тільки після окремої попередньої перевірки і підтвердження.','Select an area on the map or enter coordinates. Search requests ASF metadata only; download starts only after a separate preflight and confirmation.'],
    '#asf-single-burst-heading':['Завантажити один burst SAFE','Download one burst SAFE'],
    '#asf-single-burst-panel>p.hint':['Це окрема операція для одного burst SAFE. Вона не створює повну епоху чи стек і не передає результат до PS/SBAS автоматично.','This separate operation downloads one burst SAFE. It does not create a complete epoch or stack, or automatically pass the result to PS/SBAS.'],
    '#asf-single-burst-panel>.check':['Підтверджую завантаження лише вибраного burst після перевірки квот','I confirm downloading only the selected burst after reviewing the limits'],
    '#asf-burst-preflight':['Перевірити один burst і квоти · без мережі','Preflight one burst and limits · offline'],
    '#asf-burst-submit':['Завантажити один burst SAFE','Download one burst SAFE'],
    '#map-tool-pan .map-tool-label':['Переміщення','Pan'], '#map-tool-rectangle .map-tool-label':['Прямокутник','Rectangle'],
    '#map-tool-polygon .map-tool-label':['Полігон','Polygon'], '#map-finish-polygon .map-tool-label':['Завершити малювання','Finish drawing'],
    '#map-tool-points .map-tool-label':['Контрольні точки','Control points'], '#map-clear-area .map-tool-label':['Очистити територію','Clear area'],
    '#map-fit-selection .map-tool-label':['Вмістити територію','Fit selection'], '#map-help-open .map-tool-label':['Довідка карти','Map help'],
    '#map-help-title':['Керування картою','Map controls'], '#map-help-close':['Закрити','Close'],
    '#map-help-pan':['Переміщення: перетягніть карту; колесо миші масштабує під курсором.','Pan: drag the map; the mouse wheel zooms at the cursor.'],
    '#map-help-rectangle':['Прямокутник: виберіть інструмент і клацніть два кути.','Rectangle: choose the tool and click two corners.'],
    '#map-help-polygon':['Полігон: додайте вершини; Enter або перша вершина завершує, Esc скасовує чернетку.','Polygon: add vertices; Enter or the first vertex finishes, Esc cancels the draft.'],
    '#map-help-points':['Точки: двічі клацніть, щоб додати точку; перетягніть маркер, щоб змінити координати.','Points: double-click to add one; drag a marker to edit its coordinates.'],
    '#map-basemap-street':['Вулична карта · OSM','Street map · OSM'], '#map-basemap-satellite':['Sentinel-2 · 2025','Sentinel-2 · 2025'],
    '#result-basemap-street':['Вулична карта · OSM','Street map · OSM'], '#result-basemap-satellite':['Sentinel-2 · 2025','Sentinel-2 · 2025'],
    '#basemap-heading':['Супутникова підкладка','Satellite basemap'],
    '#imagery-license-note':['EOxCloudless Sentinel-2 2025 · CC BY-NC-SA 4.0, лише некомерційне використання. Для карти потрібен інтернет.','EOxCloudless Sentinel-2 2025 · CC BY-NC-SA 4.0, non-commercial use only. Internet access is required.'],
    '#asf-polarization-help':['Для інтерферометричної пари потрібна VV або HH. VH і HV доступні для пошуку каталогу.','Interferometric pairs require VV or HH. VH and HV are available for catalogue searches.'],
    '#result-layer-velocity-label':['Шар LOS','LOS layer'], '#result-opacity-label':['Непрозорість','Opacity'],
    '#display-mode-user':['Користувацький','Guided'], '#display-mode-advanced':['Розширений','Advanced'],
    '[data-workflow-screen="data"]':['Територія та SAR','Area and SAR'],
    '[data-workflow-screen="method"]':['Метод і параметри','Method and settings'],
    '[data-workflow-screen="processing"]':['Обробка й черга','Processing and queue'],
    '[data-workflow-screen="results"]':['Результати','Results'],
    '[data-workflow-screen="comparison"]':['Контроль якості','Quality control'],
    '[data-workflow-screen="artifacts"]':['Артефакти','Artifacts'],
    '[data-workflow-screen="reports"]':['Звіти й експорт','Reports and exports'],
    '[data-workflow-screen="logs"]':['Журнали','Logs'],
    '[data-workflow-screen="fusion"]':['Комбінація геометрій','LOS geometry fusion'],
    '[data-workflow-screen="about"]':['Про програму','About'],
    '#map-place-search':['Знайти','Find'], '#asf-stack-search':['Шукати bursts','Search bursts'],
    '#asf-orbits-discover':['Визначити доступні орбіти','Discover available orbits'],
    '#asf-buffer-help':['Пошук охоплює знімки, що перетинають вибраний прямокутник.','Search includes images intersecting the selected rectangle.'],
    '#compose-panel h2':['Нове обчислення','New processing job'], '#jobs-panel h2':['Обробка й черга','Processing and queue'],
    '#comparison-panel h2':['Порівняти завершені продукти','Compare completed products'],
    '#viewer-panel h2':['Результат','Result'], '#comparison-report-title':['Звіт порівняння','Comparison report'],
    '#back-to-projects':['← Проекти','← Projects'], '#create-project-dialog h2':['Створити проект','Create project'],
    '#create-project-close':['Закрити','Close'], '#choose-project-parent':['Вибрати папку','Choose folder'],
    '#create-project-submit':['Створити й перейти до знімків','Create and continue to SAR data'],
    '#settings-close':['Закрити','Close'], '#appearance-title':['Вигляд','Appearance'],
    '.appearance-settings label[for="theme-select"]':['Тема','Theme'],
    '.appearance-settings label[for="language-select"]':['Мова інтерфейсу','Interface language'],
    '.appearance-settings .fine':['Тема й мова зберігаються лише в локальних налаштуваннях браузера. Паролі й ключі тут не зберігаються.','Theme and language are stored only in local browser preferences. Passwords and keys are not stored here.'],
    '#theme-select option[value="dark"]':['Темна','Dark'],
    '#theme-select option[value="light"]':['Світла','Light'], '#language-select option[value="uk"]':['Українська','Ukrainian'],
    '#language-select option[value="en"]':['English','English'], '#source-settings-dialog h2':['Підключення сервісів','Connect services'],
    '#earthdata-heading':['ASF / NASA Earthdata','ASF / NASA Earthdata'],
    '#earthdata-username-label':['Логін Earthdata','Earthdata username'],
    '#earthdata-password-label':['Пароль Earthdata','Earthdata password'],
    '#earthdata-login':['Увійти через Earthdata','Sign in with Earthdata'],
    '#earthdata-token-help':['Альтернативно можна перевірити Bearer-токен. Для SLC bursts зазвичай потрібен вхід вище.','You can also check a Bearer token. SLC bursts usually require the sign-in above.'],
    '#earthdata-explanation':['Для завантаження SLC bursts увійдіть через Earthdata Login. Bearer-токен сам по собі може не створити потрібну ASF-сесію. Дані входу не зберігаються у проекті чи черзі.','Sign in with Earthdata Login for SLC bursts. A Bearer token alone may not establish the required ASF session. Login details are not stored in projects or the queue.'],
    '#browser-login-heading':['Вхід через браузер','Browser sign-in'],
    '#source-settings-dialog a[href*="/users/new"]':['Створити Earthdata Login','Create Earthdata Login'],
    '#source-settings-dialog a[href*="user_token"]':['Як отримати токен','How to get a token'],
    '#asf-stack-direction option[value="BOTH"]':['Обидва окремими стеками','Both, as separate stacks'],
    '#earthdata-show':['Показати','Show'], '#earthdata-test':['Перевірити підключення','Test connection'],
    '#earthdata-connect':['Підключити','Connect'], '#earthdata-disconnect':['Від’єднати на цьому комп’ютері','Disconnect on this computer'],
  };
  const dynamicText={
    'Завантаження проектів…':'Loading projects…','Проект':'Project','Шлях не зареєстрований':'Path is not registered',
    'Територія':'Area','Територію не вибрано':'No area selected','Період':'Period','Дати не задані':'No dates set',
    'Метадані недоступні':'Metadata unavailable',
    'Метод · етап':'Method · stage','Обробка':'Processing','Стан невідомий':'Unknown status','Чернетка':'Draft',
    'Метод не вибрано':'No method selected','Знімки':'SAR data','Знайти теку':'Locate folder','Відкрити результати':'Open results','Відкрити':'Open',
    'Поки немає збережених проектів.':'No saved projects yet.',
    'У цього проекту ще немає запусків.':'This project has no runs yet.',
    'Створіть проект у вибраній теці або відкрийте наявний SARVEX-проект. Запуски та результати не запускаються автоматично при відкритті.':'Create a project in a selected folder or open an existing SARVEX project. Runs and results are never started automatically when a project opens.',
    'Локальний клієнт SARVEX InSAR Deformation Monitoring. Обчислення й файли залишаються на цьому комп’ютері.':'SARVEX InSAR Deformation Monitoring local client. Processing and files stay on this computer.',
    'Завантаження…':'Loading…','Режим роботи':'Product mode','Альфа-тестування':'Alpha testing','Артефакти':'Artifacts','Звіти й експорт':'Reports and exports','Про SARVEX':'About SARVEX',
    'Чернетка':'Draft','Не запускали':'Not started','Не вдалося оновити стан запусків:':'Could not refresh run status:',
    'Локальні записи черги та перевірені вихідні артефакти. Список формується з фактичних job records; елементи не змінюються.':'Local queue records and verified output artifacts. This list comes from actual job records; items are not modified.',
    'Завантаження записів…':'Loading records…','У черзі поки немає запусків і артефактів.':'The queue has no runs or artifacts yet.',
    'Хеш відсутній у записі':'Hash is not present in the record','Запис завершений, але опис продуктів у відповіді відсутній.':'The run completed, but the response has no product description.',
    'Доступні лише експорти, які має чинний backend. Невбудовані PDF, GeoTIFF і GeoJSON тут не імітуються.':'Only exports supported by the current backend are available. PDF, GeoTIFF, and GeoJSON exports that are not implemented are not simulated here.',
    'Файли результату':'Result files','Файли, перевірені метадані та походження запусків.':'Files, verified metadata, and run provenance.',
    'Доступні фактичні експорти та звіти поточного проекту.':'Available exports and reports for the current project.',
    'У цьому checkout доступні CSV і справжній XLSX для однієї вибраної точки. Груповий, відфільтрований і повний експорт поки не підключені. Перемикання вкладки не запускає обробку.':'This checkout supports CSV and genuine XLSX export for one selected point. Group, filtered, and full-product exports are not connected yet. Changing tabs does not start processing.',
    'Експорт вибраної точки':'Export selected point','CSV та XLSX містять фактичний часовий ряд, одиниці, референсування й перевірені метадані поточного запуску та шару.':'CSV and XLSX contain the observed time series, units, reference information, and verified metadata for the current run and layer.',
    'Повернутися до карти й вибрати точку':'Return to the map and select a point','Створити HTML-звіт точки':'Create point HTML report',
    'CSV часового ряду вибраної точки':'CSV time series for the selected point','Доступний після вибору точки в реальному результаті; файл містить дані та одиниці з відповідного observation endpoint.':'Available after selecting a point in an actual result; the file contains data and units from the corresponding observation endpoint.',
    'Відкрити результат і вибрати точку':'Open a result and select a point','Звіт числового порівняння':'Numerical comparison report',
    'Реальний JSON-звіт створюється для завершеного числового порівняння та містить його результати.':'A JSON report is created for a completed numerical comparison and contains its results.',
    'Перейти до контролю якості':'Go to quality control','Переглянути':'View','До карти результатів':'Back to results map',
    'Метод / рушій':'Method / engine','Період спостережень':'Observed period','Епохи зі значеннями':'Epochs with values',
    'Швидкість зміщення LOS':'LOS velocity','Невизначеність швидкості':'Velocity uncertainty','Невизначеність часового ряду':'Time series uncertainty',
    'Компонента':'Component','Додатний знак':'Positive sign','Опорна епоха':'Reference epoch',
    'Висота / залишкова висота':'Height / residual height','Часова когерентність':'Temporal coherence',
    'Когерентність окремої інтерферограми':'Single interferogram coherence','Агрегована когерентність':'Aggregated coherence',
    'Локальна X / Y':'Local X / Y','ID точки':'Point ID','Рядок / стовпець':'Row / column',
    'Довгота / широта':'Longitude / latitude','Код стану продукту':'Product status code',
    'Профіль':'Profile','Не вдалося прочитати capabilities:':'Could not read capabilities:','Жоден пошук, завантаження чи обчислення не було повторено.':'No search, download, or processing was repeated.',
    'Проект відкрито. Жоден пошук, завантаження чи обчислення не було повторено.':'Project opened. No search, download, or processing was repeated.',
    'Облікові дані не налаштовані':'Credentials are not configured','Токен збережено лише до завершення цього сеансу.':'Token is stored for this session only.',
    'Діє токен цього сеансу; також є захищений токен Windows.':'This session token is active; a protected Windows token is also stored.',
    'Токен є у Windows Credential Manager.':'Token is stored in Windows Credential Manager.',
    'Вхід через браузер доступний.':'Browser sign-in is available.','Вхід через браузер ще не налаштований.':'Browser sign-in is not configured yet.',
    'Показати':'Show','Сховати':'Hide','Введіть токен для перевірки.':'Enter a token to test.','Введіть токен для підключення.':'Enter a token to connect.',
    'Порівняння додано до локальної черги.':'Comparison added to the local queue.',
    'Повідомлень у журналі поки немає.':'No log messages yet.','Завантаження перевіреного результату…':'Loading verified result…',
    'Виберіть точку на карті.':'Select a point on the map.','У цій точці немає визначеного часового ряду.':'No time series is defined at this point.',
    'Роботу завершено. Цю вкладку можна закрити.':'Application closed. You can close this tab.','Застосунок завершено':'Application closed',
    'Рушії готові · локальний режим':'Engines ready · local mode','Чергу зупинено через помилку':'Queue stopped due to an error','Черга недоступна':'Queue is unavailable','Помилка запуску':'Startup error',
    'У черзі':'Queued','Виконується':'Running','Зупиняється':'Stopping','Завершено':'Completed','Помилка':'Error','Скасовано':'Cancelled','Перервано':'Interrupted','Не запускали':'Not started',
    'Метод і параметри':'Method and settings','Обробка':'Processing','Результати':'Results','Користувацький':'Guided','Розширений':'Advanced',
    'Обрано фактичний фрагмент Fernandina, 36 епох і 102 IFG. Натисніть «Додати до черги», щоб обчислити результат.':'Loaded the actual Fernandina sample: 36 epochs and 102 IFGs. Select “Add to queue” to run it.',
    'Видалити':'Remove','Контрольних точок:':'Control points:','Орієнтовна площа AOI:':'Approximate AOI area:','Площа AOI: перевірте геометрію':'AOI area: check the geometry',
    'Схематична карта OpenStreetMap · переміщуйте мапу або намалюйте AOI':'OpenStreetMap street map · pan the map or draw an AOI',
    'Базова карта недоступна. AOI можна намалювати або вставити вручну.':'Basemap unavailable. Draw the AOI or paste it manually.',
    'Клацайте, щоб додавати вершини; потім натисніть «Завершити».':'Click to add vertices, then select “Finish”.',
    'Протягніть курсор, щоб намалювати прямокутний AOI.':'Drag to draw a rectangular AOI.',
    'Клацайте, щоб додати контрольні точки; буфер заданий у метрах.':'Click to add control points; the buffer is set in metres.',
    'Переміщуйте карту, масштабуйте або редагуйте вершини AOI.':'Pan the map, zoom, or edit AOI vertices.',
    'Полігон має містити щонайменше три вершини.':'A polygon must contain at least three vertices.',
    'AOI очищено. Намалюйте нову територію або вставте її вручну.':'AOI cleared. Draw a new area or paste one manually.',
    'Введіть назву місця.':'Enter a place name.','Координати очікують широту −90…90, довготу −180…180.':'Coordinates must use latitude −90…90 and longitude −180…180.',
    'Координати введено як широта, довгота; мережевий пошук не виконувався.':'Coordinates were read as latitude, longitude; no network search was made.',
    'Пошук місця…':'Searching places…','Місць не знайдено.':'No places found.','Пошук місця недоступний.':'Place search is unavailable.',
    'Геометрія відсутня':'No geometry','Показати на мапі':'Show on map','Каталог ще не запитували':'Catalogue not queried yet','Орієнтовна площа: —':'Approximate area: —',
    'Для зведеного AOI вставте повний scene job JSON і залиште позначку «Використати цей JSON».':'For a merged AOI, paste the full scene job JSON and keep “Use this JSON” selected.',
    'Форму скинуто. Усі режими й чернетки повернуто до початкового стану.':'Form reset. All modes and drafts were returned to their initial state.',
    'Параметри пошуку змінилися. Повторіть запит, щоб отримати новий каталог і plan.':'Search settings changed. Search again to get a fresh catalogue and plan.',
    'Намалюйте AOI або додайте контрольні точки.':'Draw an AOI or add control points.','Вкажіть початкову й кінцеву дати.':'Set the start and end dates.',
    'Оберіть хоча б один супутник Sentinel-1.':'Select at least one Sentinel-1 satellite.','Оберіть хоча б одну підсмугу IW.':'Select at least one IW subswath.',
    'Буфер має бути від 1 до 30 000 метрів.':'Buffer must be between 1 and 30,000 metres.','BBOX має бути [west,south,east,north].':'BBOX must be [west,south,east,north].',
    'BBOX має задовольняти west < east і south < north.':'BBOX must satisfy west < east and south < north.',
    'ASF повернув повний burst-каталог і metadata-only plan. Завантаження ще не починалось.':'ASF returned a complete burst catalogue and metadata-only plan. No download has started.',
    'Каталог ASF неповний. Footprints показано, але створення plan і завантаження заблоковані.':'The ASF catalogue is incomplete. Footprints are shown, but planning and downloads are blocked.',
    'ASF повернув некоректні метадані. Перевірте попередження; plan заблоковано.':'ASF returned invalid metadata. Review the warnings; planning is blocked.',
    'Результати ASF показано, але coverage або структура блокують preflight. Дані не завантажувались.':'ASF results are shown, but coverage or structure blocked preflight. No data was downloaded.',
    'ASF stack перевірено; мережевий запит ще не починався.':'ASF stack checked; no network request has started.',
    'Вибір перевірено, але приватний ASF runtime відсутній. Завдання не буде поставлено в чергу.':'Selection checked, but the private ASF runtime is missing. The job will not be queued.',
    'Поставте підтвердження для показаного ASF stack selection.':'Confirm the displayed ASF stack selection.',
    'Спершу перевірте поточний plan і наявність приватного runtime.':'Check the current plan and private runtime first.',
    'Підтверджений ASF стек додано до локальної черги.':'Confirmed ASF stack added to the local queue.',
    'Передзапускова перевірка пройдена.':'Preflight passed.','Для preregistration заповніть Protocol ID, policy та observation plan.':'For preregistration, provide a Protocol ID, policy, and observation plan.',
    'Цей JSON уже має validation protocol; повторне прив’язування заборонене.':'This JSON already has a validation protocol; binding it again is not allowed.',
    'Candidate із preregistered protocol додано до локальної черги.':'Candidate with a preregistered protocol added to the local queue.',
    'Оберіть завершений PS/SBAS продукт із prepared, SAFE або scene job.':'Select a completed PS/SBAS product from a prepared, SAFE, or scene job.',
    'Спершу явно оберіть SAFE → PS або SAFE → SBAS.':'Explicitly select SAFE → PS or SAFE → SBAS first.',
    'Задача не містить повного структурно перевіреного багатодатного SAFE стека.':'The job does not contain a complete, structurally validated multi-date SAFE stack.',
    'ASF stack report має неповний або неупорядкований inventory SAFE.':'The ASF stack report has an incomplete or unordered SAFE inventory.',
    'Чергу недоступна':'Queue is unavailable','Передзапускова перевірка пройдена.':'Preflight passed.',
    'Оберіть completed candidate та reference.':'Select a completed candidate and reference.',
    'Запуск проекту ще не завантажений у чергу.':'The project run has not been loaded into the queue yet.',
    'Вибраний запуск не має готового результату для перегляду.':'The selected run has no completed result to view.',
    'Швидкість LOS · зведена географічна сітка':'LOS velocity · merged geographic grid','Швидкість LOS на радарній сітці':'LOS velocity on radar grid',
    'Швидкість LOS у вибраних PS-точках':'LOS velocity at selected PS points','У цій точці немає визначеного часового ряду.':'No time series is defined at this point.',
    'Застосунок завершено':'Application closed','Роботу завершено. Цю вкладку можна закрити.':'Application closed. You can close this tab.',
    'Рушії готові · локальний режим':'Engines ready · local mode','Помилка запуску':'Startup error','LOS, мм':'LOS, mm'
  };
  const uiWords={
    'Нове обчислення':'New computation','Користувацький':'User','Розширений':'Advanced',
    'Підказки спираються лише на перевірені метадані. Обидва режими проходять однакову попередню перевірку сервера.':'Guidance uses verified metadata only. Both modes use the same backend preflight.',
    'Довідник параметрів · одиниці, межі, ефект і джерела значень':'Parameter guide · units, limits, effects and sources',
    'Відкрити приклад Fernandina · справжні дані':'Open Fernandina example · real data',
    'Назва завдання':'Job name','Метод і вхідні дані':'Method and input data',
    'SBAS · готовий стек інтерферограм':'SBAS · prepared interferogram stack','PS · готовий стек точок':'PS · prepared point stack',
    'Sentinel-1 SAFE → SBAS · один burst/swath':'Sentinel-1 SAFE → SBAS · one burst/swath',
    'Sentinel-1 SAFE → PS · один burst/swath':'Sentinel-1 SAFE → PS · one burst/swath',
    'Зведена зона інтересу · кілька bursts/swaths → SBAS':'Merged AOI · multiple bursts/swaths → SBAS',
    'Зведена зона інтересу · кілька bursts/swaths → PS':'Merged AOI · multiple bursts/swaths → PS',
    'Вхідний файл':'Input file','Вибрати':'Browse','Формат':'Format','Прочитати заголовок':'Read header',
    'Файл залишається на вашому комп’ютері.':'The file stays on your computer.',
    'Підказки за метаданими':'Metadata guidance','Опорний рядок':'Reference: row','Опорний стовпець':'Reference: column',
    'Опорна епоха':'Reference: epoch','Оберіть епоху':'Select an epoch','Невизначеність':'Uncertainty',
    'Оберіть модель':'Select a model','За залишками моделі':'From model residuals','Надана коваріація':'Provided covariance',
    'Лише оцінки зміщень':'Displacement estimates only','Мінімальна когерентність':'Minimum coherence',
    'Політика компонентів':'Component policy','Оберіть після перевірки входу':'Select after input inspection',
    'Зіставляти з компонентом reference':'Match the reference component','Мітки відсутні · лише діагностика':'No labels · diagnostics only',
    'Поправки та параметри пам’яті':'Corrections and memory settings',
    'Поправки мають відповідати точному вхідному файлу. Невідому похибку поправки програма не трактує як нульову.':'Corrections must match the exact input file. Unknown correction uncertainty is not treated as zero.',
    'Файли поправок, один шлях на рядок':'Correction files, one path per line','Додати файл поправки':'Add correction file',
    'Пам’ять для блоку, MiB':'Block memory, MiB','Час, хвилин':'Time, minutes','Перевірити заголовки PS':'Inspect PS headers',
    'Фаза не сканується; аналізуються лише масиви й вісь дат.':'Only array metadata and the date axis are inspected; phase values are not scanned.',
    'PS: ресурсна рекомендація':'PS resource guidance','ID опорної точки':'Reference: point ID',
    'Ресурсний режим PS':'PS resource mode','Обробка':'Processing','Звичайна':'Standard','Просторові тайли':'Spatial tiles',
    'Розмір тайла, м':'Tile size, m','Перекриття, м':'Overlap, m','Макс. точок у тайлі':'Maximum points per tile','Ліміт злиття, MiB':'Merge limit, MiB',
    'Підказки за ASF stack report':'Guidance from ASF stack report','+ Додати SAFE':'+ Add SAFE',
    'Опорна дата, YYYYMMDD':'Reference date, YYYYMMDD','Підсмуга':'Subswath','Оберіть IW':'Select IW',
    'Поляризація':'Polarization','Оберіть поляризацію':'Select polarization','Оберіть метод':'Select a method',
    'ESD з явним prior':'ESD with explicit prior','Лише геометрія':'Geometry only',
    'Кількість хронологічних зв’язків SBAS':'Number of chronological SBAS connections',
    'Qualification policy, локальний JSON path':'Qualification policy, local JSON path','Опорні дані для кожного burst, JSON':'Reference per burst, JSON',
    'Повний опис завдання для інтеграції':'Full job specification','Оновити JSON із форми':'Update JSON from form',
    'Використати цей JSON для запуску':'Use this JSON for the run','Зафіксувати validation protocol до запуску':'Bind validation protocol before running',
    'Числова політика · insar-numerical-policy/1':'Numerical policy · insar-numerical-policy/1','План support · JSON':'Support plan · JSON',
    'Оновити шаблон за методом':'Update template for method','Попередня перевірка плану SAFE':'Preflight SAFE plan',
    'Додати до черги':'Add to queue','Скинути форму':'Reset form',
    'Потрібні дати та прямокутник на карті. Назва місця надсилається Nominatim лише після натискання «Знайти».':'Dates and a rectangle are required. Place queries go to Nominatim only after selecting Find.',
    'Пошук місця':'Place search','Параметри каталогу':'Catalogue filters','Геометрія та контрольні точки':'Geometry and control points',
    'Результати пошуку ASF':'ASF search results','Підготувати стек ASF':'Prepare ASF stack','Завантажити один burst SAFE':'Download one burst SAFE',
    'Вставити зону інтересу або координати вручну':'Enter AOI or coordinates manually','Початок':'Start','Кінець · включно':'End · inclusive',
    'Напрямок':'Orbit direction','Підсмуги':'Subswaths','Відносна орбіта':'Relative orbit','Буфер зони інтересу / точок, м':'AOI / point buffer, m',
    'Ліміт результатів':'Result limit','Шукати bursts':'Search bursts','Стек':'Stack','Назва завдання':'Job name',
    'Маршрут після складання':'Route after assembly','Додати ASF стек до черги':'Add ASF stack to queue',
    'Епоха':'Epoch','Ідентифікатор burst':'Burst identifier','Оберіть епоху':'Select an epoch',
  };
  const staticUi=[];
  const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  while(walker.nextNode()){
    const node=walker.currentNode,key=node.nodeValue.trim();
    if(!uiWords[key]||node.parentElement?.closest('script,style,pre,textarea'))continue;
    const option=node.parentElement?.closest('option');
    if(option&&!option.hasAttribute('value'))option.value=option.textContent;
    staticUi.push([node,node.nodeValue,key]);
  }
  window.sarvexT=(uk,en)=>document.documentElement.dataset.language==='en'?(en??uiWords[uk]??dynamicText[uk]??uk):uk;
  const translate=text=>typeof text==='string'?window.sarvexT(text):text;
  const staticText = new WeakMap();
  function writeElementText(element,text){
    const node=[...element.childNodes].find(child=>child.nodeType===Node.TEXT_NODE&&child.nodeValue.trim());
    if(node){if(!staticText.has(node))staticText.set(node,node.nodeValue);node.nodeValue=text;}
    else if(!element.children.length){if(!staticText.has(element))staticText.set(element,element.textContent);element.textContent=text;}
  }
  function setLanguage(language){
    const changed=state.language!==language;state.language=language;
    document.documentElement.lang=language;document.documentElement.dataset.language=language;
    for(const [node,original,key] of staticUi)node.nodeValue=language==='en'?original.replace(key,uiWords[key]):original;
    for(const [selector,values] of Object.entries(copyText)){
      document.querySelectorAll(selector).forEach(element=>writeElementText(element,values[language==='en'?1:0]));
    }
    const emptyCopy=language==='en'
      ?['After a run completes, select it in the run selector.','Select a map location to inspect its measurement.']
      :['Після завершення оберіть запуск у верхній панелі.','Натисніть на карті, щоб побачити вимірювання точки.'];
    const emptyParagraph=$('viewer-empty')?.querySelector('p');
    if(emptyParagraph)emptyParagraph.replaceChildren(document.createTextNode(emptyCopy[0]),document.createElement('br'),document.createTextNode(emptyCopy[1]));
    const placeholders={
      '#new-project-name':['Наприклад, Київ · Sentinel-1','e.g., Kyiv · Sentinel-1'],
      '#new-project-parent':['Виберіть папку на цьому комп’ютері','Choose a folder on this computer'],
      '#map-place-query':['Місто, адреса або широта,довгота','Place, address or latitude,longitude'],
      '#asf-stack-aoi':['GeoJSON Polygon','GeoJSON Polygon'],
      '#asf-stack-points':['24.0312,49.8421','24.0312,49.8421'],
    '#asf-stack-plan':['План з’явиться після пошуку ASF','The plan appears after the ASF search'],
      '#label':['Назва ділянки або серії','Area or series name'],
      '#input':['Виберіть локальний HDF5 / NPZ','Choose a local HDF5 / NPZ file'],
      '#ref-y':['Оберіть піксель','Select a pixel'],
      '#ref-x':['Оберіть піксель','Select a pixel'],
      '#coherence':['Без порога','No threshold'],
      '#corrections':['Атмосфера, іоносфера, DEM, припливи або орбіта','Atmosphere, ionosphere, DEM, tides, or orbit'],
      '#ref-point':['Оберіть точку за незалежними даними','Choose a point using independent data'],
      '#dem':['NPZ або GeoTIFF з datum','NPZ or GeoTIFF with a datum'],
      '#reference-date':['Дата з вашого стеку','Date from your stack'],
    };
    for(const [selector,values] of Object.entries(placeholders))document.querySelector(selector).placeholder=values[language==='en'?1:0];
    const accessible={
      '.sidebar>nav':['Основна навігація','Primary navigation'],'.project-stepper':['Етапи проекту','Project stages'],
      '.map-tools':['Інструменти карти','Map tools'],'.map-basemap-toggle':['Підкладка карти','Map basemap'],
      '#asf-map':['Карта для вибору території','Map for selecting an area'],
      '#map':['Карта швидкості зміщень LOS','LOS displacement velocity map'], '#chart':['Часовий ряд зміщень LOS','LOS displacement time series'],
      '.result-inspector':['Відомості вибраної точки','Selected point details'],
    '#point-quality-heading':['Якість і когерентність','Quality and coherence'],
    '#point-quality-empty':['Оберіть точку, щоб переглянути доступні показники.','Select a point to view available metrics.'],
    '#chart-empty':['Оберіть точку на карті для графіка.','Select a point on the map to see its chart.'],
      '#map-place-query':['Місце для переходу на карті','Place to locate on the map'],
      '#map-zoom-in':['Збільшити масштаб','Zoom in'],'#map-zoom-out':['Зменшити масштаб','Zoom out']
    };
    for(const [selector,values] of Object.entries(accessible))document.querySelectorAll(selector).forEach(element=>element.setAttribute('aria-label',values[language==='en'?1:0]));
    for(const [id,values] of Object.entries({
      'map-tool-pan':['Переміщення','Pan'],'map-tool-rectangle':['Прямокутник','Rectangle'],
      'map-tool-polygon':['Полігон','Polygon'],'map-finish-polygon':['Завершити малювання','Finish drawing'],
      'map-tool-points':['Контрольні точки','Control points'],'map-clear-area':['Очистити територію','Clear area']
    })){const button=$(id),label=values[language==='en'?1:0];if(button){button.setAttribute('aria-label',label);button.title=label;}}
    const labels={
      'new-project-name':['Назва проекту','Project name'],'new-project-parent':['Зберегти в','Save in'],
      'earthdata-token':['Токен NASA Earthdata для ASF','NASA Earthdata token for ASF'],
      'map-place-query':['Місто, адреса або широта,довгота','Place, address or latitude,longitude'],
      'asf-stack-start':['Початок','Start date'],'asf-stack-end':['Кінець · включно','End date · inclusive'],
      'asf-stack-direction':['Напрямок','Orbit direction'],'asf-stack-polarization':['Поляризація','Polarization'],
      'asf-stack-relative-orbit':['Відносна орбіта','Relative orbit'],
      'asf-stack-max-products':['Ліміт результатів','Maximum results'],'asf-stack-plan':['Підготовлений plan · JSON','Prepared plan · JSON'],
      'asf-stack-index':['Індекс стека','Stack index'],'asf-stack-label':['Назва завдання','Job label'],
      'asf-burst-epoch':['Епоха','Epoch'],'asf-burst-index':['Ідентифікатор burst','Burst identifier'],
      'asf-burst-label':['Назва завдання','Job label'],
      'label':['Назва завдання','Job label'],'kind':['Метод і вхідні дані','Method and input data'],
      'input':['Вхідний файл','Input file'],'format':['Формат','Format'],'ref-y':['Опорний рядок','Reference: row'],
      'ref-x':['Опорний стовпець','Reference: column'],'ref-epoch':['Опорна епоха','Reference: epoch'],
      'uncertainty':['Невизначеність','Uncertainty'],'coherence':['Мінімальна когерентність','Minimum coherence'],
      'corrections':['Файли поправок, один шлях на рядок','Correction files, one path per line'],
      'tile-memory':['Пам’ять для блоку, MiB','Block memory, MiB'],'timeout':['Час, хвилин','Timeout, minutes'],
      'ref-point':['ID опорної точки','Reference point ID'],'ps-mode':['Обробка','Execution mode'],
      'tile-size':['Розмір тайла, м','Tile size, m'],'tile-halo':['Перекриття, м','Overlap, m'],
      'tile-points':['Макс. точок у тайлі','Maximum points per tile'],'merge-memory':['Ліміт злиття, MiB','Merge memory limit, MiB'],
      'dem':['DEM','DEM'],'reference-date':['Опорна дата, YYYYMMDD','Reference date, YYYYMMDD'],
      'swath':['Підсмуга','Subswath'],'safe-polarization':['Поляризація','Polarization'],
      'sbas-connections':['Кількість хронологічних зв’язків SBAS','Number of chronological SBAS connections'],
      'coregistration':['Суміщення знімків','Coregistration'],'esd-residual-tolerance':['Допуск залишку ESD, пікселі','Допуск залишку ESD, пікселі'],
      'esd-prior':['ESD prior, JSON','ESD prior, JSON'],'qualification-policy':['Qualification policy, локальний JSON path','Qualification policy, local JSON path'],
      'bursts':['Опорні дані для кожного burst, JSON','Reference for each burst, JSON'],
      'specification':['Повний опис завдання для інтеграції','Full processing specification'],
      'validation-protocol-id':['Protocol ID','Protocol ID'],'comparison-candidate':['Candidate','Candidate'],
      'comparison-reference':['Reference','Reference'],'comparison-policy':['Числова політика · insar-numerical-policy/1','Numerical policy · insar-numerical-policy/1'],
      'comparison-plan':['План спостережень · JSON','Observation plan · JSON'],
    };
    for(const [id,values] of Object.entries(labels)){
      const element=$(id),label=element?.closest('label');if(label)writeElementText(label,values[language==='en'?1:0]);
    }
    $('theme-select').value=document.documentElement.dataset.themeChoice||'dark';
    $('language-select').value=language;
    window.sarvexMapLanguageChanged?.();
    window.sarvexResultMapLanguageChanged?.();
    window.sarvexWorkspaceRefreshLabels?.();
    window.sarvexAppLanguageChanged?.();
    window.sarvexRefresh?.();
    if($('source-settings-dialog').open)loadCredentialSettings();
    if(changed&&state.project)setTimeout(()=>{if(state.project)showScreen(state.screen);},0);
  }
  function setTheme(choice){
    const selected=['dark','light'].includes(choice)?choice:'dark';
    document.documentElement.dataset.themeChoice=selected;
    document.documentElement.dataset.theme=selected;
    try{localStorage.setItem('sarvex-theme',selected);}catch{}
  }
  function setLocalePreference(language){
    const selected=language==='en'?'en':'uk';setLanguage(selected);
    try{localStorage.setItem('sarvex-language',selected);}catch{}
  }
  $('theme-select').onchange=event=>setTheme(event.target.value);
  $('language-select').onchange=event=>setLocalePreference(event.target.value);
  setLanguage(document.documentElement.dataset.language==='en'?'en':'uk');
  const methodLabel = value => value === 'ps' ? 'PS-InSAR' : value === 'sbas' ? 'SBAS' : translate('Метод не вибрано');
  const stageLabel = value => translate(({data:'Знімки',method:'Метод і параметри',processing:'Обробка',results:'Результати'}[value] || 'Знімки'));
  const make = (tag, cls, text) => { const node=document.createElement(tag); if(cls)node.className=cls; if(text!==undefined)node.textContent=translate(text); return node; };

  function projectCard(item) {
    const unavailable=item.availability!=='AVAILABLE';
    const card = make('article', 'project-card' + (unavailable ? ' project-unavailable' : ''));
    const main = make('div','project-card-main');
    main.append(make('strong','',item.name || (unavailable?'Проект недоступний':'Проект')),make('span','',item.path || 'Шлях не зареєстрований'));
    main.append(make('span','project-card-meta',unavailable
      ?window.sarvexT('Останні відомі метадані; теку не знайдено або диск недоступний.','Last known metadata; the folder is missing or its drive is unavailable.')
      :`${window.sarvexT('Оновлено','Updated')}: ${dateLabel(item.updated_utc)}`));
    const freshness = unavailable
      ?item.summary_source==='LAST_KNOWN'
        ?(item.has_results
          ?window.sarvexT('Остання перевірка: результати були; тепер файли недоступні','Last checked: results were present; files are unavailable now')
          :window.sarvexT('Остання перевірка: результатів не було; поточний стан невідомий','Last checked: no results were found; current state is unknown'))
        :window.sarvexT('Дані про результати недоступні','Result information is unavailable')
      :item.results_freshness === 'CURRENT' ? window.sarvexT('актуальні','current')
      : item.results_freshness === 'STALE' ? window.sarvexT('застарілі після зміни входів','stale after input changes')
      : item.results_freshness === 'UNKNOWN' ? window.sarvexT('є, але актуальність не підтверджено','present, freshness unknown')
      : window.sarvexT('немає','none');
    main.append(make('span','project-card-meta',`${window.sarvexT('Результати','Results')}: ${freshness}`));
    const period = item.period || {};
    const values = [
      ['Територія',item.aoi_label || (unavailable?'Метадані недоступні':'Територію не вибрано')],
      ['Період',period.start || period.end ? `${dateLabel(period.start)} — ${dateLabel(period.end)}` : unavailable?'Метадані недоступні':'Дати не задані'],
      ['Метод · етап',`${methodLabel(item.method)} · ${stageLabel(item.active_stage)}`],
      ['Обробка',unavailable?window.sarvexT('Стан невідомий · тека недоступна','Unknown · folder unavailable')
        :STATUS[item.processing_state] || item.processing_state || 'Стан невідомий']
    ];
    card.append(main);
    for (const [label,value] of values) { const cell=make('div','project-card-cell'); cell.append(make('b','',label),make('span','',value)); card.append(cell); }
    const action = make('button','project-card-open',item.availability === 'AVAILABLE' ? (item.has_results?'Відкрити результати':'Відкрити') : 'Знайти теку');
    action.type='button';
    action.onclick=()=> item.availability === 'AVAILABLE' ? openProject(item.id) : relinkProject();
    card.append(action);
    if (unavailable) card.title='Проект переміщено або його диск зараз недоступний. Дані не змінювалися.';
    return card;
  }

  async function loadProjects() {
    const root=$('project-list'); if(!root)return;
    root.replaceChildren(make('p','hint','Завантаження проектів…'));
    try {
      const data=await api('/api/projects'); root.replaceChildren();
      if (!Array.isArray(data.projects) || !data.projects.length) {
        const empty=make('div','project-empty');
        empty.append(make('strong','', 'Поки немає збережених проектів.'), make('p','', 'Створіть проект у вибраній теці або відкрийте наявний SARVEX-проект. Запуски та результати не запускаються автоматично при відкритті.'));
        root.append(empty); return;
      }
      for(const item of data.projects) root.append(projectCard(item));
    } catch(error) { root.replaceChildren(make('p','message error',`Не вдалося прочитати локальні проекти: ${error.message}`)); }
  }

  function searchDraft() {
    const read=id=>$(id)?.value ?? '';
    let aoi=null; try { if(read('asf-stack-aoi').trim()) aoi=JSON.parse(read('asf-stack-aoi')); } catch { aoi=read('asf-stack-aoi'); }
    const points=read('asf-stack-points').split(/\r?\n/).filter(x=>x.trim()).map(x=>x.trim());
    return {file_type:read('asf-file-type'),group_id:read('asf-group-id').trim().toUpperCase(),frame_numbers:window.sarvexFrameDraft?.()||[],slc_polarization:read('asf-slc-polarization'),start:read('asf-stack-start'),end:read('asf-stack-end'),directions:read('asf-stack-direction'),
        polarization:sarvexSearchChannel(),relative_orbit:null,relative_orbits:window.sarvexOrbitDraft?.()||null,
      reference_buffer_m:0,max_products:read('asf-stack-max-products'),
      platforms:[...document.querySelectorAll('.asf-platform:checked')].map(x=>x.value),
      subswaths:[...document.querySelectorAll('.asf-subswath:checked')].map(x=>x.value),
      aoi,control_points:points, aoi_label: $('map-aoi-label')?.value || '',
      auto_pair_date:$('asf-auto-pair').checked,auto_pair_overlap:$('asf-auto-overlap').checked};
  }
  function selectedProducts() {
    const value=state.project?.project?.selected_products;
    return Array.isArray(value)?value:[];
  }
  function configurationSnapshot() {
    const values={};
    for(const el of document.querySelectorAll('#job-form input[id],#job-form select[id],#job-form textarea[id]')){
      if(['password','file','submit','button'].includes(el.type))continue;
      if(el.type==='checkbox')values[el.id]=el.checked;
      else if(el.type==='radio'){if(el.checked)values[el.id]=el.value;}
      else values[el.id]=el.value;
    }
    return {mode:currentMode(),values,acquisitions:window.sarvexGetAcquisitions?.()||[],automatic_decisions:window.sarvexGetDecisionSnapshot?.()||null};
  }
  const copyDraft = value => JSON.parse(JSON.stringify(value));
  const blankDraft = copyDraft(configurationSnapshot());
  let draftTabs={active:null,items:[]};
  function newDraft(config=blankDraft) {
    const id=globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);
    const prefix=window.sarvexT('Чернетка','Draft');
    let number=1;while(draftTabs.items.some(x=>x.name===prefix+' '+number || (typeof x.name==='string' && x.name.endsWith(' - '+prefix+' '+number))))number++;
    const name=prefix+' '+number;
    return {id,name,configuration:copyDraft(config)};
  }
  function loadDraftTabs(config) {
    const saved=config?.draft_tabs;
    const items=Array.isArray(saved?.items)?saved.items.filter(x=>x&&typeof x.id==='string'&&x.configuration?.values):[];
    draftTabs={active:null,items:[]};
    draftTabs=items.length?{items:copyDraft(items),active:saved.active}:{items:[newDraft(config||blankDraft)],active:null};
    if(!draftTabs.items.some(x=>x.id===draftTabs.active))draftTabs.active=draftTabs.items[0].id;
    const active=draftTabs.items.find(x=>x.id===draftTabs.active);
    // The top-level configuration remains the current draft for older project readers.
    return active.configuration;
  }
  function storeActiveDraft() {
    const active=draftTabs.items.find(x=>x.id===draftTabs.active);
    if(active)active.configuration=configurationSnapshot();
  }
  function activateDraft(id) {
    const item=draftTabs.items.find(x=>x.id===id);if(!item)return false;
    if(draftTabs.active!==id){
      storeActiveDraft();draftTabs.active=id;
      const restoring=state.restoring;state.restoring=true;
      try{restoreConfiguration(item.configuration);}finally{state.restoring=restoring;}
      persistConfiguration();
    }
    window.dispatchEvent(new Event('sarvex-draft-tabs-changed'));return true;
  }
  window.sarvexDraftTabs={
    list:()=>draftTabs.items.map(({id,name})=>({id,name})),active:()=>draftTabs.active,
    select:activateDraft,
    add:()=>{storeActiveDraft();const item=newDraft();draftTabs.items.push(item);return activateDraft(item.id);},
    addChannels:(channels,masterDate)=>{
      if(!Array.isArray(channels)||!channels.length)return;
      storeActiveDraft();
      const base=draftTabs.items.find(x=>x.id===draftTabs.active)?.configuration;
      if(!base)return;
      for(const channel of channels){
        const config=copyDraft(base), values=config.values;
        values.swath=channel.swath;values['safe-polarization']=channel.polarization;
        values['reference-date']=masterDate;
        for(const id of ['coreg-stage','pixel-roi','esd-prior','esd-residual-tolerance','project-asf-source'])values[id]='';
        values.bursts='{}';values['project-asf-epochs']='[]';
        config.acquisitions=channel.paths.map(safe=>({safe,orbit:''}));
        config.automatic_decisions={schema_version:'sarvex-ui-guidance-state/2'};
        const item=newDraft(config);
        item.name=channel.swath+' '+channel.polarization+' - '+item.name;
        draftTabs.items.push(item);
      }
      persistConfiguration();
      window.dispatchEvent(new Event('sarvex-draft-tabs-changed'));
    },
    close:id=>{
      const item=draftTabs.items.find(x=>x.id===id);if(!item)return false;
      if(!window.confirm(window.sarvexT('Закрити й видалити цю чернетку?','Close and delete this draft?')))return false;
      const index=draftTabs.items.indexOf(item),wasActive=id===draftTabs.active;
      draftTabs.items.splice(index,1);
      if(!draftTabs.items.length)draftTabs.items.push(newDraft());
      if(wasActive){draftTabs.active=null;activateDraft(draftTabs.items[Math.min(index,draftTabs.items.length-1)].id);}
      else {persistConfiguration();window.dispatchEvent(new Event('sarvex-draft-tabs-changed'));}
      return true;
    }
  };
  function currentMode() { return 'user'; }
  window.sarvexGetDisplayMode=()=>currentMode();
  function methodFromForm() {
    const kind=$('kind')?.value || '';
    return kind==='ps'||kind.endsWith('_ps') ? 'ps' : kind==='sbas'||kind.endsWith('_sbas') ? 'sbas' : null;
  }
  function restoreConfiguration(config) {
    if(!config||typeof config!=='object')return;
    const values=config.values && typeof config.values==='object' ? config.values : {};
    const savedReferenceEpoch=values['ref-epoch'];
    for(const [id,value] of Object.entries(values)){
      if(id==='ref-epoch')continue;
      const el=$(id); if(!el || el.type==='password')continue;
      if(el.type==='checkbox')el.checked=Boolean(value);
      else if(el.type==='radio')el.checked=el.value===value;
      else if(typeof value==='string'||typeof value==='number')el.value=String(value);
    }
    if(!Object.hasOwn(values,'guided-method-choice')){
      const kind=values.kind||'';
      $('guided-method-choice').value=kind==='ps'||kind.endsWith('_ps')?'ps':kind==='sbas'||kind.endsWith('_sbas')?'sbas':'';
    }
    if(Array.isArray(config.acquisitions)){
      window.sarvexSetAcquisitions?.(config.acquisitions.filter(item=>item&&typeof item.safe==='string'&&typeof (item.orbit||'')==='string')
        .map(item=>({safe:item.safe,orbit:item.orbit||''})));
    }
    $('kind').dispatchEvent(new Event('change',{bubbles:true}));
    window.sarvexRestoreDecisionSnapshot?.(config.automatic_decisions);
    const epochSelect=$('ref-epoch');
    if((typeof savedReferenceEpoch==='string'||typeof savedReferenceEpoch==='number')
        && [...epochSelect.options].some(option=>option.value===String(savedReferenceEpoch)))
      epochSelect.value=String(savedReferenceEpoch);
    const advanced=$('specification-details'); if(advanced)advanced.open=$('use-json').checked;
  }
  function restoreSearch(project) {
    window.sarvexResetAsfSearch?.();
    const q=project.search_request||{};
    $('asf-auto-pair').checked=q.auto_pair_date===true;
    $('asf-auto-overlap').checked=q.auto_pair_overlap===true;
    const set=(id,value)=>{const el=$(id);if(el&&value!==undefined&&value!==null)el.value=String(value);};
    set('asf-file-type',q.file_type||'BURST');window.sarvexRestoreFrames?.(q.frame_numbers?.length?q.frame_numbers:(q.frame_number!=null?[q.frame_number]:[]));set('asf-group-id',q.group_id||'');set('asf-slc-polarization',q.slc_polarization||'ANY');window.sarvexSearchUiSync?.();set('asf-stack-start',q.start?.slice(0,10)); set('asf-stack-end',q.end?.slice(0,10));
    set('asf-stack-direction',Array.isArray(q.directions)?(q.directions.length===2?'BOTH':q.directions[0]):q.directions); set('asf-stack-polarization',sarvexPolarizationChannel(q.polarization||q.slc_polarization));

    set('asf-stack-max-products',q.max_products); set('map-place-query',project.aoi_label||q.aoi_label); set('map-aoi-label',project.aoi_label||q.aoi_label);
    for(const el of document.querySelectorAll('.asf-platform'))el.checked=q.platforms?.length?q.platforms.includes(el.value):el.defaultChecked;
    for(const el of document.querySelectorAll('.asf-subswath'))el.checked=q.subswaths?.length?q.subswaths.includes(el.value):el.defaultChecked;
    const aoi=project.aoi ?? (typeof q.aoi==='object'?q.aoi:null);
    const points=Array.isArray(q.control_points)?q.control_points:[];
    $('asf-stack-aoi').value=aoi?JSON.stringify(aoi):typeof q.aoi==='string'?q.aoi:'';
    $('asf-stack-points').value=points.map(x=>Array.isArray(x)?x.join(','):String(x)).join('\n');
    window.sarvexMapSetSelection?.(aoi,points);
    window.sarvexMapSetMarkers?.(project.map_markers||[],project.map_marker_identity);
    if(project.map_view)window.sarvexMapSetView?.(project.map_view);
    const discovery=project.discovery;
    if(discovery?.products){window.sarvexMapSetProducts?.(discovery.products);}
    window.sarvexMapSetCheckedProducts?.(project.selected_burst_ids||[]);
    $('asf-stack-plan').value=''; $('asf-stack-select').replaceChildren(); $('asf-stack-select').disabled=true;
    $('asf-stack-index').value=''; $('asf-stack-confirm').checked=false; $('asf-stack-preview').hidden=true;
    window.sarvexInvalidateSearch?.();
    if(discovery?.summary)window.sarvexRenderAsfCatalogueSummary?.(discovery.summary,{saved:true});
    else {
      window.sarvexMapSetProducts?.([]);window.sarvexClearAsfCatalogueSummary?.();
    }
    window.sarvexRestoreOrbit?.(q.relative_orbits||q.relative_orbit);
  }

  function resetProjectControls() {
    $('job-form').reset();
    window.sarvexSetAcquisitions?.([]);
    for(const id of ['asf-stack-aoi','asf-stack-points','asf-stack-start','asf-stack-end','asf-stack-direction',
      'asf-stack-polarization','asf-stack-relative-orbit','asf-desc-orbit','asf-stack-max-products','map-place-query','map-aoi-label']){
      const el=$(id);if(el){if(el.type==='checkbox')el.checked=el.defaultChecked;else el.value=el.defaultValue;}
    }
    for(const el of document.querySelectorAll('.asf-platform,.asf-subswath'))el.checked=el.defaultChecked;$('asf-file-type').value='BURST';$('asf-group-id').value='';window.sarvexRestoreFrames?.([]);$('asf-slc-polarization').value='ANY';window.sarvexSearchUiSync?.();
    $('asf-stack-plan').value='';$('asf-stack-index').value='';$('asf-stack-confirm').checked=false;
    $('asf-stack-select').replaceChildren();$('asf-stack-select').disabled=true;
    window.sarvexInvalidateSearch?.();
    window.sarvexRestoreOrbit?.(null);
    window.sarvexMapSetSelection?.(null,[]);
    window.sarvexMapSetMarkers?.([]);
    window.sarvexMapSetProducts?.([]);
    window.sarvexMapSetCheckedProducts?.([]);
    $('kind').dispatchEvent(new Event('change',{bubbles:true}));
  }

  function setVisibility(stage) {
    const data=$('asf-stack-panel'), intro=document.querySelector('.intro'), workspace=document.querySelector('.workspace');
    const left=document.querySelector('.left-column'), right=document.querySelector('.right-column');
    const compose=$('compose-panel'), jobs=$('jobs-panel'), comparison=$('comparison-panel'), viewer=$('viewer-panel'), report=$('comparison-report-panel');
    if(intro)intro.hidden=true;
    data.hidden=stage!=='data'; workspace.hidden=stage==='data';
    if(left)left.hidden=stage==='results';
    if(right)right.hidden=stage==='method';
    if(compose)compose.hidden=stage!=='method';
    if(jobs)jobs.hidden=stage!=='processing';
    if(comparison)comparison.hidden=stage!=='results';
    if(viewer)viewer.hidden=stage!=='results';
    if(report)report.hidden=stage!=='results';
    workspace.classList.toggle('workflow-single',stage==='results');
    window.sarvexWorkspaceSetProject?.(state.project?.project?.id);
    window.sarvexWorkspaceSetStage?.(stage);
    for(const b of document.querySelectorAll('[data-project-stage]')){
      b.classList.toggle('active',b.dataset.projectStage===stage);
      b.setAttribute('aria-current',b.dataset.projectStage===stage?'step':'false');
    }
  }
  function updateHeader() {
    const project=state.project?.project; if(!project)return;
    window.sarvexActiveProjectName=project.name;
    $('active-project-name').textContent=project.name;
    $('active-project-location').textContent=translate(state.project.summary?.aoi_label || project.aoi_label || 'Територію не вибрано');
    $('active-project-status').textContent=translate(STATUS[state.project.summary?.processing_state] || 'Чернетка');
    $('method-area-summary').textContent=$('active-project-location').textContent;
  }
  let stageGeneration=0;
  async function setStage(stage,persist=true) {
    // Older projects can still contain the former method stage.
    if(stage==='method')stage='processing';
    if(!STAGES.includes(stage)||!state.project)return;
    const generation=++stageGeneration, projectId=state.project.project.id, projectGeneration=state.generation;
    const current=()=>generation===stageGeneration&&projectGeneration===state.generation&&state.project?.project?.id===projectId;
    if(state.screen!==stage)window.sarvexClearTransientMessage?.();
    state.screen=stage;
    $('workflow-screen-panel').hidden=true;
    setVisibility(stage); state.project.project.active_stage=stage; updateHeader();
    setWorkflowNavActive(stage);
    if(persist)queueSave({active_stage:stage});
    if(persist)await flushSave();
    if(!current())return;
    if(stage==='processing'||stage==='results'){
      await window.sarvexRefresh?.();
      if(!current())return;
      try {
        const fresh=await api(`/api/projects/${projectId}`);
        if(!current())return;
        if(fresh.project.revision>=state.project.project.revision)state.project=fresh;
        updateHeader();
      }
      catch(error) { if(current())appNotice(`Не вдалося оновити стан запусків: ${error.message}`,true); }
    }
    if(stage==='results'){
      window.sarvexResultMap?.setView(state.project.project.map_view);
      const completed=(state.project.runs||[]).filter(item=>item.state==='COMPLETED').sort((a,b)=>(a.created_utc||'').localeCompare(b.created_utc||''));
      const latestProduct=[...completed].reverse().find(item=>Array.isArray(item.result?.products)&&item.result.products.length);
      const latest=latestProduct||completed[completed.length-1];
      const saved=window.sarvexWorkspaceGetResultSelection?.();
      const existingId=window.sarvexViewedJobId?.();
      const validIds=new Set(completed.map(item=>item.id));
      const targetId=saved?.jobId&&validIds.has(saved.jobId)?saved.jobId:
        existingId&&validIds.has(existingId)?existingId:latest?.id;
      if(targetId)try{
        if(existingId!==targetId)await window.sarvexShowJob?.(targetId);
        if(!current())return;
        if(saved?.jobId===targetId&&saved.query&&window.sarvexCurrentObservationQuery?.()!==saved.query)await window.sarvexRestoreResultSelection?.(saved.query);
      }catch(error){appNotice(`Завершений запуск є, але його результат не вдалося відкрити: ${error.message}`,true);}
      if(state.project.summary?.results_freshness==='STALE')appNotice('Входи проекту змінилися після збережених результатів. Їх відкрито для перегляду; повторний запуск не створювався.');
      else if(state.project.summary?.results_freshness==='UNKNOWN')appNotice('Є завершені результати без збереженого знімка входів, тому їхню актуальність визначити неможливо.');
    }
  }
  function setWorkflowNavActive(screen){
    for(const button of document.querySelectorAll('[data-workflow-screen]')){
      const active=button.dataset.workflowScreen===screen;
      const parentActive=STAGES.includes(screen)?false:screen!=='about'&&STAGES.includes('results')&&['result-map','analysis','comparison','artifacts','reports','logs','fusion'].includes(screen)&&button.dataset.workflowScreen==='results';
      button.classList.toggle('active',active||parentActive);button.setAttribute('aria-current',active?(button.classList.contains('stage-nav')?'step':'page'):'false');
    }
  }
  function showSpecialPanel(title,subtitle,resultPane=null){
    const panel=$('workflow-screen-panel');panel.replaceChildren();
    if(document.documentElement.dataset.language==='en'){
      const titles={'Артефакти':'Artifacts','Звіти й експорт':'Reports and exports','Про SARVEX':'About SARVEX',
        'Комбінація геометрій LOS → E/U':'LOS geometry fusion'};
      const subtitles={'Файли, перевірені метадані та походження запусків.':'Files, verified metadata, and run provenance.',
        'Перегляд доступних локальних звітів та наявних форматів експорту.':'Available local reports and export formats.',
        'Версія, профіль і доступність компонентів із фактичного API.':'Version, profile, and component availability from the live API.',
        'Сторінка доступна для перегляду; розрахунок Fusion у цій збірці заблоковано.':'This page is available for review; Fusion calculation is blocked in this build.'};
      title=titles[title]||title;subtitle=subtitles[subtitle]||subtitle;
    }
    const header=make('div','screen-panel-heading');header.append(make('p','eyebrow','SARVEX · ЛОКАЛЬНИЙ ПРОЕКТ'),make('h1','',title),make('p','hint',subtitle));
    panel.append(header);$('asf-stack-panel').hidden=true;document.querySelector('.intro').hidden=true;panel.hidden=false;
    if(resultPane){const target=$(`results-${resultPane}-pane`);if(target)target.append(panel);$('results-bottom-panel').hidden=false;}
    else {const home=$('home');home.insertBefore(panel,$('asf-stack-panel'));document.querySelector('.workspace').hidden=true;window.sarvexWorkspaceSetStage?.('about');}
  }
  function restrictJobsToProject(jobs){
    const projectId=state.project?.project?.id;
    if(!projectId)return jobs;
    const runIds=new Set((state.project?.runs||[]).map(item=>item.id));
    return jobs.filter(item=>item.project_id===projectId||runIds.has(item.id));
  }
  async function renderArtifacts(){
    const panel=$('workflow-screen-panel');panel.append(make('p','hint','Локальні записи черги та перевірені вихідні артефакти. Список формується з фактичних job records; елементи не змінюються.'));
    const list=make('div','artifact-list');list.append(make('p','hint','Завантаження записів…'));panel.append(list);
    try{
      const response=await api('/api/jobs');list.replaceChildren();
      const jobs=restrictJobsToProject(Array.isArray(response.jobs)?response.jobs:[]);
      if(!jobs.length){list.append(make('div','project-empty','У черзі поки немає запусків і артефактів.'));return;}
      for(const job of jobs){
        const card=make('article','artifact-card');
        card.append(make('strong','',job.label||job.id),make('span','artifact-meta',`${job.kind||'unknown'} · ${STATUS[job.state]||job.state} · ${job.created_utc||'час невідомий'}`));
        card.append(make('code','artifact-id',job.id));
        const products=job.result?.products||job.completion?.products||[];
        if(products.length){
          const table=make('div','artifact-products');
          products.forEach((item,index)=>{
            const row=make('div','artifact-product');
            row.append(make('span','',`${item.kind||'product'} · ${item.directory||item.name||`продукт ${index+1}`}`));
            const digest=item.data_sha256||item.sha256||'';row.append(make('code','',digest?`SHA-256 ${digest}`:'Хеш відсутній у записі'));
            if(Number.isFinite(item.data_bytes))row.append(make('span','fine',`${item.data_bytes.toLocaleString('uk-UA')} байт`));
            table.append(row);
          });card.append(table);
        }else if(job.kind==='comparison'&&job.result?.comparison_report){card.append(make('pre','artifact-report',JSON.stringify(job.result.comparison_report,null,2)));}
        else if(job.state==='COMPLETED')card.append(make('p','fine','Запис завершений, але опис продуктів у відповіді відсутній.'));
        list.append(card);
      }
    }catch(error){list.replaceChildren(make('p','message error',`Не вдалося прочитати артефакти: ${error.message}`));}
  }
  function selectionExportPanel(panel){
    const t=window.sarvexT, context=window.sarvexExportContext?.();
    const section=make('section','report-action'),scope=make('select'),format=make('select');
    section.id='selection-export-panel';scope.id='selection-export-scope';format.id='selection-export-format';
    section.append(make('h2','',t('Експорт набору','Export selection')));
    const option=(value,label)=>{const item=make('option','',label);item.value=value;return item;};
    scope.append(option('group',t('Група точок','Point group')),option('filtered',t('Після фільтрів','Filtered set')),option('all',t('Усі результати','All results')));
    format.append(option('csv','CSV + metadata (.zip)'),option('xlsx','Excel (.xlsx)'));
    const field=(label,control)=>{const item=make('label','',label);item.append(control);return item;};
    const min=make('input'),max=make('input'),valid=make('input');min.type=max.type='number';min.step=max.step='any';valid.type='checkbox';valid.checked=true;
    const filters=make('div','selection-export-filters');filters.append(field(t('Мін. швидкість, мм/рік','Min velocity, mm/year'),min),field(t('Макс. швидкість, мм/рік','Max velocity, mm/year'),max),field(t('Лише дійсні','Valid only'),valid));
    const preview=make('p','fine'),status=make('p','fine'),progress=make('progress');progress.max=100;progress.hidden=true;
    const start=make('button','secondary',t('Експортувати','Export')),cancel=make('button','quiet',t('Скасувати','Cancel'));start.type=cancel.type='button';cancel.hidden=true;
    start.id='selection-export-start';status.id='selection-export-status';
    section.append(make('p','fine',t('На карті натискайте Shift + клік, щоб додати або прибрати точку з групи.','Use Shift + click on the map to add or remove points from the group.')),
      make('p','fine',t('Група: до 10 000 точок. Великі XLSX автоматично діляться на аркуші; CSV містить окремий файл метаданих.','Groups support up to 10,000 points. Large XLSX files are split into sheets; CSV includes a separate metadata file.')),
      field(t('Обсяг','Scope'),scope),field(t('Формат','Format'),format),filters,preview,start,cancel,progress,status);
    const clear=make('button','quiet',t('Очистити групу','Clear group'));clear.type='button';section.append(clear);panel.append(section);
    function update(){
      const current=window.sarvexExportContext?.(),same=current&&context&&current.jobId===context.jobId&&current.productIndex===context.productIndex&&current.projectId===context.projectId;
      filters.hidden=scope.value!=='filtered';clear.hidden=scope.value!=='group';
      const count=scope.value==='group'?current?.points.length:scope.value==='all'?current?.total:null;
      preview.textContent=same?`${t('Проект','Project')}: ${window.sarvexActiveProjectName||current.projectId} · ${t('Запуск','Run')}: ${current.jobId} · ${t('Шар','Layer')}: ${current.productIndex} · ${t('Точок','Points')}: ${count??t('після фільтрації','after filtering')} · ${t('Показники: LOS, швидкість, невизначеність, стан','Metrics: LOS, velocity, uncertainty, status')}`:t('Відкрийте результат і виберіть шар.','Open a result and select a layer.');
      start.disabled=!same||(scope.value==='group'&&!count);clear.disabled=!same;
    }
    clear.onclick=()=>{window.sarvexClearExportGroup?.();update();};
    scope.onchange=update;update();
    start.onclick=async()=>{
      const current=window.sarvexExportContext?.();if(!current)return;
      if(!context||current.jobId!==context.jobId||current.productIndex!==context.productIndex||current.projectId!==context.projectId){update();return;}
      const selectedFormat=format.value;
      const selection={scope:scope.value};
      if(scope.value==='group')selection.points=current.points;
      if(scope.value==='filtered')selection.filters={valid_only:valid.checked,velocity_min:min.value===''?null:Number(min.value),velocity_max:max.value===''?null:Number(max.value)};
      start.disabled=true;status.textContent=t('Підготовка…','Preparing…');progress.hidden=false;progress.value=0;
      const monitor=make('aside','export-monitor'),monitorText=make('span','',status.textContent),monitorProgress=make('progress'),monitorCancel=make('button','quiet',t('Скасувати','Cancel'));
      monitor.setAttribute('role','status');monitorProgress.max=100;monitorCancel.type='button';monitorCancel.disabled=true;
      monitor.append(monitorText,monitorProgress,monitorCancel);document.body.append(monitor);
      try{
        const task=await api('/api/jobs/'+encodeURIComponent(current.jobId)+'/selection-exports',{project_id:current.projectId,product_index:current.productIndex,format:selectedFormat,selection});
        cancel.hidden=false;cancel.onclick=()=>api('/api/selection-exports/'+task.id+'/cancel',{}).catch(error=>{status.textContent=error.message;});
        monitorCancel.disabled=false;monitorCancel.onclick=()=>cancel.click();
        while(true){
          const result=await api('/api/selection-exports/'+task.id);
          if(result.total){const fraction=result.scanned/result.total;progress.value=selectedFormat==='xlsx'?(result.phase+fraction)*50:fraction*100;}
          status.textContent=`${result.state} · ${result.scanned}/${result.total??'…'}`;
          monitorText.textContent=`${current.jobId} · ${status.textContent}`;monitorProgress.value=progress.value;
          if(result.state==='COMPLETED'){
            progress.value=100;status.textContent+=` · ${t('Точок','Points')}: ${result.points}`;
            const link=document.createElement('a');link.href='/api/selection-exports/'+task.id+'/download';link.download='';document.body.append(link);link.click();link.remove();break;
          }
          if(result.state!=='RUNNING')throw new Error(result.error||result.state);
          await new Promise(resolve=>setTimeout(resolve,750));
        }
      }catch(error){status.textContent=error.message;monitorText.textContent=error.message;}
      finally{cancel.hidden=true;monitorCancel.disabled=true;setTimeout(()=>monitor.remove(),4000);update();}
    };
  }
  async function renderReports(){
    const panel=$('workflow-screen-panel');
    selectionExportPanel(panel);
    const csv=make('section','report-action');csv.append(make('h2','', 'Експорт вибраної точки'),make('p','fine','CSV та XLSX містять фактичний часовий ряд, одиниці, референсування й перевірені метадані поточного запуску та шару.'));
    const exportButton=make('button','secondary','Повернутися до карти й вибрати точку');exportButton.type='button';exportButton.onclick=()=>showScreen('result-map');csv.append(exportButton);
    for(const [label,action] of [[window.sarvexT('Експорт CSV','Export CSV'),()=>document.getElementById('export-observation').click()],[window.sarvexT('Експорт XLSX','Export XLSX'),()=>window.sarvexExportObservationXlsx?.()]]){
      const button=make('button','secondary',label);button.type='button';button.disabled=!window.sarvexCurrentObservationQuery?.();button.onclick=action;csv.append(button);
    }
    const createReport=make('button','secondary','Створити HTML-звіт точки');createReport.type='button';createReport.disabled=!window.sarvexCurrentObservationQuery?.();createReport.onclick=()=>window.sarvexCreateObservationReport?.();csv.append(createReport);panel.append(csv);
    const comparison=make('section','report-action');comparison.append(make('h2','', 'Звіт числового порівняння'),make('p','fine','Реальний JSON-звіт створюється для завершеного числового порівняння та містить його результати.'));
    const open=make('button','secondary','Перейти до контролю якості');open.type='button';open.onclick=()=>showScreen('comparison');comparison.append(open);panel.append(comparison);
    try{
      const response=await api('/api/jobs');const jobs=restrictJobsToProject(response.jobs||[]).filter(job=>job.kind==='comparison'&&job.state==='COMPLETED');
      if(jobs.length){const records=make('div','report-list');for(const job of jobs.slice(0,20)){
        const row=make('div','report-record');row.append(make('span','',`${job.label||job.id} · ${job.result?.comparison_report?.decision||'report доступний'}`));
        const button=make('button','quiet','Переглянути');button.type='button';button.onclick=()=>window.sarvexShowJob?.(job.id);row.append(button);records.append(row);
      }panel.append(records);}
    }catch(error){panel.append(make('p','message error',`Не вдалося прочитати звіти: ${error.message}`));}
  }
  async function renderAbout(){
    const panel=$('workflow-screen-panel');panel.append(make('p','hint','Локальний клієнт SARVEX InSAR Deformation Monitoring. Обчислення й файли залишаються на цьому комп’ютері.'));
    const facts=make('dl','about-facts');facts.append(make('dt','','Профіль'),make('dd','','Завантаження…'),make('dt','','Режим роботи'),make('dd','','Альфа-тестування'));panel.append(facts);
    const values=facts.querySelectorAll('dd');
    try{
      const data=await api('/api/capabilities');
      values[0].textContent=`${data.profile||'local_desktop'} · ${data.version||'версія невідома'}`;
      values[1].textContent=window.sarvexT('Альфа-тестування','Alpha testing');
      panel.append(make('p','fine',`Локальна черга: ${data.queue_status?.state||'невідомо'} · ASF assembly runtime: ${data.asf_stack_assembly?.runtime?.available?'доступний':data.asf_stack_assembly?.runtime?.reason||'не виявлений'}`));
    }catch(error){values[0].textContent=`Не вдалося прочитати capabilities: ${error.message}`;}
  }
  async function showScreen(screen){
    if(!state.project)return;
    if(STAGES.includes(screen)){await setStage(screen);return;}
    if(['result-map','analysis','comparison','artifacts','reports','logs','fusion'].includes(screen)){
      const pane={ 'result-map':'table',analysis:'table',comparison:'quality',artifacts:'artifacts',reports:'reports',logs:'log',fusion:'fusion'}[screen];
      await setStage('results');state.screen='results';setWorkflowNavActive('results');window.sarvexWorkspaceSetPane?.(pane);return;
    }
    state.screen=screen;setWorkflowNavActive(screen);$('asf-stack-panel').hidden=true;
    document.querySelector('.workspace').hidden=true;document.querySelector('.intro').hidden=true;
    const panel=$('workflow-screen-panel');panel.hidden=false;
    if(screen==='about'){showSpecialPanel('Про SARVEX','Версія, профіль і доступність компонентів із фактичного API.');await renderAbout();}
  }
  function renderResultsPane(pane){
    if(pane==='artifacts'){
      showSpecialPanel('Файли результату','Файли, перевірені метадані та походження запусків.','artifacts');
      void renderArtifacts();
    }else if(pane==='reports'){
      showSpecialPanel('Звіти й експорт','Доступні фактичні експорти та звіти поточного проекту.','reports');
      void renderReports();
    }else if(pane==='fusion'){
      showSpecialPanel('Комбінація геометрій LOS → E/U','Перегляд доступний; обчислення Fusion у цій збірці заблоковано.','fusion');
      $('workflow-screen-panel').append(make('div','capability-blocked','Цей Desktop build не надає інтегрованого backend endpoint і контракту результату для об’єднання ASC/DESC LOS у E/U. SARVEX не рахує й не показує синтетичний Fusion результат.'));
    }
  }
  window.addEventListener('sarvex-results-pane-change',event=>{
    if(!state.project||window.sarvexWorkspaceGetStage?.()!=='results')return;
    renderResultsPane(event.detail?.pane);
  });
  function resumeStage(payload) {
    const project=payload?.project||{},runs=Array.isArray(payload?.runs)?payload.runs:[];
    // The saved navigation position takes precedence over inferred job status.
    if(STAGES.includes(project.active_stage))return project.active_stage;
    if(runs.some(item=>['QUEUED','RUNNING','CANCELLING'].includes(item.state)))return 'processing';
    const ordered=[...runs].sort((a,b)=>(a.created_utc||'').localeCompare(b.created_utc||''));
    const latest=ordered[ordered.length-1];
    if(latest&&['FAILED','CANCELLED','INTERRUPTED'].includes(latest.state))return 'processing';
    const hasCompletedResult=runs.some(item=>item.state==='COMPLETED'&&(
      (Array.isArray(item.result?.products)&&item.result.products.length>0)
      ||Boolean(item.result?.comparison_report)));
    if(hasCompletedResult)return 'results';
    if(project.method||project.selected_stack
      ||(Array.isArray(project.selected_products)&&project.selected_products.length>0))return 'method';
    return 'data';
  }

  async function loadProject(projectId) {
    clearTimeout(state.saveTimer);
    if(state.project&&!(await flushSave())){
      projectNotice('Чернетку не вдалося зберегти. Залишився у поточному проекті; перевірте повідомлення та повторіть дію.',true);
      return;
    }
    const generation=++state.generation;
    try {
      const payload=await api(`/api/projects/${encodeURIComponent(projectId)}`);
      if(generation!==state.generation)return;
      state.restoring=true; resetProjectControls(); state.project=payload; window.sarvexActiveProjectId=payload.project.id;
      document.dispatchEvent(new Event('sarvex-project-context-changed'));
      window.sarvexSetProjectContext?.(payload.project.id,(payload.runs||[]).map(item=>item.id));
      $('project-home').hidden=true; document.querySelector('.app-shell').hidden=false; $('active-project-header').hidden=false;
      restoreConfiguration(loadDraftTabs(payload.project.configuration)); restoreSearch(payload.project);
      updateHeader();
      const stage=resumeStage(payload);
      state.restoring=false;
      await setStage(stage,stage!==payload.project.active_stage);
      projectNotice(''); appNotice('Проект відкрито. Жоден пошук, завантаження чи обчислення не було повторено.');
    } catch(error) {
      if(/moved or inaccessible|inaccessible|moved/i.test(error.message)){
        projectNotice('Проект переміщено або його диск недоступний. Його файли залишено без змін. Виберіть нову теку проекту.',true);
        await relinkProject();
      } else projectNotice(`Не вдалося відкрити проект: ${error.message}`,true);
    } finally { state.restoring=false; }
  }
  async function openProject(id) { await loadProject(id); }
  async function relinkProject() {
    if(!window.sarvexBrowseProject){projectNotice('Локальний вибір теки недоступний.',true);return;}
    try {
      await window.sarvexBrowseProject(async path=>{
        const payload=await api('/api/projects/open',{path});
        await loadProject(payload.project.id);
        await loadProjects();
      });
    } catch(error){projectNotice(error.message,true);}
  }
  function queueSave(updates) {
    if(!state.project||state.restoring)return;
    Object.assign(state.pending,updates);
    clearTimeout(state.saveTimer); state.saveTimer=setTimeout(flushSave,450);
  }
  async function flushSave() {
    if(state.savePromise){
      const saved=await state.savePromise;
      return Object.keys(state.pending).length&&state.project?flushSave():saved;
    }
    if(!state.project||!Object.keys(state.pending).length)return true;
    const projectId=state.project.project.id;
    state.saving=true;
    state.savePromise=(async()=>{
      while(Object.keys(state.pending).length&&state.project?.project?.id===projectId){
        const updates=state.pending; state.pending={};
        let payload;
        try { payload=await api(`/api/projects/${projectId}`,{revision:state.project.project.revision,updates},'PUT'); }
        catch(error){
          if(!/changed in another window/i.test(error.message)){
            state.pending={...updates,...state.pending};
            saveRetryDelay=Math.min(30000,Math.max(1000,saveRetryDelay*2));
            appNotice(error instanceof TypeError
              ?'Стан проекту ще не збережено. Локальний сервер не відповідає. Повторюємо спроби, поки вкладка відкрита.'
              :`Стан проекту не збережено: ${error.message}`,true);
            return false;
          }
          const fresh=await api(`/api/projects/${projectId}`); state.project.project.revision=fresh.project.revision;
          state.pending={...updates,...state.pending}; continue;
        }
        state.project=payload; updateHeader();
      }
      saveRetryDelay=200;return true;
    })();
    try { return await state.savePromise; }
    finally {
      state.saving=false;state.savePromise=null;
      if(Object.keys(state.pending).length&&state.project?.project?.id===projectId)setTimeout(flushSave,saveRetryDelay);
    }
  }
  function persistSearchDraft() {
    if(!state.project||state.restoring)return;
    const draft=searchDraft();
    const text=$('asf-stack-aoi').value.trim();
    let aoi=null;try{if(text)aoi=JSON.parse(text);}catch{aoi=text;}
    const pointValues=draft.control_points.map(line=>line.split(/[;,\s]+/).map(Number)).filter(point=>point.length===2&&point.every(Number.isFinite));
    queueSave({aoi, aoi_label:draft.aoi_label, search_request:{...draft,control_points:pointValues}, selected_products:selectedProducts(),
      map_markers:window.sarvexMapGetMarkers?.()||[],
      map_marker_identity:window.sarvexMapGetMarkerIdentity?.()||{ids:[],next_id:1}});
  }
  function persistConfiguration() {
    if(!state.project||state.restoring)return;
    const mode=currentMode();
    storeActiveDraft();
    queueSave({method:methodFromForm(),configuration:{...configurationSnapshot(),mode,draft_tabs:copyDraft(draftTabs)},display_mode:mode});
  }
  function searchDiscovered(query,response) {
    if(!state.project)return;
    const products=(response.products||[]).map(item=>({
      granule_id:item.granule_id,platform:item.platform,direction:item.direction,relative_orbit:item.relative_orbit,
      absolute_orbit:item.absolute_orbit,polarization:item.polarization,subswath:item.subswath,
      full_burst_id:item.full_burst_id,acquired_at:item.acquired_at,processing_date:item.processing_date,footprint:item.footprint,
      target_coverage_fraction:item.target_coverage_fraction,processing_coverage_fraction:item.processing_coverage_fraction
    }));
    const summary=response.summary||{};
    const discovery={created_utc:new Date().toISOString(),summary:{provider:summary.provider,product_count:summary.product_count,
      catalogue_complete:summary.catalogue_complete,metadata_valid:summary.metadata_valid,rejected_count:summary.rejected_count,metadata_issues:summary.metadata_issues,
      warnings:summary.warnings,stacks:summary.stacks,plan_status:summary.plan_status},products};
    const currentQuery={...searchDraft(),...query};
    const aoi=query.aoi||null;
    state.project.project.discovery=discovery;
    state.project.project.selected_products=products;
    const selectedIndex=Number($('asf-stack-index').value), selectedStack=summary.stacks?.[selectedIndex];
    state.project.project.selected_stack=selectedStack?{stack_index:selectedIndex,stack_key:selectedStack.stack_key,
      platform:selectedStack.platform,direction:selectedStack.direction,relative_orbit:selectedStack.relative_orbit,
      subswath:selectedStack.subswath,polarization:selectedStack.polarization}:null;
    const selectedBurstIds=window.sarvexMapGetCheckedProducts?.()||[];
    state.project.project.selected_burst_ids=selectedBurstIds;
    queueSave({aoi,aoi_label:$('map-aoi-label').value,search_request:currentQuery,discovery,selected_products:products,selected_burst_ids:selectedBurstIds,selected_stack:state.project.project.selected_stack});
    $('asf-stack-select').disabled=false;
  }
  function persistSelection() {
    if(!state.project||state.restoring)return;
    const index=Number($('asf-stack-index').value);
    const discovery=state.project.project.discovery;
    const stack=Number.isInteger(index)?discovery?.summary?.stacks?.[index]:null;
    queueSave({selected_stack:stack?{stack_index:index,stack_key:stack.stack_key,platform:stack.platform,direction:stack.direction,
      relative_orbit:stack.relative_orbit,subswath:stack.subswath,polarization:stack.polarization}:null});
  }

  window.sarvexProjectDiscovery=searchDiscovered;
  window.sarvexProjectCheckedProductsChanged=ids=>{
    if(!state.project||state.restoring)return;
    state.project.project.selected_burst_ids=ids;
    queueSave({selected_burst_ids:ids});
  };
  window.sarvexProjectSearchDraftChanged=persistSearchDraft;
  window.sarvexProjectSelectionChanged=persistSelection;
  window.sarvexProjectConfigurationChanged=persistConfiguration;
  window.sarvexProjectMapViewChanged=view=>queueSave({map_view:view});
  window.sarvexFlushProjectSave=flushSave;
  window.sarvexGetProjectCart=()=>state.project?.project?.asf_cart;
  window.sarvexSaveProjectCart=async (projectId,cart)=>{
    if(!projectId||state.project?.project?.id!==projectId||state.restoring)return false;
    queueSave({asf_cart:cart});
    return flushSave();
  };
  window.sarvexReloadRunHistory=async (id)=>{
    const fresh=await api('/api/projects/'+id);
    if(state.project?.project?.id!==id || fresh.project.revision<state.project.project.revision)return;
    state.project=fresh;
    updateHeader();
    window.sarvexSetProjectContext?.(id,(fresh.runs||[]).map(run=>run.id));
  };
  window.sarvexGetProjectRevision=()=>state.project?.project?.revision;

  const errorText=error=>error?.message||'Невідома помилка';
  function persistenceChoice(name) { return document.querySelector(`input[name="${name}"]:checked`)?.value||'session'; }
  async function loadCredentialSettings() {
    try {
      const data=await api('/api/settings/credentials');
      const earth=data.earthdata||{};
      const protectedAvailable=Boolean(earth.protected_store_available);
      $('earthdata-computer-storage').disabled=!protectedAvailable;
      $('earthdata-status').textContent=earth.login?.configured
        ? (earth.login.session_only?window.sarvexT('Earthdata Login підключено на поточний сеанс.','Earthdata Login is connected for this session.'):window.sarvexT('Earthdata Login підключено через Windows Credential Manager.','Earthdata Login is connected through Windows Credential Manager.'))
        :earth.configured
        ? (earth.session_only?window.sarvexT('Токен збережено лише до завершення цього сеансу.','Token is stored for this session only.'):earth.session_override?window.sarvexT('Діє токен цього сеансу; також є захищений токен Windows.','This session token is active; a protected Windows token is also stored.'):window.sarvexT('Токен є у Windows Credential Manager.','Token is stored in Windows Credential Manager.'))
        : window.sarvexT('Облікові дані не налаштовані','Credentials are not configured');
      const asfStatus=earth.asf_session_status||'NOT_CHECKED';
      const asfStatusText=asfStatus==='ASF_SESSION_ESTABLISHED'
        ?window.sarvexT('ASF-сесію підтверджено; burst не завантажувався.','ASF session verified; no burst was downloaded.')
        :asfStatus==='ASF_UNAVAILABLE'
          ?window.sarvexT('ASF тимчасово недоступний; перевірку токена не завершено.','ASF is temporarily unavailable; token verification did not complete.')
          :asfStatus==='ASF_SESSION_NOT_ESTABLISHED'
            ?window.sarvexT('ASF не встановив сесію з цим токеном. Перевірте його чинність і доступ.','ASF could not establish a session with this token. Check its validity and access.')
            :window.sarvexT('ASF-сесію ще не перевірено.','ASF session has not been checked.');
      const assembler=data.asf_components?.assembler||{};
      const singleBurst=data.asf_components?.single_burst_safe||{};
      const singleBurstText=singleBurst.available
        ?window.sarvexT('Валідація одного burst SAFE доступна; це не складання повного стека.','Single-burst SAFE validation is available; this does not assemble a full stack.')
        :`${window.sarvexT('Валідація одного burst SAFE недоступна.','Single-burst SAFE validation is unavailable.')}${singleBurst.reason?` ${singleBurst.reason}`:''}`;
      const runtimeText=assembler.available
        ?window.sarvexT('Завантажувач ASF вбудовано; runtime складання SAFE доступний.','ASF downloader is bundled; SAFE assembly runtime is available.')
        :`${window.sarvexT('Завантажувач ASF вбудовано; runtime складання SAFE недоступний.','ASF downloader is bundled; SAFE assembly runtime is unavailable.')}${assembler.reason?` ${assembler.reason}`:''}`;
      const checked=[];
      if(earth.last_successful_check_utc)checked.push(`${window.sarvexT('Перевірка токена для ASF','ASF token check')}: ${dateLabel(earth.last_successful_check_utc)}`);
      if(earth.last_successful_asf_session_check_utc)checked.push(`${window.sarvexT('Останню успішну ASF-сесію перевірено','Last successful ASF session check')}: ${dateLabel(earth.last_successful_asf_session_check_utc)}`);
      checked.push(asfStatusText, singleBurstText, runtimeText);
      $('earthdata-checked-at').textContent=checked.join('\n');
      const oauth=data.browser_oauth||{};
      const oauthReason=oauth.reason==='Earthdata application client registration and redirect URI are not configured in this build.'
        ? window.sarvexT('У цій збірці не налаштовано реєстрацію застосунку Earthdata та redirect URI.','Earthdata application client registration and redirect URI are not configured in this build.')
        : oauth.reason||window.sarvexT('Вхід через браузер ще не налаштований.','Browser sign-in is not configured yet.');
      $('browser-login-status').textContent=oauth.available?window.sarvexT('Вхід через браузер доступний.','Browser sign-in is available.'):oauthReason;
      window.sarvexMapRefreshBasemap?.();
    } catch(error) {
      $('earthdata-status').textContent=`${window.sarvexT('Не вдалося прочитати стан облікових даних','Could not read credential status')}: ${errorText(error)}`;
    }
  }
  const showSecret=(input,button)=>{const visible=input.type==='password';input.type=visible?'text':'password';button.textContent=window.sarvexT(visible?'Сховати':'Показати');};
  $('earthdata-login').onclick=async()=>{
    const username=$('earthdata-username').value,password=$('earthdata-password').value;
    if(!username||!password){$('earthdata-status').textContent=window.sarvexT('Введіть логін і пароль Earthdata.','Enter your Earthdata username and password.');return;}
    const button=$('earthdata-login');button.disabled=true;
    try {
      await api('/api/settings/earthdata/login',{username,password,persistence:persistenceChoice('earthdata-persistence')});
      $('earthdata-password').value='';await loadCredentialSettings();
    } catch(error){$('earthdata-status').textContent=`${window.sarvexT('Не вдалося увійти через Earthdata','Earthdata sign-in failed')}: ${errorText(error)}`;}
    finally {button.disabled=false;}
  };
  $('earthdata-show').onclick=()=>showSecret($('earthdata-token'),$('earthdata-show'));
  $('earthdata-test').onclick=async()=>{
    const token=$('earthdata-token').value;
    if(!token){$('earthdata-status').textContent=window.sarvexT('Введіть токен для перевірки.','Enter a token to test.');return;}
    $('earthdata-test').disabled=true;
    try {
      const result=await api('/api/settings/earthdata/test',{token}),session=result.asf_session||{};
      const sessionText=result.status==='EARTHDATA_TOKEN_VALID'
        ?window.sarvexT('ASF прийняв Bearer-токен і створив сесію без завантаження burst.','ASF accepted the Bearer token and established a session without downloading a burst.')
        :result.status==='CHECK_UNAVAILABLE'
          ?window.sarvexT('Не вдалося зв’язатися з ASF; чинність токена не визначена.','Could not reach ASF; token validity is undetermined.')
          :window.sarvexT('ASF не прийняв токен або не зміг створити сесію.','ASF did not accept the token or could not establish a session.');
      $('earthdata-checked-at').textContent=`${window.sarvexT('Перевірка токена для ASF','ASF token check')}: ${dateLabel(new Date().toISOString())}. ${sessionText}${session.reason_code?` (${session.reason_code}${session.http_status?` · HTTP ${session.http_status}`:''})`:''}`;
    }
    catch(error){$('earthdata-checked-at').textContent=`${window.sarvexT('Перевірка не пройшла','Check failed')}: ${errorText(error)}`;}
    finally {$('earthdata-test').disabled=false;}
  };
  $('earthdata-connect').onclick=async()=>{
    const token=$('earthdata-token').value;
    if(!token){$('earthdata-status').textContent=window.sarvexT('Введіть токен для підключення.','Enter a token to connect.');return;}
    const button=$('earthdata-connect');button.disabled=true;
    try {const result=await api('/api/settings/earthdata/connect',{token,persistence:persistenceChoice('earthdata-persistence')});$('earthdata-token').value='';$('earthdata-status').textContent=`${window.sarvexT('Токен підключено.','Token connected.')}${result.warning?` ${result.warning}`:''}`;await loadCredentialSettings();}
    catch(error){$('earthdata-status').textContent=`${window.sarvexT('Не вдалося підключити токен','Could not connect token')}: ${errorText(error)}`;}
    finally {button.disabled=false;}
  };
  $('earthdata-disconnect').onclick=async()=>{
    try {await api('/api/settings/earthdata/disconnect',{});$('earthdata-token').value='';$('earthdata-password').value='';$('earthdata-username').value='';await loadCredentialSettings();}
    catch(error){$('earthdata-status').textContent=`${window.sarvexT('Не вдалося від’єднати','Could not disconnect')}: ${errorText(error)}`;}
  };
  $('browser-login-info').onclick=loadCredentialSettings;

  $('create-project-open').onclick=()=>{$('create-project-dialog').showModal();};
  $('create-project-close').onclick=()=>$('create-project-dialog').close();
  $('choose-project-parent').onclick=()=>window.sarvexBrowseDirectory?.(path=>{$('new-project-parent').value=path;});
  $('create-project-submit').onclick=async()=>{
    const name=$('new-project-name').value.trim(), parent_directory=$('new-project-parent').value.trim();
    if(!name||!parent_directory){projectNotice('Вкажіть назву проекту й теку збереження.',true);return;}
    const button=$('create-project-submit');button.disabled=true;
    try {const payload=await api('/api/projects',{name,parent_directory});$('create-project-dialog').close();await loadProject(payload.project.id);await loadProjects();}
    catch(error){projectNotice(`Не вдалося створити проект: ${error.message}`,true);}
    finally{button.disabled=false;}
  };
  $('open-project-browse').onclick=relinkProject;
  $('project-list-nav').onclick=event=>{event.preventDefault();showHome();};
  $('back-to-projects').onclick=showHome;
  for(const button of document.querySelectorAll('[data-workflow-screen]'))button.addEventListener('click',()=>showScreen(button.dataset.workflowScreen));
  for(const id of ['asf-stack-aoi','asf-stack-points','asf-stack-start','asf-stack-end','asf-stack-direction','asf-stack-polarization','asf-stack-relative-orbit','asf-desc-orbit','asf-stack-max-products','map-aoi-label']){
    const el=$(id); if(el){el.addEventListener('input',persistSearchDraft);el.addEventListener('change',persistSearchDraft);}
  }
  for(const el of document.querySelectorAll('.asf-platform,.asf-subswath'))el.addEventListener('change',persistSearchDraft);
  for(const el of document.querySelectorAll('#job-form input,#job-form select,#job-form textarea')){
    if(el.id==='specification')continue;
    el.addEventListener('input',persistConfiguration);el.addEventListener('change',persistConfiguration);
  }
  $('specification-details').addEventListener('toggle',persistConfiguration);
  $('kind').addEventListener('change',persistConfiguration);
  $('source-settings-dialog').addEventListener('close',()=>{
    $('earthdata-token').value='';
    $('earthdata-token').type='password';
    $('earthdata-show').textContent=window.sarvexT('Показати');
    loadProjects();
  });
  const openSettings=async()=>{await loadCredentialSettings();$('source-settings-dialog').showModal();};
  window.sarvexOpenSettings=openSettings;
  $('settings-open').onclick=openSettings;
  $('settings-sidebar-open').onclick=openSettings;
  $('settings-topbar-open').onclick=openSettings;
  $('settings-close').onclick=()=>$('source-settings-dialog').close();

  async function showHome() {
    clearTimeout(state.saveTimer);
    if(state.project&&!(await flushSave())){
      projectNotice('Чернетку не вдалося зберегти. Залишився у поточному проекті; перевірте повідомлення та повторіть дію.',true);
      return;
    }
    ++state.generation;
    state.project=null;state.pending={};window.sarvexActiveProjectId=null;window.sarvexActiveProjectName='';window.sarvexSetProjectContext?.(null,[]);window.sarvexWorkspaceSetProject?.(null);
    document.dispatchEvent(new Event('sarvex-project-context-changed'));
    $('active-project-header').hidden=true;document.querySelector('.app-shell').hidden=true;$('project-home').hidden=false;
    loadProjects();
  }
  async function init() { await loadProjects(); }
  init();
})();

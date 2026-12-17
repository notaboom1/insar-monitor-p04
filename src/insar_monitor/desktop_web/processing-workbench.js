/* Processing workspace. Draft controls share the method form's actual values. */
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const tr = (uk, en) => window.sarvexT?.(uk, en) ?? uk;
  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (text, action, cls) => {
    const node = el('button', text, cls || 'secondary');
    node.type = 'button'; node.onclick = action; return node;
  };
  const names = {
    prepare:['Підготовка завдання','Prepare job'], orbits:['Підготовка орбіт','Prepare orbits'],
    safe:['Підготовка даних SAFE','Prepare SAFE data'], reference:['Геометрія опорного знімка','Reference image geometry'],
    coreg:['Суміщення знімків','Coregistration'], sar_products:['Підготовка радіолокаційних продуктів','Prepare radar products'],
    stack_verify:['Перевірка підготовленого стеку','Verify prepared stack'],
    input:['Перевірка вхідних даних','Check input data'], select:['Відбір стійких розсіювачів','Select persistent scatterers'],
    unwrap:['Розгортання фази','Phase unwrapping'], estimate:['Оцінювання часового ряду PS','Estimate PS time series'],
    write:['Запис продуктів PS','Write PS products'], solve:['Обробка вибраним методом','Run selected method'],
    invert:['Інверсія мережі SBAS','Invert SBAS network'], verify:['Перевірка результатів','Verify results'],
    scene:['Підготовка зведеного стеку','Prepare geographic stack'], publish:['Підготовка результату','Publish result'],
    transfer:['Отримання даних ASF','Retrieve ASF data'], compare:['Порівняння результатів','Compare results']
  };
  const states = {
    done:['✓','Виконано','Completed'], active:['▶','Виконується','Running'],
    pending:['○','Очікує','Pending'], failed:['!','Помилка','Failed'],
    blocked:['⊘','Заблоковано','Blocked'], stopped:['■','Зупинено','Stopped']
  };
  const jobStates = {QUEUED:['У черзі','Queued'],RUNNING:['Виконується','Running'],
    CANCELLING:['Зупиняється','Cancelling'],COMPLETED:['Завершено','Completed'],
    FAILED:['Помилка','Failed'],CANCELLED:['Скасовано','Cancelled'],INTERRUPTED:['Перервано','Interrupted']};
  const operations = {
    INVERTING:['Інверсія мережі','Network inversion'], VALIDATING_INPUT:['Перевірка входу','Input validation'],
    VERIFYING_OUTPUT:['Перевірка продуктів','Output verification'], common_reference:['Геометрія опорного знімка','Reference geometry'],
    coregister_acquisition:['Суміщення знімків','Coregistration'], stack_interferogram:['Формування інтерферограми','Form interferogram'],
    temporal_closure:['Перевірка часової замкненості','Temporal closure'], hdf5_export:['Експорт HDF5','HDF5 export'],
    ps_amplitude_dispersion:['Обчислення дисперсії амплітуди','Amplitude dispersion'],
    selection_start:['Відбір точок','Point selection'], unwrap_start:['Розгортання фази','Phase unwrapping'],
    estimation_start:['Оцінювання','Estimation'], output_start:['Запис продуктів','Writing products']
  };
  const checks = {
    PRODUCT_RECEIPT_HASHED:['Запис запуску та файл продукту мають збережені контрольні суми.','Run receipt and product hashes recorded.'],
    STACK_BURSTS_MATCH:['Набір burst відповідає конфігурації стеку.','Burst set matches the stack configuration.'],
    INPUTS_UNCHANGED:['Вхідні файли залишилися незмінними.','Input files remained unchanged.']
  };
  const fields = {
    kind:['Метод і вхідні дані','','Визначає рушій та тип вхідного стеку.'],
    input:['Вхідний файл','','Локальний стек для обробки.'],
    format:['Формат стеку','','Визначає спосіб читання вхідного файлу.'],
    'ref-y':['Опорний рядок','пікселі','Рядок опорного пікселя.'],
    'ref-x':['Опорний стовпець','пікселі','Стовпець опорного пікселя.'],
    'ref-epoch':['Опорна епоха','','Дата початкового відліку зміщень.'],
    'ref-point':['ID опорної точки','','Ідентифікатор точки відліку PS.'],
    'component-policy':['Правило компонентів','','Визначає допустимі зв’язки з опорним пікселем.'],
    dem:['Модель рельєфу','','Локальна модель з еліпсоїдальними висотами.'],
    bursts:['Параметри burst','','Конфігурація вибраних burst у форматі JSON.'],
    'esd-prior':['Апріорні дані ESD','','Локальна конфігурація апріорних інтервалів ESD.'],
    uncertainty:['Модель невизначеності','','Визначає доступний спосіб оцінювання невизначеності.'],
    coherence:['Мінімальна когерентність','0–1','Відбір придатних спостережень за когерентністю.'],
    'mask-policy':['Правило маски','','Визначає, як трактувати придатність вхідних значень.'],
    corrections:['Файли поправок','','Локальні файли поправок для цього стеку.'],
    'tile-memory':['Пам’ять для блоку','MiB','Обмежує пам’ять інверсії для одного блоку.'],
    timeout:['Час виконання','хв','Граничний час обробки.'],
    'ps-mode':['Режим обробки PS','','Звичайна або просторова обробка тайлами.'],
    'tile-size':['Розмір тайла','м','Розмір просторового тайла.'],
    'tile-halo':['Перекриття тайлів','м','Ширина області перекриття.'],
    'tile-points':['Максимум точок у тайлі','точки','Обмежує кількість точок на тайл.'],
    'merge-memory':['Ліміт пам’яті злиття','MiB','Обмежує пам’ять злиття тайлів.'],
    'auto-precise-orbits':['Автоматично отримати точні орбіти','','Дозволяє отримати відсутні файли POEORB.'],
    'reference-date':['Опорний знімок','РРРРММДД','Дата знімка, до якого суміщуються інші.'],
    swath:['Підсмуга','','Вибір підсмуги Sentinel-1.'],
    'safe-polarization':['Поляризація','','Канал поляризації вхідних знімків.'],
    coregistration:['Метод суміщення','','Геометричне суміщення або уточнення ESD.'],
    'esd-residual-tolerance':['Допуск залишку ESD','пікселі','Має бути меншим за половину ширини кожного апріорного інтервалу.'],
    'sbas-connections':['Хронологічні зв’язки SBAS','зв’язки','Кількість сусідніх епох для побудови мережі.']
  };
  let selected = 'draft', draft = null, config = null, configId = null, planKey = '', timer, serial = 0;
  let validation = null, revision = 0, busy = false, lastRender = '', message = '', open = new Set(), projectId;
  let logOpen = false, logText = '', logRequest = 0;
  let awaitInitialJob = false;
  const root = el('div', undefined, 'processing-workbench');
  root.id = 'processing-workbench';
  root.hidden = true;
  const heading = byId('jobs-panel')?.querySelector('.panel-heading');
  const headingStep = heading?.querySelector('.step'), headingTitle = heading?.querySelector('h2');
  const initialHeading = [headingStep?.textContent, headingTitle?.textContent];
  const queue = el('aside', undefined, 'processing-queue');
  const main = el('section', undefined, 'processing-main');
  root.append(queue, main);
  byId('jobs')?.before(root);
  const active = () => window.sarvexWorkspaceGetStage?.() === 'processing';
  const jobs = () => window.sarvexProcessing?.getJobs() || [];
  const current = () => jobs().find(j => j.id === selected);
  const method = kind => kind?.includes('ps') && !kind.includes('sbas') ? 'PS-InSAR' :
    kind?.includes('sbas') ? 'SBAS' : kind || '—';
  const stepName = id => {
    const [base, burst] = id.split(':');
    const pair = names[base] || [base, base];
    return tr(...pair) + (burst !== undefined ? ' · burst ' + burst : '');
  };
  const pct = n => Math.round(n * 100);
  function bar(value, label) {
    const p = el('progress'); p.max = 1;
    if (typeof value === 'number' && Number.isFinite(value)) p.value = Math.max(0, Math.min(1, value));
    p.setAttribute('aria-label', label); return p;
  }
  function elapsed(job) {
    if (!job?.started_utc) return '—';
    const start = Date.parse(job.started_utc), end = job.finished_utc ? Date.parse(job.finished_utc) : Date.now();
    if (!Number.isFinite(start) || !Number.isFinite(end)) return '—';
    const seconds = Math.max(0, Math.floor((end-start)/1000));
    return [Math.floor(seconds/3600), Math.floor(seconds/60)%60, seconds%60].map(n=>String(n).padStart(2,'0')).join(':');
  }
  function fieldIds(id, kind) {
    const safe = kind?.startsWith('safe_'), ps = method(kind) === 'PS-InSAR';
    if (kind?.startsWith('scene_') && id !== 'prepare') return [];
    if (safe && ['input','solve','invert','verify'].includes(id.split(':')[0])) {
      return selected === 'draft' && byId('display-mode-advanced')?.getAttribute('aria-pressed') !== 'true'
        ? [] : ['bursts'];
    }
    const map = {
      prepare:['kind','timeout'], orbits:['auto-precise-orbits'], safe:['swath','safe-polarization','dem','bursts'],
      reference:['reference-date'], coreg:['coregistration','esd-residual-tolerance','esd-prior'],
      sar_products:ps?[]:['sbas-connections'], stack_verify:[],
      input:ps?['input','ref-point']:['input','format','ref-y','ref-x','ref-epoch','uncertainty','component-policy','coherence'],
      select:['ref-point','ps-mode'], unwrap:[], estimate:['ps-mode'], write:[],
      solve:ps?['ps-mode','tile-size','tile-halo','tile-points','merge-memory']:
        ['sbas-connections','coherence','uncertainty','mask-policy','corrections','tile-memory'],
      invert:['coherence','uncertainty','mask-policy','corrections','tile-memory'],
      verify:[], scene:[], publish:[]
    };
    return (map[id.split(':')[0]] || []).filter(key => {
      if (safe && key === 'input') return false;
      if (!safe && key === 'sbas-connections') return false;
      if (selected === 'draft' && ['tile-size','tile-halo','tile-points','merge-memory'].includes(key) && byId('ps-mode')?.value !== 'tiled') return false;
      if (selected === 'draft' && byId('display-mode-advanced')?.getAttribute('aria-pressed') !== 'true' &&
          ['mask-policy','corrections','tile-memory','ps-mode','tile-size','tile-halo','tile-points','merge-memory','esd-prior'].includes(key)) return false;
      if (key === 'esd-residual-tolerance' && byId('coregistration')?.value !== 'esd' && selected === 'draft') return false;
      return !!byId(key);
    });
  }
  function draftField(key) {
    const source = byId(key), meta = fields[key];
    if (!source || !meta) return null;
    const box = el('label', undefined, 'processing-field');
    const name = tr(meta[0], key === 'kind' ? 'Method and inputs' : meta[0]);
    box.append(el('span', name + (meta[1] ? ' · ' + meta[1] : '')));
    const control = source.cloneNode(true);
    control.removeAttribute('id'); control.removeAttribute('name'); control.removeAttribute('required');
    control.dataset.field = key; control.value = source.value; control.checked = source.checked;
    const range = source.min && source.max ? tr('Діапазон ', 'Range ') + source.min + '–' + source.max :
      source.min ? tr('Мінімум ', 'Minimum ') + source.min : '';
    const changed = () => {
      if (source.type === 'checkbox') source.checked = control.checked; else source.value = control.value;
      source.dispatchEvent(new Event('input', {bubbles:true}));
      source.dispatchEvent(new Event('change', {bubbles:true}));
    };
    control.addEventListener('change', changed);
    if (source.type !== 'checkbox' && source.tagName !== 'SELECT')
      control.addEventListener('input', () => { source.value = control.value; source.dispatchEvent(new Event('input',{bubbles:true})); });
    const origin = window.sarvexProcessing.fieldOrigin?.(key) || tr('Значення форми','Form value');
    box.append(control, el('small', [meta[2], range, origin].filter(Boolean).join(' · ')));
    if (['input','dem'].includes(key)) box.append(button(tr('Вибрати файл','Browse file'),()=>
      window.sarvexBrowseFile?.(path=>{control.value=path;changed();})));
    return box;
  }
  function frozenValue(key, spec, stepId) {
    const p = spec.parameters || {}, pair = spec.pair_config || {}, tile = spec.ps_execution?.tile_config || {};
    const direct = {kind:spec.kind,input:spec.input,format:spec.input_format,'reference-date':spec.reference_date,
      'ref-y':p.reference_pixel?.[0],'ref-x':p.reference_pixel?.[1],'ref-epoch':p.reference_epoch,
      'ref-point':p.reference_point_id,uncertainty:p.uncertainty_mode,coherence:p.coherence_min,
      'component-policy':p.component_policy,'tile-memory':p.max_tile_bytes ? p.max_tile_bytes/1048576 : undefined,
      corrections:p.correction_files,'ps-mode':spec.ps_execution?.mode,'tile-size':tile.tile_size_m,
      'tile-halo':tile.halo_m,'tile-points':tile.max_tile_points,'merge-memory':tile.max_merge_memory_mb,
      'auto-precise-orbits':spec.auto_fetch_precise_orbits,swath:pair.swath,'safe-polarization':pair.polarization,
      coregistration:pair.coregistration,'esd-residual-tolerance':pair.esd_residual_tolerance_pixels,
      'esd-prior':pair.esd_prior,'sbas-connections':spec.connections,dem:spec.dem,
      bursts:stepId.includes(':') ? spec.bursts?.[stepId.split(':')[1]] : spec.bursts,
      timeout:spec.timeout_seconds ? spec.timeout_seconds/60 : undefined};
    return direct[key] ?? (spec.parameters || {})[key.replaceAll('-','_')] ??
      (spec.pair_config || {})[key.replaceAll('-','_')] ?? (spec.ps_execution || {})[key.replaceAll('-','_')];
  }
  // These paths are accepted by PipelineConfig and NativeSBASConfig. Overrides
  // are written into the same specification used by the method form.
  const detailed = {
    ps: {
      select: [
        ['selection.amplitude_dispersion_max','Максимальна дисперсія амплітуди','безрозмірна'],
        ['selection.coherence_min','Мінімальна часова когерентність','0–1'],
        ['selection.min_observations','Мінімум спостережень','спостереження','int'],
        ['selection.fdr','Частка хибних відкриттів','0–1'],
        ['selection.spatial_radius_m','Радіус сусідства','м']
      ],
      unwrap: [['unwrap.max_iterations','Максимум ітерацій','ітерації','int'],
        ['unwrap.closure_tolerance_rad','Допуск замикання','рад'],
        ['unwrap.solver_tolerance','Допуск розв’язувача','безрозмірний'],
        ['network_neighbors','Сусідів у мережі','точки','int'],
        ['max_edge_length_m','Гранична довжина ребра','м']],
      estimate: [['estimation.estimate_dem','Оцінювати похибку висоти','','bool'],
        ['estimation.annual_motion','Річна складова руху','','bool'],
        ['estimation.robust_iterations','Ітерації робастного оцінювання','ітерації','int'],
        ['estimation.max_condition_number','Граничне число обумовленості','безрозмірне'],
        ['estimation.aps_enabled','Оцінювати атмосферну складову','','bool']],
      solve: [['network_neighbors','Сусідів у мережі','точки','int'],
        ['max_edge_length_m','Гранична довжина ребра','м'],
        ['max_working_memory_mb','Ліміт робочої пам’яті','MiB','int']]
    },
    sbas: {
      invert: [['max_condition','Граничне число обумовленості','безрозмірне'],
        ['tile_rows','Рядків у блоці','пікселі','int'],['tile_columns','Стовпців у блоці','пікселі','int'],
        ['solver_max_iterations','Ліміт ітерацій розв’язувача','ітерації','int'],
        ['max_solver_bytes','Ліміт пам’яті розв’язувача','байти','int'],
        ['store_residuals','Зберігати залишки','','bool'],['store_covariance','Зберігати коваріацію','','bool'],
        ['max_covariance_solves','Ліміт розрахунків коваріації','розрахунки','int']]
    }
  };
  function detailedSettings(box, id, kind, job) {
    const entries = detailed[kind]?.[id.split(':')[0]];
    if (!entries || byId('display-mode-advanced')?.getAttribute('aria-pressed') !== 'true') return;
    const jsonMode = byId('use-json')?.checked;
    const read = () => job ? configId === job.id && config?.specification : JSON.parse(byId('specification').value || '{}');
    if (!job && !jsonMode) {
      box.append(button(tr('Відкрити детальні параметри','Open detailed parameters'),()=>{
        try {
          const spec = window.buildSpec();
          byId('specification').value = JSON.stringify(spec,null,2);
          byId('use-json').checked = true;
          byId('use-json').dispatchEvent(new Event('change',{bubbles:true}));
        } catch (error) { message = error.message; lastRender = ''; render(); }
      }));
      box.append(el('small',tr('Буде використано JSON із поточної форми.','Uses JSON generated from the current form.')));
      return;
    }
    let spec;
    try { spec = read(); } catch { box.append(el('p',tr('Перевірте синтаксис JSON у формі методу.','Check JSON syntax in the method form.'))); return; }
    if (!spec) return;
    box.append(el('strong',tr('Детальні параметри','Detailed parameters')));
    for (const [path, label, unit, type] of entries) {
      const parts = ['parameters', ...path.split('.')];
      const value = parts.reduce((obj,key)=>obj?.[key],spec);
      const row = el('label',undefined,'processing-field');
      row.append(el('span',tr(label,path)+(unit?' · '+unit:'')));
      if (job) { row.append(el('small',value == null ? tr('Типове значення рушія','Engine default') : String(value))); box.append(row); continue; }
      const control = el(type === 'bool' ? 'select' : 'input');
      control.dataset.field = path;
      if (type === 'bool') {
        for (const [v,t] of [['',tr('Типове значення рушія','Engine default')],['true',tr('Так','Yes')],['false',tr('Ні','No')]]) {
          const option = el('option',t); option.value = v; control.append(option);
        }
      } else { control.type = 'number'; control.step = type === 'int' ? '1' : 'any'; control.placeholder = tr('Типове значення рушія','Engine default'); }
      control.value = value == null ? '' : String(value);
      control.addEventListener('change',()=>{
        if (!control.reportValidity()) return;
        try {
          const latest = read(); let target = latest;
          for (const key of parts.slice(0,-1)) target = target[key] ??= {};
          const key = parts.at(-1), raw = control.value;
          if (raw === '') delete target[key];
          else target[key] = type === 'bool' ? raw === 'true' : Number(raw);
          byId('specification').value = JSON.stringify(latest,null,2);
          byId('specification').dispatchEvent(new Event('input',{bubbles:true}));
        } catch (error) { message = error.message; lastRender = ''; }
      });
      row.append(control); box.append(row);
    }
  }
  function settings(id, kind, job) {
    const box = el('div', undefined, 'processing-settings');
    const keys = !job && byId('use-json')?.checked ? [] : fieldIds(id, kind);
    if (!keys.length && !(detailed[kind]?.[id.split(':')[0]] && !job))
      box.append(el('p', tr('Окремих параметрів форми немає.','No separate form parameters.'),'hint'));
    for (const key of keys) {
      if (!job) { const field = draftField(key); if (field) box.append(field); }
      else {
        const value = configId === job.id && config?.specification ? frozenValue(key,config.specification,id) : undefined;
        const parameter = window.sarvexProcessing.parameterKey?.(key);
        const decision = configId === job.id && config?.decision_provenance?.entries?.find(e=>e.parameter===parameter);
        const origin = decision?.source === 'accepted_recommendation' ? tr('Застосовано підказку','Applied guidance') :
          ['manual_override','manual_input'].includes(decision?.source) ? tr('Задано користувачем','User input') :
          decision?.source === 'advanced_json' ? 'JSON' : tr('Джерело не зафіксовано','Source not recorded');
        box.append(el('p', fields[key][0] + ' · ' + (value === undefined ? tr('Див. зафіксовану конфігурацію','See saved configuration') : JSON.stringify(value))));
        if (value !== undefined) box.append(el('small',origin));
      }
    }
    detailedSettings(box,id,kind,job);
    if (!job && box.children.length && draft?.steps) {
      const index = draft.steps.findIndex(step=>step.id === id);
      const following = index >= 0 ? draft.steps.slice(index+1).map(step=>stepName(step.id)) : [];
      if (following.length && (keys.length || detailed[kind]?.[id.split(':')[0]]))
        box.append(el('small',tr('Після зміни повторюються залежні етапи · ','Dependent stages to repeat after a change · ')+following.join(' → ')));
    }
    return box;
  }
  function select(id) {
    awaitInitialJob = false;
    selected = id; open = new Set(); validation = null; message = ''; config = null; configId = null; serial++;
    logOpen = false; logText = ''; logRequest++;
    lastRender = ''; render();
    if (id !== 'draft' && ['ps','sbas','safe_ps','safe_sbas','scene_ps','scene_sbas'].includes(current()?.kind)) loadConfig(id);
  }
  async function loadConfig(id) {
    const request = ++serial;
    try {
      const data = await api('/api/jobs/' + encodeURIComponent(id) + '/configuration');
      if (request !== serial || selected !== id) return;
      config = data; configId = id; lastRender = ''; render();
    } catch (error) {
      if (request === serial && selected === id) { configId = id; message = error.message; lastRender = ''; render(); }
    }
  }
  async function action(fn) {
    if (busy) return;
    busy = true; message = '';
    try { await fn(); } catch (error) { message = error.message; }
    finally { busy = false; lastRender = ''; render(); }
  }
  async function readLog(id) {
    const request = ++logRequest;
    try {
      const result = await api('/api/jobs/' + encodeURIComponent(id) + '/log');
      if (request === logRequest && selected === id) logText = result.text || tr('Повідомлень поки немає.','No messages yet.');
    } catch (error) {
      if (request === logRequest && selected === id) logText = error.message;
    }
    lastRender = ''; render();
  }
  function draftSummary(kind) {
    if (byId('use-json')?.checked) return tr('Дані й параметри задано в JSON.','Data and settings are supplied in JSON.');
    if (kind?.startsWith('safe_')) return tr('Знімків SAFE · ','SAFE acquisitions · ')+(window.sarvexGetAcquisitions?.().length || 0);
    const input = byId('input')?.value.trim();
    const ref = kind === 'ps' ? byId('ref-point')?.value : byId('ref-epoch')?.value;
    return (input ? tr('Вхід · ','Input · ')+input.split(/[\\/]/).pop() : tr('Вхідний файл не вибрано','No input file selected')) +
      (ref ? ' · '+tr('Опорні дані · ','Reference · ')+ref : '');
  }
  async function fetchPlan() {
    if (!active()) return;
    const body = window.sarvexProcessing.getDraftPlan(), key = JSON.stringify(body);
    if (key === planKey && draft) return;
    const request = ++revision;
    try {
      const data = await api('/api/workflow-plan', body);
      if (request !== revision) return;
      draft = data; planKey = key;
      if (selected === 'draft') { lastRender = ''; render(); }
    } catch (error) {
      if (request === revision && selected === 'draft') { message = error.message; lastRender = ''; render(); }
    }
  }
  function schedulePlan() { clearTimeout(timer); timer = setTimeout(fetchPlan, 180); }
  function draftChanged() {
    awaitInitialJob = false;
    validation = null; message = '';
    if (selected === 'draft') { lastRender = ''; schedulePlan(); setTimeout(render, 220); }
  }
  function renderQueue(list) {
    queue.replaceChildren(el('h3',tr('Черга запусків','Run queue')));
    const add = (id, title, sub) => {
      const b = button('',()=>select(id),'processing-queue-item' + (selected===id?' selected':''));
      b.append(el('strong',title),el('small',sub)); b.setAttribute('aria-pressed',String(selected===id)); queue.append(b);
    };
    add('draft',tr('Нова чернетка','New draft'),tr('Налаштування проекту','Project settings'));
    for (const job of list) add(job.id,job.label || method(job.kind),(jobStates[job.state] ? tr(...jobStates[job.state]) : job.state) + ' · ' + method(job.kind));
    if (!list.length) queue.append(el('p',tr('Запусків у проекті ще немає.','This project has no runs yet.'),'hint'));
  }
  function render() {
    if (!active() || !window.sarvexProcessing) return;
    const list = jobs(), job = current();
    if (selected !== 'draft' && !job) { selected = 'draft'; config = null; configId = null; }
    const workflow = job ? job.progress?.workflow : draft;
    const kind = job?.kind || window.sarvexProcessing.getDraftPlan().kind;
    const online = window.sarvexProcessing.isOnline?.() !== false;
    const signature = JSON.stringify([list.map(j=>[j.id,j.label,j.kind,j.state]),selected,workflow,kind,configId,validation,message,busy,online,logOpen,logText]);
    if (signature === lastRender) return;
    if (main.contains(document.activeElement) && document.activeElement?.dataset.field) return;
    lastRender = signature;
    const scroll = main.querySelector('.processing-steps')?.scrollTop || 0;
    renderQueue(list); main.replaceChildren();
    const head = el('header',undefined,'processing-head');
    head.append(el('div',window.sarvexActiveProjectName || tr('Проект','Project'),'processing-project'));
    head.append(el('h3',method(kind) + ' · ' + (job ? (jobStates[job.state] ? tr(...jobStates[job.state]) : job.state) : tr('Чернетка','Draft'))));
    if (!online) head.append(el('p',tr('Зв’язок із сервером втрачено. Показано останній отриманий стан.','Server connection lost. Showing the last received state.'),'processing-error'));
    if (job && workflow) {
      const exact = workflow.overall_exact, value = workflow.overall_fraction;
      const progress = typeof value === 'number' ? (exact ? pct(value)+'%' : tr('щонайменше ','at least ')+pct(value)+'%') : tr('Невідомо','Unknown');
      head.append(el('p',tr('Загальний хід виконання · ','Overall progress · ')+progress),bar(value,tr('Загальний хід виконання','Overall progress')));
      head.append(el('p',tr('Завершено ','Completed ')+workflow.completed_steps+tr(' із ',' of ')+workflow.total_steps+
        ' · '+stepName(workflow.current_step || '')+' · '+tr('Час ','Elapsed '), 'processing-meta'));
      const time = el('span',elapsed(job)); time.dataset.elapsed = job.id; head.lastChild.append(time);
      head.append(el('small',tr('Однакова вага етапів. Час завершення не оцінено.','Equal stage weights. No completion time estimate.')));
      if (job.state === 'COMPLETED') {
        const acceptance = job.result?.scientific_acceptance;
        head.append(el('p',tr('Наукове приймання · ','Scientific acceptance · ')+
          (acceptance === true ? tr('підтверджено','accepted') : acceptance === false ? tr('не підтверджено','not accepted') : tr('статус не надано','status unavailable'))));
        head.append(el('small',job.result?.products?.length ? tr('Продукти доступні в результатах.','Products are available in Results.') : tr('Продукти для перегляду не надано.','No viewable products supplied.')));
      }
    } else {
      head.append(el('p',draftSummary(kind),'processing-meta'));
      head.append(el('small',tr('Зміни належать чернетці проекту. Запущені завдання зберігають власну конфігурацію.','Changes apply to the project draft. Existing runs retain their configuration.')));
      if (byId('use-json')?.checked) head.append(el('small',tr('Для запуску використовується JSON. Поля звичайної форми не змінюють його.','The run uses JSON. Regular form fields do not change it.')));
    }
    const actions = el('div',undefined,'processing-actions');
    if (!job) {
      const modes = el('div',undefined,'processing-actions');
      for (const [id,uk,en] of [['display-mode-user','Користувацький','User'],['display-mode-advanced','Розширений','Advanced']]) {
        const b = button(tr(uk,en),()=>byId(id)?.click());
        b.setAttribute('aria-pressed',String(byId(id)?.getAttribute('aria-pressed')==='true')); modes.append(b);
      }
      head.append(modes);
      if (byId('use-json')?.checked) actions.append(button(tr('Редагувати JSON у методі','Edit JSON in method'),()=>document.querySelector('[data-project-stage="method"]')?.click()));
      actions.append(button(tr('Попередня перевірка','Preflight'),()=>action(async()=>{
        const stamp = revision, result = await window.sarvexProcessing.preflight();
        if (stamp !== revision) throw new Error(tr('Чернетка змінилася. Повторіть перевірку.','Draft changed. Check again.'));
        validation = result;
      })));
      const submit = button(tr('Додати до черги','Add to queue'),()=>action(async()=>{
        const before = new Set(jobs().map(j=>j.id));
        await window.sarvexProcessing.submit(); validation = null;
        const added = jobs().find(j=>!before.has(j.id));
        if (added) select(added.id);
      }),'primary');
      submit.disabled = !validation?.ready || busy; actions.append(submit);
    } else {
      if (['QUEUED','RUNNING'].includes(job.state)) actions.append(button(tr('Скасувати','Cancel'),()=>action(()=>window.sarvexProcessing.cancel(job.id))));
      if (job.resume_available) actions.append(button(tr('Продовжити','Resume'),()=>action(()=>window.sarvexProcessing.resume(job.id))));
      actions.append(button(tr('Налаштувати чернетку','Edit draft'),()=>select('draft')));
      if (job.state === 'COMPLETED' && job.result?.products?.length) actions.append(button(tr('Відкрити результат','Open result'),()=>{
        document.querySelector('[data-project-stage="results"]')?.click(); window.sarvexProcessing.showResult(job);
      }));
      if (job.state === 'COMPLETED' && ['asf_stack','asf_burst','comparison'].includes(job.kind))
        actions.append(button(tr('Відкрити звіт','Open report'),()=>window.sarvexProcessing.showReport(job)));
      actions.append(button(logOpen?tr('Закрити журнал','Close log'):tr('Журнал','Log'),()=>{
        logOpen=!logOpen; lastRender=''; render(); if(logOpen) readLog(job.id);
      }));
    }
    if (busy || !online) for (const b of actions.querySelectorAll('button')) b.disabled = true;
    head.append(actions);
    if (message) head.append(el('p',message,'processing-error'));
    if (validation) {
      head.append(el('p',validation.ready ? tr('Попередню перевірку пройдено.','Preflight passed.') : tr('Попередню перевірку не пройдено.','Preflight failed.'),validation.ready?'processing-ok':'processing-error'));
      for (const [list,cls,label] of [[validation.blocking_issues||[],'processing-error',tr('Блокування · ','Blocked · ')],
                                    [validation.warnings||[],'processing-warning',tr('Зауваження · ','Warning · ')]])
        for (const issue of list) head.append(el('small',label+(typeof issue==='string'?issue:(issue.message||issue.code||JSON.stringify(issue))),cls));
    }
    if (job?.error) head.append(el('p',job.error.message || job.error.code || tr('Помилка запуску','Run failed'),'processing-error'));
    if (job?.error?.code) {
      const detail=el('details'); detail.append(el('summary',tr('Технічні подробиці','Technical details')),el('pre',job.error.code)); head.append(detail);
    }
    if (job && logOpen) {
      const log=el('div',undefined,'processing-log');
      log.append(button(tr('Оновити журнал','Refresh log'),()=>readLog(job.id)),el('pre',logText || tr('Читання журналу…','Reading log…'))); head.append(log);
    }
    main.append(head);
    const steps = el('div',undefined,'processing-steps');
    if (!workflow) steps.append(el('p',tr('План ще не отримано.','Plan unavailable.')));
    for (const [i,step] of (workflow?.steps || []).entries()) {
      const status = job ? step.state : 'pending', state = states[status] || states.pending;
      const card = el('details',undefined,'processing-step ' + status +
        (status==='done' && step.checks?.length ? ' checked' : ''));
      const key = (job?.id || 'draft') + ':' + step.id;
      card.open = open.has(key) || (!open.has('closed:'+key) && status==='active');
      const summary = el('summary');
      summary.append(el('span',String(i+1).padStart(2,'0'),'processing-number'),el('strong',stepName(step.id)),
        el('span',state[0]+' '+tr(state[1],state[2]),'processing-status'));
      card.append(summary);
      if (status==='active') {
        card.append(el('p',typeof step.fraction==='number'?tr('Поточний етап · ','Current stage · ')+pct(step.fraction)+'%':tr('Хід виконання невідомий','Progress unknown')));
        card.append(bar(step.fraction,tr('Хід виконання етапу','Stage progress')));
      if (workflow.operation) {
        const op = operations[workflow.operation];
        const operation = el('small',tr('Поточна операція · ','Current operation · ')+(op?tr(...op):workflow.operation));
        card.append(operation);
        if (typeof workflow.operation_fraction==='number' && step.fraction==null)
          card.append(el('small',tr('Операція · ','Operation · ')+pct(workflow.operation_fraction)+'%'),bar(workflow.operation_fraction,tr('Хід операції','Operation progress')));
      }
      }
      if (status==='failed' || status==='blocked') card.append(el('p',status==='failed'?(job?.error?.message||tr('Перевірте журнал.','Check the log.')):tr('Очікує усунення помилки попереднього етапу.','Blocked by an earlier failure.'),'processing-error'));
      card.append(settings(step.id,kind,job));
      if (step.reused) card.append(el('small',tr('Використано раніше підготовлені дані після перевірки сумісності.','Previously prepared data reused after compatibility checks.')));
      for (const check of step.checks || []) {
        if (checks[check.code]) card.append(el('small','✓ '+tr(...checks[check.code]),'processing-ok'));
      }
      if (status==='done' && !(step.checks||[]).length)
        card.append(el('small',tr('Окремий результат перевірки не передано.','No separate check result was supplied.')));
      card.addEventListener('toggle',()=>{
        if (card.open) {open.add(key);open.delete('closed:'+key);} else {open.delete(key);open.add('closed:'+key);}
      });
      steps.append(card);
    }
    if (!job && kind?.startsWith('safe_') && !(workflow?.steps||[]).some(s=>s.id.startsWith('solve:')))
      steps.append(el('p',tr('Оберіть burst і його параметри у формі методу.','Select bursts and their settings in the method form.'),'hint'));
    if (job && configId === job.id && config?.specification) {
      const details = el('details',undefined,'processing-settings');
      details.append(el('summary',tr('Зафіксована конфігурація запуску','Saved run configuration')),
        el('pre',JSON.stringify(config.specification,null,2))); steps.append(details);
    }
    main.append(steps); steps.scrollTop = scroll;
  }
  window.addEventListener('sarvex-stage-change',()=>{
    root.hidden = !active();
    document.querySelector('.workspace')?.classList.toggle('workflow-processing',active());
    if (headingStep) headingStep.textContent = active() ? '03' : initialHeading[0];
    if (headingTitle) headingTitle.textContent = active() ? tr('Обробка й черга','Processing and queue') : initialHeading[1];
    if(active()){
    if (projectId !== window.sarvexActiveProjectId) {
      projectId = window.sarvexActiveProjectId; selected='draft'; config=null; configId=null; open=new Set(); serial++;
      const initial=jobs().find(j=>['RUNNING','CANCELLING','QUEUED'].includes(j.state));
      if (initial) select(initial.id);
      else awaitInitialJob = true;
    }
    lastRender='';render();schedulePlan();
  }});
  window.addEventListener('sarvex-jobs-updated',()=>{if(active()){
    if (awaitInitialJob && selected==='draft') {
      const initial=jobs().find(j=>['RUNNING','CANCELLING','QUEUED'].includes(j.state));
      if (initial) select(initial.id);
    }
    render();schedulePlan();
  }});
  byId('job-form')?.addEventListener('input',draftChanged);
  byId('job-form')?.addEventListener('change',draftChanged);
  for (const id of ['display-mode-user','display-mode-advanced'])
    byId(id)?.addEventListener('click',()=>{lastRender='';setTimeout(render,0);});
  root.addEventListener('focusout',()=>setTimeout(render,0));
  setInterval(()=>{if(active())for(const node of root.querySelectorAll('[data-elapsed]')){const job=jobs().find(j=>j.id===node.dataset.elapsed);node.textContent=elapsed(job);}},1000);
})();

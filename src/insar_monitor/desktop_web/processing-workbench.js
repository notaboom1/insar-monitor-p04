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
  // Shared, non-modal help for the settings cards.
  const cardHelp = el('div', undefined, 'processing-card-help');
  cardHelp.id = 'processing-card-help';
  cardHelp.setAttribute('role', 'tooltip');
  cardHelp.hidden = true;
  document.body.append(cardHelp);
  let helpTarget = null, helpTimer = 0, hideTimer = 0;
  const hideCardHelp = () => {
    clearTimeout(helpTimer); clearTimeout(hideTimer);
    helpTarget?.removeAttribute('aria-describedby');
    helpTarget = null; cardHelp.hidden = true;
  };
  const showCardHelp = target => {
    clearTimeout(hideTimer); clearTimeout(helpTimer);
    if (helpTarget === target && !cardHelp.hidden) return;
    hideCardHelp(); helpTarget = target;
    helpTimer = setTimeout(() => {
      if (!target.isConnected) { hideCardHelp(); return; }
      cardHelp.textContent = target.dataset.help;
      cardHelp.hidden = false;
      target.setAttribute('aria-describedby', cardHelp.id);
      const r = target.getBoundingClientRect(), p = cardHelp.getBoundingClientRect();
      const x = Math.max(8, Math.min(r.left, innerWidth - p.width - 8));
      const y = r.bottom + p.height + 8 <= innerHeight ? r.bottom + 6 : r.top - p.height - 6;
      cardHelp.style.left = x + 'px'; cardHelp.style.top = Math.max(8, y) + 'px';
    }, 300);
  };
  const scheduleHideHelp = () => {
    clearTimeout(helpTimer); clearTimeout(hideTimer);
    hideTimer = setTimeout(hideCardHelp, 150);
  };
  document.addEventListener('pointerover', e => {
    const target = e.target instanceof Element ? e.target.closest('[data-help]') : null;
    if (target) showCardHelp(target);
    else if (e.target === cardHelp) clearTimeout(hideTimer);
  });
  document.addEventListener('pointerout', e => {
    const target = e.target instanceof Element ? e.target.closest('[data-help]') : null;
    if (target && !(e.relatedTarget instanceof Node && (target.contains(e.relatedTarget) || cardHelp.contains(e.relatedTarget))))
      scheduleHideHelp();
    if (e.target === cardHelp && !(e.relatedTarget instanceof Node && helpTarget?.contains(e.relatedTarget)))
      scheduleHideHelp();
  });
  document.addEventListener('focusin', e => {
    if (e.target instanceof Element && e.target.matches('[data-help]')) showCardHelp(e.target);
  });
  document.addEventListener('focusout', e => {
    if (e.target instanceof Element && e.target.matches('[data-help]')) scheduleHideHelp();
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') hideCardHelp(); });
  document.addEventListener('click', hideCardHelp, true);
  window.addEventListener('scroll', hideCardHelp, true);
  window.addEventListener('resize', hideCardHelp);
  // Native dialogs retain keyboard focus and their modal behaviour while moving.
  const floatingDialogs = '.processing-stage-dialog, .prep-dialog, .coreg-dialog';
  // Resize from the edges and corners before title-bar dragging handles the event.
  let resizeDrag = null, hoveredDialog = null;
  function resizeEdge(event, dialog) {
    if (!dialog?.matches(floatingDialogs) || !dialog.open) return '';
    const r = dialog.getBoundingClientRect(), x = event.clientX, y = event.clientY, pad = 7;
    if (x < r.left || x > r.right || y < r.top || y > r.bottom) return '';
    return (y-r.top < pad ? 'n' : r.bottom-y < pad ? 's' : '') +
      (x-r.left < pad ? 'w' : r.right-x < pad ? 'e' : '');
  }
  function hoverEdge(dialog, edge) {
    if (hoveredDialog && hoveredDialog !== dialog) delete hoveredDialog.dataset.resizeEdge;
    hoveredDialog = edge ? dialog : null;
    if (edge) dialog.dataset.resizeEdge = edge;
    else if (dialog) delete dialog.dataset.resizeEdge;
  }
  document.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !(event.target instanceof Element)) return;
    const dialog = event.target.closest(floatingDialogs), edge = resizeEdge(event, dialog);
    if (!edge) return;
    const r = dialog.getBoundingClientRect();
    resizeDrag = {dialog, edge, id:event.pointerId, x:event.clientX, y:event.clientY,
      left:r.left, top:r.top, right:r.right, bottom:r.bottom};
    hoverEdge(dialog, edge);
    dialog.setPointerCapture(event.pointerId);
    event.preventDefault(); event.stopImmediatePropagation();
  }, true);
  document.addEventListener('pointermove', event => {
    const d = resizeDrag;
    if (!d) {
      const dialog = event.target instanceof Element ? event.target.closest(floatingDialogs) : null;
      hoverEdge(dialog, resizeEdge(event, dialog));
      return;
    }
    if (d.id !== event.pointerId) return;
    const minW = Math.min(340, innerWidth*.96), minH = Math.min(180, innerHeight*.90);
    const clamp = (v, lo, hi) => Math.max(lo, Math.min(v, hi));
    let l=d.left, t=d.top, r=d.right, b=d.bottom;
    if (d.edge.includes('w')) l=clamp(d.left+event.clientX-d.x, 0, r-minW);
    if (d.edge.includes('e')) r=clamp(d.right+event.clientX-d.x, l+minW, innerWidth);
    if (d.edge.includes('n')) t=clamp(d.top+event.clientY-d.y, 0, b-minH);
    if (d.edge.includes('s')) b=clamp(d.bottom+event.clientY-d.y, t+minH, innerHeight);
    Object.assign(d.dialog.style, {position:'fixed', boxSizing:'border-box', margin:'0',
      right:'auto', bottom:'auto', left:l+'px', top:t+'px', width:(r-l)+'px', height:(b-t)+'px'});
    event.preventDefault(); event.stopImmediatePropagation();
  }, true);
  function finishResize(event) {
    if (resizeDrag?.id !== event.pointerId) return;
    const dialog=resizeDrag.dialog;
    resizeDrag=null; hoverEdge(dialog, '');
  }
  for (const type of ['pointerup','pointercancel','lostpointercapture'])
    document.addEventListener(type, finishResize, true);
  const clampDialog = dialog => {
    if (!dialog.open || !dialog.style.left) return;
    const rect = dialog.getBoundingClientRect();
    dialog.style.left = Math.max(0, Math.min(rect.left, innerWidth - rect.width)) + 'px';
    dialog.style.top = Math.max(0, Math.min(rect.top, innerHeight - rect.height)) + 'px';
  };
  let dialogDrag = null;
  const dialogObservers = new WeakMap();
  document.addEventListener('pointerdown', event => {
    if (event.button !== 0 || !(event.target instanceof Element)) return;
    const header = event.target.closest('header');
    const dialog = header?.parentElement;
    if (!dialog?.matches(floatingDialogs) || !dialog.open ||
        event.target.closest('button, input, select, textarea, a, [contenteditable]')) return;
    const rect = dialog.getBoundingClientRect();
    if (!dialogObservers.has(dialog)) {
      const observer = new ResizeObserver(() => clampDialog(dialog));
      observer.observe(dialog);
      dialogObservers.set(dialog, observer);
      dialog.addEventListener('close', () => {
        observer.disconnect();
        dialogObservers.delete(dialog);
      }, {once:true});
    }
    dialogDrag = {dialog, header, id:event.pointerId, x:event.clientX, y:event.clientY,
      left:rect.left, top:rect.top};
    dialog.setPointerCapture(event.pointerId);
    event.preventDefault();
  });
  document.addEventListener('pointermove', event => {
    const drag = dialogDrag;
    if (!drag || drag.id !== event.pointerId) return;
    const {dialog} = drag;
    const rect = dialog.getBoundingClientRect();
    dialog.style.position = 'fixed';
    dialog.style.margin = '0';
    dialog.style.right = 'auto';
    dialog.style.bottom = 'auto';
    dialog.style.left = Math.max(0, Math.min(drag.left + event.clientX - drag.x, innerWidth - rect.width)) + 'px';
    dialog.style.top = Math.max(0, Math.min(drag.top + event.clientY - drag.y, innerHeight - rect.height)) + 'px';
  });
  const endDialogDrag = event => {
    if (dialogDrag?.id === event.pointerId) dialogDrag = null;
  };
  document.addEventListener('pointerup', endDialogDrag);
  document.addEventListener('pointercancel', endDialogDrag);
  document.addEventListener('lostpointercapture', endDialogDrag);
  window.addEventListener('resize', () => document.querySelectorAll(floatingDialogs).forEach(clampDialog));
  const names = {
    prepare:['Підготовка завдання','Prepare job'], orbits:['Підготовка орбіт','Prepare orbits'],
    safe:['Підготовка даних SAFE','Prepare SAFE data'], dem:['Підготовка DEM','Prepare DEM'], reference:['Геометрія опорного знімка','Reference image geometry'],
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
    VERIFYING_OUTPUT:['Перевірка продуктів','Output verification'], dem_prepare:['Завантаження й перевірка DEM','Loading and checking DEM'], common_reference:['Геометрія опорного знімка','Reference geometry'],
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
    label:['Назва завдання','','Назва запуску в черзі.'],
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
  let awaitInitialJob = false, queueExpanded = false, panelState = 'normal', openRunTabs = new Set();
  let setupDone = [], setupSignatures = [], setupOpen = -1, setupProject, acquisitionSignature = '', forceSetupRender = false, renderMode;
  const setupHistory=new Map();
  const setupWarnings=new Map();
  const parameterScopes=new Map();
  const root = el('div', undefined, 'processing-workbench');
  root.id = 'processing-workbench';
  root.hidden = true;
  const heading = byId('jobs-panel')?.querySelector('.panel-heading');
  const headingStep = heading?.querySelector('.step'), headingTitle = heading?.querySelector('h2');
  const initialHeading = [headingStep?.textContent, headingTitle?.textContent];
  const queue = el('aside', undefined, 'processing-queue');
  const main = el('section', undefined, 'processing-main');
  const minimizedNotice=el('div',undefined,'processing-minimized-notice');
  minimizedNotice.append(button(tr('Відновити вкладку','Restore tab'),()=>setPanelState('normal')));
  root.append(queue, minimizedNotice, main);
  byId('jobs')?.before(root);
  const active = () => window.sarvexWorkspaceGetStage?.() === 'processing';
  const jobs = () => window.sarvexProcessing?.getJobs() || [];
  const current = () => jobs().find(j => j.id === selected);
  const method = kind => kind?.includes('ps') && !kind.includes('sbas') ? 'PS-InSAR' :
    kind?.includes('sbas') ? 'SBAS' : kind==='safe_coreg' ? tr('Кореєстрація','Coregistration') : kind || '—';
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
      return selected === 'draft'
        ? [] : ['bursts'];
    }
    const map = {
      prepare:['kind','timeout'], orbits:['auto-precise-orbits'], safe:['swath','safe-polarization','bursts'], dem:['dem'],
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
    let control = source.cloneNode(true);
    if(key==='reference-date' && valueOf('project-asf-source')) {
      let epochs=[];try{epochs=JSON.parse(valueOf('project-asf-epochs')||'[]');}catch{}
      if(Array.isArray(epochs) && epochs.length) {
        control=el('select');
        const empty=el('option',tr('Оберіть опорний знімок','Select reference image'));empty.value='';control.append(empty);
        for(const epoch of epochs){const option=el('option',epoch.date+' · '+epoch.id);option.value=epoch.date;control.append(option);}
      }
    }
    control.removeAttribute('id'); control.removeAttribute('name'); control.removeAttribute('required');
    control.dataset.field = key; control.value = source.value; control.checked = source.checked;
    const range = source.min && source.max ? tr('Діапазон ', 'Range ') + source.min + '–' + source.max :
      source.min ? tr('Мінімум ', 'Minimum ') + source.min : '';
    const changed = () => {
      if (source.type === 'checkbox') source.checked = control.checked; else source.value = control.value;
      if(key==='reference-date' && byId('kind').value==='safe_sbas') {
        let epochs=[],bursts={};
        try{epochs=JSON.parse(valueOf('project-asf-epochs')||'[]');bursts=JSON.parse(valueOf('bursts')||'{}');}catch{}
        const index=epochs.findIndex(epoch=>epoch.date===source.value);
        if(index>=0){for(const burst of Object.values(bursts)) {burst.parameters??={};burst.parameters.reference_epoch=index;}
          byId('bursts').value=JSON.stringify(bursts);notifyForm('bursts');}
      }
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
  function optionalField(id,label) {
    const source=byId(id);if(!source)return null;
    const row=el('label',undefined,'processing-field'), control=source.cloneNode(true);
    control.removeAttribute('id');control.removeAttribute('name');control.dataset.field='optional:'+id;
    control.value=source.value;control.checked=source.checked;
    const change=()=>{if(source.type==='checkbox')source.checked=control.checked;else source.value=control.value;
      source.dispatchEvent(new Event('input',{bubbles:true}));source.dispatchEvent(new Event('change',{bubbles:true}));};
    control.addEventListener('change',change);
    if(source.type!=='checkbox')control.addEventListener('input',()=>{source.value=control.value;source.dispatchEvent(new Event('input',{bubbles:true}));});
    row.append(el('span',label),control);return row;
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
    if (!entries) return;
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
    if(panelState==='minimized')setPanelState('normal');
    if(id!=='draft')openRunTabs.add(id);
    selected = id; open = new Set(); validation = null; message = ''; config = null; configId = null; serial++;
    logOpen = false; logText = ''; logRequest++;
    lastRender = ''; render();
    if (id !== 'draft' && ['ps','sbas','safe_ps','safe_sbas','safe_coreg','scene_ps','scene_sbas'].includes(current()?.kind)) loadConfig(id);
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
    if (selected==='draft' && window.sarvexProcessing && !byId('use-json')?.checked) {
      const kind=window.sarvexProcessing.getDraftPlan().kind;
      const completed=setupDone.length;
      syncSetup(setupPlan(kind),kind);
      if(setupDone.length<completed) forceSetupRender=true;
    }
    if (selected === 'draft') { lastRender = ''; schedulePlan(); setTimeout(render, 220); }
  }
  function setPanelState(next) {
    panelState=next;
    root.classList.toggle('processing-minimized',next==='minimized');
    root.classList.toggle('processing-maximized',next==='maximized');
    renderQueue(jobs());
  }
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape' && active() && panelState==='maximized')setPanelState('normal');
  });
  function windowControl(symbol,label,action) {
    const b=button('',action,'processing-window-control');b.title=label;b.setAttribute('aria-label',label);
    const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');
    svg.setAttribute('viewBox','0 0 16 16');svg.setAttribute('aria-hidden','true');
    path.setAttribute('d',symbol==='min'?'M3 11h10':symbol==='max'?'M3 3h10v10H3z':symbol==='restore'?'M5 5V2h9v9h-3M2 5h9v9H2z':'M4 4l8 8M12 4l-8 8');
    svg.append(path);b.append(svg);return b;
  }
  function renderQueue(list) {
    queue.replaceChildren();
    const tabs=el('div',undefined,'processing-tabs');tabs.setAttribute('aria-label',tr('Вкладки обробки','Processing tabs'));
    const add=(title,active,activate,close,kind)=>{
      const tab=el('div',undefined,'processing-tab '+(active?'selected':''));
      const b=button(title,activate,'processing-tab-select');b.setAttribute('aria-pressed',String(active));tab.append(b);
      if(active){
        tab.append(windowControl('min',tr('Згорнути вкладку','Minimize tab'),()=>setPanelState('minimized')),
          windowControl(panelState==='maximized'?'restore':'max',panelState==='maximized'?tr('Відновити розмір','Restore size'):tr('Розгорнути вкладку','Maximize tab'),
            ()=>setPanelState(panelState==='maximized'?'normal':'maximized')));
      }
      const x=windowControl('close',tr('Закрити ','Close ')+title,close);
      if(kind==='run')x.title=tr('Закрити вкладку без зупинки запуску','Close tab without stopping the run');
      tab.append(x);tabs.append(tab);
    };
    const drafts=window.sarvexDraftTabs;
    for(const draft of drafts?.list()||[]) add(draft.name,selected==='draft'&&drafts.active()===draft.id,()=>{
      if(drafts.select(draft.id))select('draft');
    },()=>{if(drafts.close(draft.id)){if(selected==='draft')select('draft');else renderQueue(list);}},'draft');
    for(const id of openRunTabs){const job=list.find(j=>j.id===id);if(!job)continue;
      add(job.label||method(job.kind),selected===id,()=>select(id),()=>{
        openRunTabs.delete(id);if(selected===id)select('draft');else renderQueue(list);
      },'run');
    }
    const plus=button('+',()=>{if(drafts?.add())select('draft');},'processing-tab-add');
    plus.setAttribute('aria-label',tr('Додати чернетку','Add draft'));plus.title=tr('Додати чернетку','Add draft');
    plus.disabled=!drafts;
    const toggle=button(tr('Черга','Queue')+' · '+list.length,()=>{queueExpanded=!queueExpanded;renderQueue(list);},'processing-queue-toggle');
    toggle.setAttribute('aria-expanded',String(queueExpanded));
    queue.append(tabs,plus,toggle);
    if(queueExpanded){
      const panel=el('div',undefined,'processing-queue-popup');
      panel.append(el('strong',tr('Запуски проекту','Project runs')),el('small',tr('Відкрийте запуск для перегляду прогресу, журналу й результатів.','Open a run to inspect progress, logs and results.')));
      for(const job of list){const b=button('',()=>{queueExpanded=false;select(job.id);},'processing-queue-item');
        b.append(el('strong',job.label||method(job.kind)),el('small',(jobStates[job.state]?tr(...jobStates[job.state]):job.state)+' · '+method(job.kind)));panel.append(b);}
      if(!list.length)panel.append(el('small',tr('Запусків ще немає.','No runs yet.')));
      queue.append(panel);
    }
  }
  const setupText = (uk,en) => tr(uk,en);
  const guidedDescriptions = {
    interferogram:['Формування інтерферограм і оцінка когерентності для вибраних знімків.','Forms interferograms and estimates coherence for the selected images.'],
    filter:['Фільтрація інтерферограм перед подальшою обробкою.','Filters interferograms before subsequent processing.'],
    pairUnwrap:['Розгортання фази інтерферограм для мережі SBAS.','Unwraps interferogram phase for the SBAS network.'],
    selection:['Відбір придатних стійких розсіювачів для аналізу PS.','Selects suitable persistent scatterers for PS analysis.'],
    unwrap:['Розгортання фази вибраних точок PS.','Unwraps phase for selected PS points.'],
    estimation:['Оцінювання руху та залишкової висоти за часовим рядом PS.','Estimates motion and residual height from the PS time series.'],
    aps:['Оцінювання атмосферних поправок за залишками моделі PS.','Estimates atmospheric corrections from PS model residuals.'],
    sbasMask:['Підготовка маски й наданих поправок для SBAS.','Prepares the SBAS mask and supplied corrections.'],
    invert:['Інверсія мережі інтерферограм для отримання часового ряду SBAS.','Inverts the interferogram network to obtain the SBAS time series.']
  };
  let autoImportAttempt = '', methodPickerOpen = false, inputOptionsOpen = false;
  let technicalVisible = false, stageDialog, stageRequested=false;
  window.sarvexProcessingTechnical = false;
  function closeStage() {
    stageRequested=false;
    if(stageDialog?.open) {stageDialog.onclose=null;stageDialog.close();}
  }
  function presentStage(title, content) {
    if(!stageRequested && !methodPickerOpen)return;
    if(dialogDrag || resizeDrag)return;
    if(document.querySelector('.prep-dialog[open]')) return;
    if(!stageDialog) {
      stageDialog=el('dialog',undefined,'processing-stage-dialog');
      document.body.append(stageDialog);
    }
    const header=el('header',undefined,'processing-stage-header');
    const close=button(setupText('Закрити','Close'),()=>stageDialog.close());
    header.append(el('h2',title),close);
    stageDialog.replaceChildren(header,content);
    stageDialog.setAttribute('aria-label',title);
    stageDialog.onclose=()=>{
      stageRequested=false;methodPickerOpen=false;setupOpen=-1;lastRender='';render();
    };
    if(!stageDialog.open)stageDialog.showModal();
  }
  document.addEventListener('keydown',event=>{
    if(event.key!=='F5'||event.ctrlKey||event.shiftKey||event.altKey||event.metaKey||!active())return;
    const dialog=document.querySelector('dialog[open]');
    if(dialog && dialog!==stageDialog && !dialog.classList.contains('prep-dialog'))return;
    event.preventDefault();
    if(event.repeat)return;
    technicalVisible=!technicalVisible;
    window.sarvexProcessingTechnical=technicalVisible;
    if(!technicalVisible && byId('use-json')?.checked){byId('use-json').checked=false;notifyForm('use-json');}
    if(document.activeElement instanceof HTMLElement)document.activeElement.blur();
    forceSetupRender=true;
    document.dispatchEvent(new CustomEvent('sarvex-processing-technical',{detail:technicalVisible}));
    lastRender='';render();
  });
  const areaBurstConfigs=new Map();
  const inputRequests=new Map(), inputChoices=new Map(), inputAutoAttempt=new Set(), inputChannelChoices=new Map();
  function projectInputPanel(kind) {
    const project=window.sarvexActiveProjectId;
    if(!project)return null;
    const panel=el('section',undefined,'processing-source-controls');
    panel.append(el('strong',setupText('Дані з папки проекту','Project folder data')));
    const status=el('small',setupText('Перевіряємо завантаження…','Checking downloads…'));
    panel.append(status);
    const key=project+':'+jobs().filter(j=>['asf_burst','asf_safe','asf_unpack'].includes(j.kind))
      .map(j=>j.id+':'+j.state).sort().join(',');
      panel.append(button(setupText('Оновити список даних','Refresh data list'),()=>{
        inputRequests.delete(key);lastRender='';render();
      }));
    if(!inputRequests.has(key))inputRequests.set(key,fetch('/api/projects/'+encodeURIComponent(project)+'/sar-inputs')
      .then(async r=>{const data=await r.json();if(!r.ok)throw Error(data.detail||'Не вдалося прочитати дані проекту.');return data;})
      .catch(e=>{inputRequests.delete(key);throw e;}));
    inputRequests.get(key).then(data=>{
      if(!panel.isConnected)return;
      status.remove();
      const groups=data.groups||[], scope=project+':'+(window.sarvexDraftTabs?.active()||'')+':'+kind;
      const current=window.sarvexGetAcquisitions?.()||[];
      const preferred=data.preferred_polarization, swaths=Array.isArray(data.preferred_swaths)?data.preferred_swaths:[];
      const minimum=method(kind)==='PS-InSAR'?4:2;
      const rank=g=>Number(g.date_count>=minimum)*1000000+Number(g.polarization===preferred)*10000+Number(swaths.includes(g.swath))*1000+g.date_count;
      const ordered=[...groups].sort((a,b)=>rank(b)-rank(a));
      const matched=ordered.find(g=>g.swath===valueOf('swath') && g.polarization===valueOf('safe-polarization') &&
        g.items.some(i=>current.some(c=>c.safe===i.path)));
      let group=ordered.find(g=>g.key===inputChoices.get(scope))||matched||ordered[0];
      if(groups.length){
        const tabs=el('div',undefined,'processing-inventory-tabs');
        const cards=el('div',undefined,'processing-territories');
        const setPicker=el('div',undefined,'processing-territory-sets');
        const preview=el('div',undefined,'processing-territory-preview');
        preview.id='processing-territory-preview';
        preview.setAttribute('role','tooltip');
        preview.setAttribute('popover','manual');
        preview.hidden=true;
        panel.append(tabs,cards,setPicker,preview);
        let previewTimer=0, closeTimer=0, previewTarget=null;
        const areaSelections=new Map();
        const hidePreview=()=>{
          clearTimeout(previewTimer);clearTimeout(closeTimer);
          previewTarget?.removeAttribute('aria-describedby');previewTarget=null;
          if(preview.hidePopover && preview.matches(':popover-open'))preview.hidePopover();
          preview.hidden=true;
        };
        const scheduleClose=()=>{clearTimeout(previewTimer);clearTimeout(closeTimer);closeTimer=setTimeout(hidePreview,160);};
        const showPreview=(target,sets,title)=>{
          clearTimeout(closeTimer);clearTimeout(previewTimer);
          if(previewTarget===target && !preview.hidden)return;
          hidePreview();previewTarget=target;
          previewTimer=setTimeout(()=>{
            if(!target.isConnected || !panel.isConnected || panel.closest('dialog')?.open===false){hidePreview();return;}
            const entries=[];
            for(const g of sets){
              entries.push({heading:[directionName(g.direction),g.platform,'R'+String(g.orbit).padStart(3,'0'),
                g.swath,g.polarization,g.burst_id].filter(Boolean).join(' · ')});
              for(const item of [...g.items].sort((a,b)=>a.date.localeCompare(b.date)))
                entries.push({item});
            }
            preview.replaceChildren(el('strong',title,'processing-preview-title'));
            const list=el('div',undefined,'processing-preview-list');preview.append(list);
            let offset=0;
            const appendMore=()=>{
              for(const entry of entries.slice(offset,offset+60)){
                if(entry.heading)list.append(el('div',entry.heading,'processing-preview-heading'));
                else {
                  const item=entry.item, date=item.date;
                  const row=el('div',undefined,'processing-preview-row');
                  row.append(el('time',date.slice(0,4)+'-'+date.slice(4,6)+'-'+date.slice(6)),el('span',item.name));
                  list.append(row);
                }
              }
              offset=Math.min(entries.length,offset+60);
            };
            appendMore();
            list.onscroll=()=>{if(offset<entries.length && list.scrollTop+list.clientHeight>=list.scrollHeight-30)appendMore();};
            preview.hidden=false;
            if(preview.showPopover)preview.showPopover();
            target.setAttribute('aria-describedby',preview.id);
            const r=target.getBoundingClientRect(), p=preview.getBoundingClientRect();
            preview.style.left=Math.max(8,Math.min(r.left,innerWidth-p.width-8))+'px';
            preview.style.top=Math.max(8,Math.min(r.bottom+6+p.height<=innerHeight-8?r.bottom+6:r.top-p.height-6,
              innerHeight-p.height-8))+'px';
          },300);
        };
        preview.addEventListener('pointerenter',()=>clearTimeout(closeTimer));
        preview.addEventListener('pointerleave',scheduleClose);
        panel.addEventListener('keydown',e=>{if(e.key==='Escape' && previewTarget){hidePreview();e.stopPropagation();}});
        const territoryKey=g=>g.territory_id||g.key;
        const familyKey=g=>JSON.stringify([g.identity,g.platform,g.direction,g.orbit,
          g.burst_id||(g.unverified_burst?g.key:'')]);
        let selection=inputChannelChoices.get(scope);
        if(!selection || !ordered.some(g=>territoryKey(g)===selection.area && familyKey(g)===selection.family))
          selection={area:territoryKey(group),family:familyKey(group),swath:group.swath,pol:group.polarization};
        let selectedGroups=[group], channelSelectionEdited=false;
        const selectionFeedback=el('small','','processing-warning');
        selectionFeedback.setAttribute('role','status');
        const selectField=(title,options,value,onChange)=>{
          const label=el('label',undefined,'processing-filter'), control=el('select');
          for(const [key,text] of options)control.append(new Option(text,key));
          control.value=value;control.onchange=()=>onChange(control.value);
          label.append(el('span',title),control);return label;
        };
        const directionName=d=>d==='ASCENDING'?setupText('Висхідна','Ascending'):setupText('Низхідна','Descending');
        function drawInventory(){
          hidePreview();tabs.replaceChildren();cards.replaceChildren();setPicker.replaceChildren();
          const identities=[...new Set(ordered.map(g=>g.identity))];
          if(identities.length>1){
            tabs.hidden=false;
            for(const type of identities){
              const members=ordered.filter(g=>g.identity===type);
              const count=new Set(members.flatMap(g=>g.items.map(i=>i.path))).size;
              const tab=button((type==='BURST'?setupText('Бурсти','Bursts'):'SAFE')+' · '+count,()=>{
                const next=members[0];channelSelectionEdited=true;group=next;selection={area:territoryKey(next),family:familyKey(next),swath:next.swath,pol:next.polarization};
                drawInventory();draw();
              },'secondary');
              tab.setAttribute('aria-pressed',String(group.identity===type));tabs.append(tab);
            }
          }else tabs.hidden=true;
          let members=ordered.filter(g=>g.identity===group.identity);
          const areas=[...new Set(members.map(territoryKey))];
          if(!areas.includes(selection.area))selection.area=areas[0];
          for(const [index,tid] of areas.entries()){
            const sets=members.filter(g=>territoryKey(g)===tid);
            const centre=(data.territories||[]).find(t=>t.id===tid)?.center;
            const count=new Set(sets.flatMap(g=>g.items.map(i=>i.path))).size;
            const title=setupText('Територія ','Area ')+(index+1);
            const area=button('',()=>{
              if(selection.area===tid)return;
              const next=sets[0];channelSelectionEdited=true;group=next;
              selection={area:tid,family:familyKey(next),swath:next.swath,pol:next.polarization};
              drawInventory();draw();
            },'secondary processing-territory');
            area.dataset.territoryId=tid;area.setAttribute('aria-pressed',String(selection.area===tid));
            area.append(el('strong',title),el('small',count+' '+setupText('файлів','files')),
              el('small',centre?centre.map(v=>Number(v).toFixed(3)+'°').join(', '):setupText('Координати невідомі','Coordinates unavailable')));
            area.addEventListener('pointerenter',()=>showPreview(area,sets,title));
            area.addEventListener('pointerleave',scheduleClose);
            area.addEventListener('focus',()=>showPreview(area,sets,title));
            area.addEventListener('blur',scheduleClose);cards.append(area);
          }
          members=members.filter(g=>territoryKey(g)===selection.area);
          const families=[...new Set(members.map(familyKey))];
          if(!families.includes(selection.family))selection.family=families[0];
          if(families.length>1){
            const options=families.map(key=>{
              const g=members.find(x=>familyKey(x)===key);
              return [key,[g.platform,directionName(g.direction),'R'+String(g.orbit).padStart(3,'0'),g.burst_id].filter(Boolean).join(' · ')];
            });
            setPicker.append(selectField(setupText('Напрямок і орбіта','Direction and orbit'),options,selection.family,value=>{
              channelSelectionEdited=true;selection.family=value;selection.swath='';selection.pol='';drawInventory();draw();
            }));
          }
          const family=members.filter(g=>familyKey(g)===selection.family);
          const swathValues=['IW1','IW2','IW3'].filter(s=>family.some(g=>g.swath===s));
          const polValues=['VV','VH','HH','HV'].filter(p=>family.some(g=>g.polarization===p));
          if(!swathValues.includes(selection.swath) && selection.swath!=='ALL')selection.swath=swathValues[0];
          if(!polValues.includes(selection.pol) && selection.pol!=='BOTH')selection.pol=polValues[0];
          const matches=(g,sw,pol)=>(sw==='ALL'||g.swath===sw)&&(pol==='BOTH'||g.polarization===pol);
          if(!family.some(g=>matches(g,selection.swath,selection.pol))){
            selection.swath=swathValues[0];
            selection.pol=family.find(g=>g.swath===selection.swath)?.polarization||polValues[0];
          }
          selectedGroups=family.filter(g=>matches(g,selection.swath,selection.pol))
            .sort((a,b)=>a.swath.localeCompare(b.swath)||polValues.indexOf(a.polarization)-polValues.indexOf(b.polarization));
          group=selectedGroups[0]||group;
          inputChannelChoices.set(scope,{...selection});inputChoices.set(scope,group.key);
          const swOptions=swathValues.map(s=>[s,s]);
          if(swathValues.length>1)swOptions.push(['ALL',setupText('Усі доступні','All available')]);
          const polOptions=polValues.map(p=>[p,p]);
          if(polValues.length===2)polOptions.push(['BOTH',setupText('Обидві','Both')]);
          let savedSwaths=[]; try { savedSwaths=JSON.parse(valueOf('safe-map-swaths')||'[]'); } catch {}
          const displayedSwath=!channelSelectionEdited && savedSwaths.length>1 && swathValues.every(s=>savedSwaths.includes(s)) && swathValues.length===savedSwaths.length ? 'ALL' : selection.swath;
          setPicker.append(selectField(setupText('Вибір підсмуги','Subswath selection'),swOptions,displayedSwath,value=>{
            channelSelectionEdited=true;selection.swath=value;
            if(!family.some(g=>matches(g,selection.swath,selection.pol)))
              selection.pol=family.find(g=>value==='ALL'||g.swath===value)?.polarization||selection.pol;
            drawInventory();draw();
          }),selectField(setupText('Поляризація','Polarization'),polOptions,selection.pol,value=>{
            channelSelectionEdited=true;selection.pol=value;
            if(!family.some(g=>matches(g,selection.swath,selection.pol)))
              selection.swath=family.find(g=>value==='BOTH'||g.polarization===value)?.swath||selection.swath;
            drawInventory();draw();
          }));
          selectionFeedback.textContent=selectedGroups.length>1?setupText(
            'Канали збережуться в окремих чернетках. На карті можна запустити всі IW поточної поляризації з тих самих SAFE.',
            'Channels keep separate drafts. The map can run all IWs of the current polarization from the same SAFE files.'):'';
          if(selectedGroups.length>1 && !group.items.some(i=>selectedGroups.every(g=>g.items.some(x=>x.date===i.date)))){
            selectionFeedback.textContent=setupText('\u041d\u0435\u043c\u0430\u0454 \u0441\u043f\u0456\u043b\u044c\u043d\u0438\u0445 \u0434\u0430\u0442 \u0434\u043b\u044f \u0432\u0438\u0431\u0440\u0430\u043d\u0438\u0445 \u043a\u0430\u043d\u0430\u043b\u0456\u0432.','No common dates for the selected channels.');
          }
          setPicker.append(selectionFeedback);
        }
        const masterPanel=el('section',undefined,'processing-master-panel');
        const masterLabel=el('label',undefined,'processing-filter');
        const master=el('select');master.setAttribute('aria-label',setupText('Майстерзнімок','Master image'));
        masterLabel.append(el('span',setupText('Майстерзнімок','Master image')),master);
        masterPanel.append(masterLabel,el('small',setupText('Рекомендовано середню дату. Ви можете змінити вибір.',
          'The middle date is suggested. You can change the selection.')));
        const dateDetails=el('details',undefined,'processing-date-details');
        const dateSummary=el('summary');dateDetails.append(dateSummary);
        const rows=el('div',undefined,'processing-project-input-list');
        dateDetails.append(rows);panel.append(masterPanel,dateDetails);
        let choices=[], masterDate=valueOf('reference-date');
        master.onchange=()=>{masterDate=master.value;};
        const apply=()=>{
          const chosen=choices.filter(c=>c.checked).map(c=>c.item);
          if(!chosen.length)return false;
          const dates=[...new Set(chosen.map(i=>i.date))].sort();
          const nextMaster=dates.includes(masterDate)?masterDate:dates[Math.floor((dates.length-1)/2)];
          const plans=[];
          for(const channel of selectedGroups){
            const items=[];
            for(const item of chosen){
              const candidates=channel.items.filter(i=>i.date===item.date);
              const match=channel===group?item:candidates.find(i=>i.path===item.path)||(candidates.length===1?candidates[0]:null);
              if(!match){selectionFeedback.textContent=setupText('Для вибраних дат немає однозначного файлу в кожному каналі.',
                'Each selected date needs one unambiguous file per channel.');return false;}
              items.push(match);
            }
            plans.push({swath:channel.swath,polarization:channel.polarization,paths:items.map(i=>i.path)});
          }
          if(plans.length>1&&!window.sarvexDraftTabs?.addChannels)return false;
          if(channelSelectionEdited||plans.length>1||!valueOf('safe-map-swaths')){
            byId('safe-map-swaths').value=JSON.stringify([...new Set(selectedGroups.map(g=>g.swath))]);
            notifyForm('safe-map-swaths');channelSelectionEdited=false;
          }
          const paths=chosen.map(i=>i.path), previous=(window.sarvexGetAcquisitions?.()||[]).map(i=>i.safe);
          const changed=JSON.stringify(paths)!==JSON.stringify(previous)||valueOf('swath')!==group.swath||
            valueOf('safe-polarization')!==group.polarization||!!valueOf('project-asf-source');
          if(!changed){
            if(valueOf('reference-date')!==nextMaster){
              byId('reference-date').value=nextMaster;notifyForm('reference-date');
            }
            if(plans.length>1){
              inputChannelChoices.set(scope,{area:selection.area,family:selection.family,swath:group.swath,pol:group.polarization});
              window.sarvexDraftTabs.addChannels(plans.slice(1),nextMaster);
            }
            lastRender='';render();return true;
          }
          byId('project-asf-source').value='';byId('project-asf-epochs').value='[]';
          byId('swath').value=group.swath;byId('safe-polarization').value=group.polarization;
          window.sarvexSetAcquisitions?.(paths.map(safe=>({safe,orbit:''})));
          acquisitionSignature=JSON.stringify(window.sarvexGetAcquisitions?.()||[]);
            clearAreaSelection();
            for(const id of ['coreg-stage','pixel-roi','esd-residual-tolerance']){
              byId(id).value='';notifyForm(id);
            }
            byId('reference-date').value=nextMaster;
            notifyForm('reference-date');notifyForm('swath');notifyForm('safe-polarization');
            if(plans.length>1){
              inputChannelChoices.set(scope,{area:selection.area,family:selection.family,swath:group.swath,pol:group.polarization});
              window.sarvexDraftTabs.addChannels(plans.slice(1),nextMaster);
            }
            lastRender='';render();return true;
        };
        panel.applySelection=apply;
        const draw=()=>{
          rows.replaceChildren();choices=[];
          const dates=new Map();
          for(const item of group.items.filter(i=>selectedGroups.every(g=>g.items.some(x=>x.date===i.date)))){if(!dates.has(item.date))dates.set(item.date,[]);dates.get(item.date).push(item);}
          const orderedDates=[...dates.keys()].sort();
          if(!dates.has(masterDate))masterDate=orderedDates[Math.floor((orderedDates.length-1)/2)];
          const syncMaster=()=>{
            if(!choices.some(c=>c.checked && c.date===masterDate)) {
              const eligible=choices.filter(c=>c.checked);
              masterDate=eligible[Math.floor((eligible.length-1)/2)]?.date||'';
            }
            const eligible=choices.filter(c=>c.checked && c.item);
            master.replaceChildren(...eligible.map(c=>new Option(
              c.date.slice(0,4)+'-'+c.date.slice(4,6)+'-'+c.date.slice(6)+' · '+c.item.name, c.date)));
            master.value=masterDate;master.disabled=!eligible.length;
            dateSummary.textContent=setupText('Дати для обробки','Processing dates')+' · '+eligible.length;
          };
          for(const date of orderedDates){
            const items=dates.get(date);
            const row=el('div',undefined,'processing-acquisition processing-date-row'), label=el('label',undefined,'processing-check'), check=el('input');
            check.type='checkbox';
            const existing=items.find(i=>current.some(c=>c.safe===i.path));
            check.checked=existing ? true : items.length===1 && matched?.key!==group.key;
            check.disabled=items.length>1 && !existing;
            let item=existing||items[0];
            label.append(check,el('span',date.slice(0,4)+'-'+date.slice(4,6)+'-'+date.slice(6)));
            row.append(label);
            if(items.length>1){
              const pick=el('select');
              const empty=el('option',setupText('Оберіть файл цієї дати','Choose a file for this date'));empty.value='';pick.append(empty);
              for(const candidate of items){const o=el('option',candidate.name+(candidate.burst_id?' · '+candidate.burst_id:''));o.value=candidate.job_id;pick.append(o);}
              pick.value=existing?.job_id||'';pick.onchange=()=>{
                item=items.find(i=>i.job_id===pick.value);entry.item=item;
                check.disabled=!item;check.checked=entry.checked=!!item;syncMaster();
              };row.append(pick);
            }else row.append(el('small',item.name+(item.burst_id?' · '+item.burst_id:''),'processing-input-name'));
            const entry={checked:check.checked,item};
            check.onchange=()=>{
              entry.checked=check.checked;
              syncMaster();
            };
            entry.date=date;choices.push(entry);rows.append(row);
          }
          syncMaster();
        };
        drawInventory();draw();
        panel.append(button(setupText('Використати вибір','Use selection'),apply,'secondary'));
        dateDetails.append(button(setupText('Використати вибрані дати','Use selected dates'),apply));
        if(group.unverified_burst)panel.append(el('small',setupText('Для цього локального burst немає підтвердженого ID. Він показаний окремо.',
          'This local burst has no verified ID and is shown separately.'),'processing-warning'));
        panel.append(el('small',setupText('Для PS потрібно щонайменше 4 дати, для SBAS — 2. Список дат можна змінити вище.','PS needs at least 4 dates, SBAS 2. Adjust the dates above.')));
        const uniqueDates=new Set(group.items.map(i=>i.date)).size===group.items.length;
        if(selectedGroups.length===1&&uniqueDates&&!current.length&&!valueOf('project-asf-source')&&!projectStacks().length&&!inputAutoAttempt.has(scope)){
          inputAutoAttempt.add(scope);inputChoices.set(scope,group.key);setTimeout(()=>{if(panel.isConnected)apply();},0);
        }
      }else panel.append(el('small',setupText('Готових SAFE або burst у проекті поки немає.','No ready SAFE or bursts in this project yet.')));
      if(!groups.length && ((data.archives||[]).length || (data.issues||[]).length))
        panel.append(el('small',setupText('Не вдалося підготувати канали SAFE. Оновіть список даних.',
          'SAFE channels could not be prepared. Refresh the data list.'),'processing-warning'));
    }).catch(e=>{if(panel.isConnected)status.textContent=e.message;});
    return panel;
  }
  const projectStacks = () => jobs().filter(job=>job.kind==='asf_stack' && job.state==='COMPLETED');
  const projectSourceReady = kind => kind.startsWith('safe_') &&
    projectStacks().some(job=>job.id===valueOf('project-asf-source')) &&
    (window.sarvexGetAcquisitions?.().length||0)>=2;
  const sourceReady = kind => projectSourceReady(kind) || (kind.startsWith('safe_') && !valueOf('project-asf-source') &&
    new Set((window.sarvexGetAcquisitions?.()||[]).map(x=>x.safe).filter(Boolean)).size>=2);
  function clearAreaSelection() {
    for(const [id,value] of [['reference-date',''],['bursts','{}'],['esd-prior','']]) {
      byId(id).value=value;notifyForm(id);
    }
  }
  function useProjectStack(id,kind) {
    if (!id || !projectStacks().some(job=>job.id===id)) return;
    action(async()=>{
      if (!await window.sarvexUseProjectStack(id,kind)) return;
      validation=null;
    });
  }
  const valueOf = id => byId(id)?.type === 'checkbox' ? byId(id).checked : (byId(id)?.value || '').trim();
  const parameterGroups={
    terrain:[['terrain_visibility','Враховувати видимість рельєфу','bool'],['terrain_ceiling_m','Верхня межа висоти, м','number'],
      ['terrain_ray_step_m','Крок променя, м','number']],
    coregOptions:[['resampling_kernel','Ядро передискретизації','enum',['lanczos','isce2_table']],
      ['half_width','Півширина ядра','int'],['esd_minimum_coherence','Мінімальна когерентність ESD','number'],
      ['esd_minimum_samples','Мінімум відліків ESD','int']],
    interferogram:[['looks','Кількість усереднень (два числа)','intpair'],['coherence_window','Вікно когерентності (два числа)','intpair'],
      ['coherence_estimator','Оцінка когерентності','enum',['amplitude_weighted','isce2_phase_only']],
      ['minimum_valid_fraction','Мінімальна частка валідних даних','number'],['minimum_output_fraction','Мінімальна частка виходу','number']],
    filter:[['filter_alpha','Коефіцієнт фільтра Goldstein','number'],['filter_block_size','Розмір блока фільтра, пікселі','int']],
    pairUnwrap:[['unwrap_method','Алгоритм розгортання','enum',['icu_tiled','icu','quality_guided']],
      ['unwrap_minimum_coherence','Мінімальна когерентність','number'],['unwrap_overlap','Перекриття тайлів, пікселі','int']],
    selection:[['selection.amplitude_dispersion_max','Максимальна дисперсія амплітуди','number'],
      ['selection.coherence_min','Мінімальна часова когерентність PS','number'],['selection.min_observations','Мінімум спостережень','int'],
      ['selection.fdr','Частка хибних відкриттів','number'],['selection.spatial_radius_m','Радіус сусідства, м','number'],
      ['selection.filter_backend','Просторовий фільтр відбору','enum',['knn','clap']],
      ['selection.filter_grid_size_m','Крок сітки фільтра, м','number'],['selection.filter_low_pass_wavelength_m','Довжина хвилі фільтра, м','number']],
    unwrap:[['unwrap_backend','Спосіб розгортання','enum',['spatial','space_time']],
      ['unwrap.max_iterations','Максимум ітерацій','int'],['unwrap.closure_tolerance_rad','Допуск замикання, рад','number'],
      ['space_time.max_gap_days','Максимальний часовий розрив, дні','number'],['space_time.temporal_neighbors','Часових сусідів','int'],
      ['space_time.temporal_cycle_tolerance_rad','Допуск часового замикання, рад','number'],
      ['space_time.cycle_policy','Обробка суперечливих циклів','enum',['reject','l1_consensus']],
      ['network_neighbors','Сусідів у мережі','int'],['max_edge_length_m','Максимальна довжина ребра, м','number']],
    estimation:[['estimation.estimate_dem','Оцінювати похибку висоти','bool'],['estimation.annual_motion','Річна складова руху','bool'],
      ['estimation.robust_iterations','Ітерації робастного оцінювання','int'],['estimation.max_condition_number','Граничне число обумовленості','number'],
      ['estimation.orbital_ramp','Орбітальний тренд','enum',['none','plane']]],
    aps:[['estimation.aps_enabled','Оцінювати атмосферну складову APS','bool'],['estimation.aps_spatial_sigma_m','Просторовий масштаб APS, м','number'],
      ['estimation.aps_temporal_sigma_days','Часовий масштаб APS, дні','number'],['estimation.aps_neighbors','Сусідів APS','int']],
    sbasMask:[['mask_policy','Правило маски','enum',['auto','explicit','components','finite_declared']],
      ['coherence_min','Мінімальна когерентність','number'],['correction_files','Файли поправок, по одному в рядку','lines']],
    invert:[['max_condition','Граничне число обумовленості','number'],['tile_rows','Рядків у блоці','int'],
      ['tile_columns','Стовпців у блоці','int'],['solver_max_iterations','Ліміт ітерацій','int'],
      ['solver_backend','Розв’язувач','enum',['auto','dense','sparse']],['store_residuals','Зберігати залишки','bool'],
      ['store_covariance','Зберігати коваріацію','bool'],['max_solver_bytes','Ліміт пам’яті розв’язувача, байти','int'],
      ['max_covariance_solves','Ліміт розрахунків коваріації','int']]
  };
  const extraParameters={
    terrain:[['terrain_max_samples_per_ray','Ліміт відліків променя','int']],
    coregOptions:[['tile_rows','Рядків у тайлі','int'],['memory_limit_mb','Ліміт пам’яті, MiB','int'],
      ['esd_maximum_shift','Максимальний зсув ESD','number'],['esd_range_step','Крок ESD за дальністю','int'],
      ['esd_azimuth_step','Крок ESD за азимутом','int'],['esd_maximum_samples','Ліміт відліків ESD','int'],
      ['esd_maximum_iterations','Ліміт ітерацій ESD','int']],
    pairUnwrap:[['max_unwrap_pixels','Ліміт пікселів розгортання','int'],['unwrap_tile_shape','Розмір тайла, рядки й стовпці','intpair'],
      ['unwrap_minimum_overlap_samples','Мінімум відліків перекриття','int']],
    selection:[['selection.neighbors','Сусідів','int'],['selection.spatial_sigma_m','Просторовий масштаб, м','number'],
      ['selection.max_iterations','Ітерації відбору','int'],['selection.dem_error_max_m','Максимальна похибка DEM, м','number'],
      ['selection.dem_grid_step_m','Крок сітки DEM, м','number'],['selection.null_samples','Вибірок нульової моделі','int'],
      ['selection.min_separation_m','Мінімальна відстань, м','number'],['selection.seed','Початкове зерно','int'],
      ['selection.min_support_neighbors','Мінімум сусідів','int'],['selection.min_neighbor_resultant','Мінімальна результуюча','number'],
      ['selection.convergence_tolerance','Допуск збіжності','number'],['selection.null_profile_quantization_rad_per_m','Крок квантування, рад/м','number'],
      ['selection.null_profile_limit','Ліміт профілів','int'],['selection.fdr_method','Метод FDR','enum',['by','bh']],
      ['selection.fit_batch_points','Точок у пакеті','int'],['selection.max_grid_points','Ліміт точок сітки','int']],
    unwrap:[['unwrap.robust_scale_rad','Робастний масштаб, рад','number'],['unwrap.min_component_size','Мінімальний розмір компонента','int'],
      ['unwrap.max_ambiguous_fraction','Максимальна частка неоднозначних','number'],['unwrap.near_pi_margin_rad','Відступ від π, рад','number'],
      ['unwrap.solver_tolerance','Допуск розв’язувача','number'],['unwrap.solver_max_iterations','Ітерації розв’язувача','int'],
      ['space_time.require_spatial_redundancy','Просторова надлишковість','bool'],['space_time.require_temporal_redundancy','Часова надлишковість','bool'],
      ['space_time.max_spatial_refinements','Просторові уточнення','int'],['space_time.max_temporal_links','Ліміт часових зв’язків','int'],
      ['space_time.max_working_memory_mb','Ліміт пам’яті, MiB','number'],['space_time.max_rejected_link_fraction','Частка відхилених зв’язків','number'],
      ['space_time.min_consensus_dual_margin','Мінімальний запас консенсусу','number']],
    estimation:[['estimation.huber_k','Коефіцієнт Г’юбера','number'],['estimation.min_observations','Мінімум спостережень','int']],
    aps:[['estimation.aps_min_temporal_neighbors','Мінімум часових сусідів','int'],['estimation.aps_min_spatial_neighbors','Мінімум просторових сусідів','int'],
      ['estimation.aps_max_sigma_distance','Максимальна відстань у сигмах','number']],
    resources:[['max_working_memory_mb','Ліміт робочої пам’яті, MiB','int'],['min_selected_points','Мінімум точок PS','int'],
      ['max_geometry_model_error_rad','Максимальна похибка моделі геометрії, рад','number']],
    invert:[['max_header_bytes','Ліміт заголовка, байти','int'],['max_covariance_bytes','Ліміт коваріації, байти','int'],
      ['max_input_bytes','Ліміт входу, байти','int'],['max_output_bytes','Ліміт виходу, байти','int']]
  };
  const allParameters=id=>[...(parameterGroups[id]||[]),...(extraParameters[id]||[])];
  const paramGet=(obj,path)=>path.split('.').reduce((v,k)=>v?.[k],obj);
  function paramSet(obj,path,value){
    const keys=path.split('.');let target=obj;
    for(const key of keys.slice(0,-1))target=target[key]??={};
    if(value===undefined)delete target[keys.at(-1)];else target[keys.at(-1)]=value;
  }
  function parameterObjects(store,kind) {
    if(store==='pair')return [JSON.parse(valueOf('guided-pair-parameters')||'{}')];
    if(kind.startsWith('safe_')){
      try{return Object.values(JSON.parse(valueOf('bursts')||'{}')).map(b=>b.parameters).filter(Boolean);}catch{return [];}
    }
    return [JSON.parse(valueOf('guided-'+store+'-parameters')||'{}')];
  }
  function parameterEditor(parent,card,kind) {
    const store=card.store, entries=allParameters(card.params);
    let objects=parameterObjects(store,kind);
    if(!objects.length){parent.append(el('small',setupText('Спочатку підготуйте burst у блоці опорних даних.','Prepare burst reference settings first.')));return;}
    const perBurst=store!=='pair'&&kind.startsWith('safe_');
    const keys=perBurst?Object.keys(JSON.parse(valueOf('bursts')||'{}')):[];
    const scopeKey=[window.sarvexActiveProjectId,window.sarvexDraftTabs?.active(),kind,card.id].join(':');
    let scope=parameterScopes.get(scopeKey)||'';if(scope&&!keys.includes(scope))scope='';
    if(perBurst&&keys.length>1){
      const row=el('label',undefined,'processing-field'), select=el('select');
      for(const key of ['',...keys]){const o=el('option',key?'burst '+key:setupText('Усі burst','All bursts'));o.value=key;select.append(o);}
      select.value=scope;select.onchange=()=>{parameterScopes.set(scopeKey,select.value);lastRender='';render();};
      row.append(el('span',setupText('Застосувати до','Apply to')),select);parent.append(row);
    }
    if(scope)objects=objects.filter((_,i)=>keys[i]===scope);
    parent.append(el('small',perBurst?
      (scope?setupText('Зміни застосовуються до вибраного burst.','Changes apply to the selected burst.'):
        setupText('Зміни застосовуються до всіх burst. Порожнє поле використовує типове значення рушія.','Changes apply to all bursts. Empty fields use engine defaults.')):
      setupText('Порожнє поле використовує типове значення рушія.','Empty fields use engine defaults.')));
    let extras;
    for(const [index,[path,label,type,options]] of entries.entries()){
      const backend=paramGet(objects[0],'unwrap_backend')||'spatial';
      if(card.params==='coregOptions' && path.startsWith('esd_') && valueOf('coregistration')!=='esd')continue;
      if(card.params==='unwrap' && ((path.startsWith('space_time.') && backend!=='space_time') ||
          (path.startsWith('unwrap.') && backend==='space_time')))continue;
      const row=el('label',undefined,'processing-field');row.append(el('span',tr(label,path)));
      const control=el(type==='bool'||type==='enum'?'select':type==='lines'?'textarea':'input');control.dataset.field='parameter:'+path;
      if(control.tagName==='SELECT'){
        const empty=el('option',setupText('Типове значення рушія','Engine default'));empty.value='';control.append(empty);
        for(const v of (type==='bool'?['true','false']:options)){const o=el('option',v==='true'?setupText('Так','Yes'):v==='false'?setupText('Ні','No'):v);o.value=v;control.append(o);}
      }else if(type==='lines'){control.rows=3;}
      else if(type==='intpair'){control.type='text';control.placeholder=setupText('Типове значення рушія','Engine default');}
      else{control.type='number';control.step=type==='int'?'1':'any';control.placeholder=setupText('Типове значення рушія','Engine default');}
      const values=objects.map(obj=>paramGet(obj,path));
      if(values.every(v=>JSON.stringify(v)===JSON.stringify(values[0])) && values[0]!=null)control.value=type==='lines'?values[0].join('\n'):String(values[0]);
      else if(values.some(v=>v!==values[0]))control.title=setupText('Значення burst відрізняються','Burst values differ');
      control.addEventListener('input',()=>control.setCustomValidity(''));
      control.onchange=()=>{
        if(!control.reportValidity())return;
        const raw=control.value.trim();
        if(type==='intpair' && raw && (!/^\d+\s*,\s*\d+$/.test(raw)||raw.split(',').some(n=>Number(n)<1))){
          control.setCustomValidity(setupText('Введіть два додатні цілі числа через кому.','Enter two positive integers separated by a comma.'));control.reportValidity();return;
        }
        control.setCustomValidity('');
        const value=raw===''?undefined:type==='bool'?raw==='true':type==='enum'?raw:type==='lines'?raw.split(/\r?\n/).map(s=>s.trim()).filter(Boolean):type==='intpair'?raw.split(',').map(Number):Number(raw);
        if(typeof value==='number'&&!Number.isFinite(value))return;
        if(store!=='pair'&&kind.startsWith('safe_')){
          const bursts=JSON.parse(valueOf('bursts')||'{}');
          for(const [key,burst] of Object.entries(bursts)){if(scope&&key!==scope)continue;burst.parameters??={};paramSet(burst.parameters,path,value);}
          byId('bursts').value=JSON.stringify(bursts);notifyForm('bursts');
        }else{
          const id='guided-'+store+'-parameters', obj=JSON.parse(valueOf(id)||'{}');paramSet(obj,path,value);
          byId(id).value=JSON.stringify(obj);notifyForm(id);
        }
        if(path==='unwrap_backend'){forceSetupRender=true;lastRender='';setTimeout(render,0);}
      };
      row.append(control);
      if(index>=(parameterGroups[card.params]||[]).length){
        if(!extras){extras=el('details',undefined,'processing-burst');extras.append(el('summary',setupText('Додаткові параметри','Additional parameters')));parent.append(extras);}
        extras.append(row);
      } else parent.append(row);
    }
  }
  function setupPlan(kind) {
    const safe = kind.startsWith('safe_'), ps = method(kind) === 'PS-InSAR';
    const nonempty = (...ids) => ids.every(id=>!!valueOf(id));
    const burstValid = () => { try { const b=JSON.parse(valueOf('bursts')||'{}'); return b && Object.keys(b).length>0 && Object.values(b).every(x=>x?.parameters && (ps ? x.parameters.reference_point_id != null && x.points?.stride : x.parameters.reference_pixel?.every(v=>Number.isInteger(v)&&v>=0) && x.parameters.reference_epoch != null && x.parameters.uncertainty_mode)); } catch { return false; } };
    const burstValidSelection=()=>{try{return Object.keys(JSON.parse(valueOf('bursts')||'{}')).length>0;}catch{return false;}};
    const params=(id,title,store=id)=>({id,title,fields:[],params:id,store,ready:()=>true});
    const psStages=()=>[
      params('selection',setupText('Відбір і фільтр точок PS','PS point selection and filtering'),'ps'),
      params('unwrap',setupText('Розгортання фази PS','PS phase unwrapping'),'ps'),
      params('estimation',setupText('Оцінювання руху й висоти','Motion and height estimation'),'ps'),
      params('aps',setupText('Атмосферні поправки APS','Atmospheric corrections (APS)'),'ps'),
      {id:'execution',title:setupText('Ресурси й режим PS','PS resources and mode'),fields:['ps-mode','tile-size','tile-halo','tile-points','merge-memory'],params:'resources',store:'ps',ready:()=>true}
    ];
    const sbasStages=()=>[...(safe?[params('sbasMask',setupText('Маска й поправки SBAS','SBAS mask and corrections'),'sbas')]:[]),
      params('invert',setupText('Інверсія мережі SBAS','SBAS network inversion'),'sbas')];
    if (safe) return [
      {id:'sources', title:setupText('Робоча область і кореєстрація','Work area and coregistration'), fields:['label','reference-date','swath','safe-polarization','auto-precise-orbits'],
        ready:()=>sourceReady(kind) && (window.sarvexGetAcquisitions?.().length||0)>=(ps?4:2) && nonempty('swath','safe-polarization'), acquisitions:true},
      {id:'dem', title:setupText('Модель рельєфу та геометрія','Terrain model and geometry'), fields:['dem'], params:'terrain',store:'pair',ready:()=>nonempty('dem')},
      {id:'coreg', title:setupText('Суміщення знімків','Coregistration'), fields:['coregistration','esd-residual-tolerance','esd-prior'], params:'coregOptions',store:'pair',
        ready:()=>nonempty('coregistration') && (valueOf('coregistration')!=='esd' || (Number(valueOf('esd-residual-tolerance'))>0 && !!valueOf('esd-prior')))},
      params('interferogram',setupText('Інтерферограми й когерентність','Interferograms and coherence'),'pair'),
      params('filter',setupText('Фільтр інтерферограм','Interferogram filter'),'pair'),
      ...(!ps?[params('pairUnwrap',setupText('Розгортання фази IFG','IFG phase unwrapping'),'pair')]:[]),
      {id:'bursts', title:setupText('Опорні точки й параметри burst','Burst references and parameters'), fields:ps?[]:['sbas-connections'], bursts:true, ready:burstValid},
      ...(ps?psStages():sbasStages())
    ];
    return [
      {id:'input',title:setupText('Вхідний стек','Input stack'),fields:ps?['label','input']:['label','input','format'],ready:()=>nonempty('input')},
      {id:'reference',title:setupText('Опорна точка й епоха','Reference point and epoch'),
        fields:ps?['ref-point']:['ref-y','ref-x','ref-epoch','uncertainty','component-policy','coherence'],
        ready:()=>ps?nonempty('ref-point'):nonempty('ref-y','ref-x','ref-epoch','uncertainty','component-policy')},
      ...(ps?psStages():[{id:'sbas-options',title:setupText('Маска й поправки SBAS','SBAS mask and corrections'),
        fields:['mask-policy','corrections','tile-memory'],ready:()=>true},...sbasStages()])
    ];
  }
  function setupFields(card) {
    return card.fields.filter(key=>!['tile-size','tile-halo','tile-points','merge-memory'].includes(key) || valueOf('ps-mode')==='tiled')
      .filter(key=>!['esd-residual-tolerance','esd-prior'].includes(key) || valueOf('coregistration')==='esd');
  }
  function setupFraction(card,kind,done) {
    if(done)return 1;
    // Only count required inputs that can be observed. Parameter defaults need explicit confirmation.
    const filled=id=>!!valueOf(id);
    let checks=[];
    if(card.id==='sources') {
      const minimum=method(kind)==='PS-InSAR'?4:2;
      const acquisitions=window.sarvexGetAcquisitions?.().length||0;
      return (Math.min(acquisitions,minimum)/minimum + Number(filled('swath')) + Number(filled('safe-polarization')) + Number(sourceReady(kind)))/4;
    }
    if(card.id==='area')return Number(/^\d{8}$/.test(valueOf('reference-date')) && valueOf('bursts')!=='{}' && !!valueOf('bursts'));
    if(card.id==='input')checks=['input'];
    if(card.id==='reference')checks=method(kind)==='PS-InSAR'?['ref-point']:['ref-y','ref-x','ref-epoch','uncertainty','component-policy'];
    if(card.id==='dem')checks=['dem'];
    if(card.id==='coreg')checks=valueOf('coregistration')==='esd'?['coregistration','esd-residual-tolerance','esd-prior']:['coregistration'];
    return checks.length?checks.filter(filled).length/checks.length:0;
  }
  function tileFill(node,fraction) {
    if(typeof fraction!=='number'||!Number.isFinite(fraction))return;
    const percent=Math.round(Math.max(0,Math.min(1,fraction))*100);
    node.style.setProperty('--tile-progress',percent+'%');
    node.dataset.progress=String(percent);
  }
  function setupSignature(card) {
    let references=null;
    if(card.bursts)try{references=Object.entries(JSON.parse(valueOf('bursts')||'{}')).map(([id,b])=>
      [id,b.parameters?.reference_point_id,b.parameters?.reference_pixel,b.parameters?.reference_epoch,b.parameters?.uncertainty_mode,b.points]);}catch{references=valueOf('bursts');}
    const params=card.params?parameterObjects(card.store,byId('kind').value).map(obj=>
      allParameters(card.params).map(([path])=>[path,paramGet(obj,path)])):null;
    if(card.id==='area'){
      let indices=[];try{indices=Object.keys(JSON.parse(valueOf('bursts')||'{}')).sort();}catch{}
      return JSON.stringify([valueOf('reference-date'),valueOf('swath'),valueOf('safe-polarization'),indices]);
    }
    return JSON.stringify([card.id==='sources'?valueOf('coreg-stage'):null,card.id==='coreg'?valueOf('pixel-roi'):null,card.fields.map(id=>[id,valueOf(id)]),card.acquisitions?window.sarvexGetAcquisitions?.():null,references,params]);
  }
  function resetSetupFrom(index) {
    setupDone = setupDone.slice(0,index); setupOpen = Math.min(setupOpen,index);
  }
  function syncSetup(cards,kind) {
    const identity = (window.sarvexActiveProjectId || '')+':'+(window.sarvexDraftTabs?.active()||'')+':'+kind;
    if (setupProject!==identity) {
      if(setupProject)setupHistory.set(setupProject,{done:setupDone.slice(),signatures:setupSignatures.slice(),open:setupOpen});
      const previous=setupHistory.get(identity);setupProject=identity;
      setupDone=previous?.done||[];setupSignatures=previous?.signatures||[];setupOpen=previous?.open??-1;
    }
    const signatures=cards.map(setupSignature);
    const changed=signatures.findIndex((s,i)=>setupSignatures[i]!==undefined && setupSignatures[i]!==s);
    if (changed>=0 && changed<setupDone.length) resetSetupFrom(changed);
    setupSignatures=signatures;
  }
  // Associate only codes whose owning settings block is known.
  const issueBlocks={
    REFERENCE_DATE:'sources', ACQUISITION_EPOCH_DUPLICATE:'sources',
    PRECISE_ORBIT_PREFLIGHT_DEFERRED:'sources', BURSTS_INVALID:'bursts',
    ESD_PRIOR_MISSING:'coreg', ESD_OVERLAP_REQUIRED:'coreg',
    PS_TILE_MEMORY_LIMIT:'execution', PS_TILE_MERGE_MEMORY_LIMIT:'execution'
  };
  function blockIssue(id) {
    const issues=validation?.blocking_issues||[], warnings=validation?.warnings||[];
    if(validation && !validation.ready && issues.some(issue=>issueBlocks[issue?.code]===id))return 'failed';
    const attempted=setupWarnings.get(setupProject);
    if(attempted?.has(id))return 'warning';
    if(warnings.some(issue=>issueBlocks[issue?.code]===id))return 'warning';
    return '';
  }
  function notifyForm(id) {
    byId(id)?.dispatchEvent(new Event('input',{bubbles:true}));
    byId(id)?.dispatchEvent(new Event('change',{bubbles:true}));
  }
  function burstEditor(parent,kind) {
    const ps=method(kind)==='PS-InSAR', source=byId('bursts');
    let bursts;
    try {bursts=JSON.parse(source.value||'{}'); if (!bursts || Array.isArray(bursts) || typeof bursts!=='object') throw Error();}
    catch {parent.append(el('p',setupText('Виправте JSON burst у модулі 02.','Fix burst JSON in section 02.'),'processing-error'));return;}
    if(sourceReady(kind) && !Object.keys(bursts).length)
      parent.append(el('p',setupText('У звіті немає індексів burst. Потрібен набір із повним структурним звітом.','The report has no burst indices. A set with a complete structural report is required.'),'processing-error'));
    const save = () => {source.value=JSON.stringify(bursts,null,2);notifyForm('bursts');};
    const index=el('input'); index.type='number';index.min='0';index.step='1';index.dataset.field='burst-index';index.placeholder=setupText('Індекс burst','Burst index');
    if(!sourceReady(kind)) parent.append(index,button(setupText('Додати burst','Add burst'),()=>{
      if (index.value==='' || !index.checkValidity()) return;
      const key=String(Number(index.value)); if (key in bursts) return;
      bursts[key]=ps?{parameters:{},points:{window:null,stride:[1,1]}}:{parameters:{}}; save();
    }));
    for (const [key,entry] of Object.entries(bursts)) {
      const group=el('div',undefined,'processing-burst');group.append(el('strong','burst '+key));
      const add=(label,value,type,update)=>{
        const row=el('label',undefined,'processing-field');row.append(el('span',label));
        const control=el(type==='select'?'select':'input');control.dataset.field='burst:'+key+':'+label;
        if (type==='select') for(const [v,t] of [['',setupText('Оберіть','Choose')],['residual_iid',setupText('За залишками','Residuals')],['provided',setupText('Надана коваріація','Provided covariance')],['none',setupText('Лише зміщення','Displacement only')]]) {const option=el('option',t);option.value=v;control.append(option);}
        else {control.type=type; if(type==='number'){control.min='0';control.step='1';}}
        control.value=value??'';control.onchange=()=>{if(control.checkValidity()){update(control.value);save();}};row.append(control);group.append(row);
      };
      const p=entry.parameters??={};
      if(ps) add(setupText('ID опорної точки','Reference point ID'),p.reference_point_id,'text',v=>{if(v==='')delete p.reference_point_id;else p.reference_point_id=v;});
      else {
        add(setupText('Опорний рядок','Reference row'),p.reference_pixel?.[0],'number',v=>{p.reference_pixel??=[null,null];p.reference_pixel[0]=v===''?null:Number(v);});
        add(setupText('Опорний стовпець','Reference column'),p.reference_pixel?.[1],'number',v=>{p.reference_pixel??=[null,null];p.reference_pixel[1]=v===''?null:Number(v);});
        add(setupText('Опорна епоха або індекс','Reference epoch or index'),p.reference_epoch,'text',v=>{if(v==='')delete p.reference_epoch;else p.reference_epoch=v==='0'?0:v;});
        add(setupText('Невизначеність','Uncertainty'),p.uncertainty_mode,'select',v=>{if(v)p.uncertainty_mode=v;else delete p.uncertainty_mode;});
      }
      if(!sourceReady(kind)) group.append(button(setupText('Вилучити burst','Remove burst'),()=>{delete bursts[key];save();}));parent.append(group);
    }
  }
  function renderSetup(steps,kind) {
    if(document.querySelector('.prep-dialog[open]')) return true;
    const choice=valueOf('guided-method-choice');
    const chosen=choice==='ps'||choice==='sbas';
    const matching=chosen && (choice==='ps' ? method(kind)==='PS-InSAR' : method(kind)==='SBAS');
    const selector=el('div',undefined,'processing-method');
    const methodSelect=el('select'), sourceSelect=el('select');
    sourceSelect.dataset.setup='source';
    const addOptions=(select,items,value)=>{for(const [v,t] of items){const o=el('option',t);o.value=v;select.append(o);}select.value=value;};
    addOptions(methodSelect,[['ps','PS-InSAR'],['sbas','SBAS']],method(kind)==='PS-InSAR'?'ps':'sbas');
    const source=kind.startsWith('safe_')?'safe':kind.startsWith('scene_')?'scene':'prepared';
    addOptions(sourceSelect,[['safe',setupText('Sentinel-1 SAFE','Sentinel-1 SAFE')],['prepared',setupText('Готовий стек','Prepared stack')],['scene',setupText('Зведена зона','Combined area')]],source);
    const change=()=>{const k=methodSelect.value, s=sourceSelect.value;byId('kind').value=s==='prepared'?k:s+'_'+k;byId('kind').dispatchEvent(new Event('change',{bubbles:true}));};
    methodSelect.onchange=()=>{
      const next=source==='prepared'?methodSelect.value:source+'_'+methodSelect.value, id=valueOf('project-asf-source');
      if(source==='safe' && id && projectStacks().some(job=>job.id===id)) useProjectStack(id,next);
      else {byId('kind').value=next;notifyForm('kind');}
    };
    sourceSelect.onchange=change;
    const methodPanel=button('',()=>{
      methodPickerOpen=true;lastRender='';render();
    },'processing-module'+(matching?' configured':' available next'));
    methodPanel.dataset.methodStage='true';
    methodPanel.dataset.help=setupText('Виберіть PS-InSAR для аналізу стійких розсіювачів або SBAS для мережі інтерферограм.',
      'Choose PS-InSAR for persistent scatterers or SBAS for an interferogram network.');

    methodPanel.append(el('span',setupText('Метод','Method'),'processing-module-category'),
      el('span','01','processing-number'),el('strong',matching?(choice==='ps'?'PS-InSAR':'SBAS'):setupText('Оберіть метод','Select a method')),
      el('small',matching?setupText('✓ Обрано','✓ Selected'):setupText('Натисніть для вибору','Click to select')));
    const methodGroup=()=>{
      const group=el('section',undefined,'processing-module-group processing-method-group');
      const tiles=el('div',undefined,'processing-group-tiles');
      tiles.append(methodPanel);group.append(el('h4',setupText('Метод','Method')),tiles);
      return group;
    };
    if(methodPickerOpen){
      const choices=el('div',undefined,'processing-method-tiles');
      for(const [value,title,description] of [
        ['ps','PS-InSAR',setupText('Стійкі розсіювачі','Persistent scatterers')],
        ['sbas','SBAS',setupText('Мережа інтерферограм','Interferogram network')]
      ]){
        const tile=button('',()=>{
          methodPickerOpen=false;closeStage();
          byId('guided-method-choice').value=value;notifyForm('guided-method-choice');
          if(!technicalVisible && source!=='safe'){
            byId('kind').value='safe_'+value;notifyForm('kind');
          }else if(methodSelect.value!==value){methodSelect.value=value;methodSelect.onchange();}
          setupOpen=technicalVisible?-1:0;stageRequested=!technicalVisible;
          lastRender='';render();
        },'processing-method-tile'+(choice===value?' selected':''));
        tile.dataset.methodChoice=value;tile.setAttribute('aria-pressed',String(choice===value));
        tile.append(el('strong',title),el('small',description));choices.append(tile);
      }
      presentStage(setupText('Вибір методу','Select method'),choices);
    }
    if(!technicalVisible && source!=='safe'){
      setTimeout(()=>{if(!window.sarvexProcessingTechnical && !byId('kind').value.startsWith('safe_')){
        byId('kind').value='safe_'+methodSelect.value;notifyForm('kind');
      }},0);
      const firstRow=el('div',undefined,'processing-module-board');firstRow.append(methodGroup());steps.append(firstRow);
      return true;
    }
    if(!matching){
      const firstRow=el('div',undefined,'processing-module-board');firstRow.append(methodGroup());steps.append(firstRow);
      return true;
    }
    let sourceControls=null;
    const selectors=[];
    selectors.push([setupText('Вхідні дані','Input source'),sourceSelect]);
    for(const [label,control] of selectors) {const row=el('label',undefined,'processing-field');row.append(el('span',label),control);selector.append(row);}
    const inputOptions=el('details',undefined,'processing-burst processing-input-options');
    inputOptions.append(el('summary',setupText('Джерело даних і JSON','Input source and JSON')),selector);
    inputOptions.open=inputOptionsOpen || !!byId('use-json')?.checked;
    inputOptions.addEventListener('toggle',()=>{if(inputOptions.isConnected)inputOptionsOpen=inputOptions.open;});
    const timeoutField=draftField('timeout');if(timeoutField)inputOptions.append(timeoutField);
    if(source==='safe'){const policy=optionalField('qualification-policy',setupText('Файл політики перевірки','Qualification policy file'));if(policy)inputOptions.append(policy);}
    const protocol=el('details',undefined,'processing-burst');
    protocol.append(el('summary',setupText('Протокол порівняння','Comparison protocol')));
    for(const [id,label] of [['preregister-validation','Зафіксувати протокол до запуску'],['validation-protocol-id','ID протоколу'],
      ['validation-policy-input','Числова політика · JSON'],['validation-plan-input','План порівняння · JSON']]) {
      const field=optionalField(id,setupText(label,label));if(field)protocol.append(field);
    }
    protocol.append(button(setupText('Оновити шаблон за методом','Refresh method template'),()=>{
      byId('refresh-validation-plan')?.click();lastRender='';render();
    }));inputOptions.append(protocol);
    if(technicalVisible && selectors.length) steps.append(inputOptions);
    if (source==='safe') {
      const stacks=projectStacks(), current=valueOf('project-asf-source');
      const row=el('label',undefined,'processing-field'), picker=el('select');
      const empty=el('option',setupText('Локальні SAFE','Local SAFE files'));empty.value='';picker.append(empty);
      for(const job of stacks){const option=el('option',job.label || job.id);option.value=job.id;picker.append(option);}
      picker.value=stacks.some(job=>job.id===current)?current:'';
      picker.disabled=!stacks.length || busy;
      picker.onchange=()=>{
        if(picker.value)useProjectStack(picker.value,'safe_'+methodSelect.value);
        else if(current){byId('project-asf-source').value='';byId('project-asf-epochs').value='[]';clearAreaSelection();lastRender='';render();}
      };
      row.append(el('span',setupText('Завантажені знімки проекту','Downloaded project images')),picker);
      sourceControls=el('div',undefined,'processing-source-controls');
      const projectPanel=projectInputPanel(kind);if(projectPanel)sourceControls.append(projectPanel);
      sourceControls.applySelection=()=>projectPanel?.applySelection?.();
      if(stacks.length)sourceControls.append(row);
      if (technicalVisible && !sourceReady(kind)) {
        sourceControls.append(el('p',stacks.length?setupText('Оберіть набір знімків для обробки.','Select a set of images to process.'):
            setupText('Для обробки потрібні знімки різних дат одного набору.','Processing requires acquisitions from different dates in one set.'),'hint'));
          if(!stacks.length) sourceControls.append(button(setupText('До території та SAR','Go to territory and SAR'),()=>document.querySelector('[data-project-stage="data"]')?.click()));
        const key=(window.sarvexActiveProjectId||'')+':'+(stacks[0]?.id||'')+':'+methodSelect.value;
        if(stacks.length===1 && !current && !(window.sarvexGetAcquisitions?.().length) && autoImportAttempt!==key && !busy){
          autoImportAttempt=key;setTimeout(()=>useProjectStack(stacks[0].id,'safe_'+methodSelect.value),0);
        }
      }
      if(technicalVisible && sourceReady(kind))sourceControls.append(el('p',setupText('Перейдіть до вибору майстерзнімка й області.','Continue to master and area selection.'),'hint'));
    }
    {
      const advanced=el('details',undefined,'processing-burst');
      advanced.append(el('summary',setupText('Специфікація JSON','JSON specification')));
      const use=el('input');use.type='checkbox';use.checked=byId('use-json').checked;use.dataset.setup='use-json';use.disabled=source==='scene';
      const label=el('label',undefined,'processing-check');label.append(use,el('span',setupText('Використовувати JSON для запуску','Use JSON for this run')));advanced.append(label);
      use.onchange=()=>{byId('use-json').checked=use.checked;notifyForm('use-json');};
      const json=el('textarea');json.rows=10;json.spellcheck=false;json.dataset.field='specification';json.value=byId('specification').value;
      json.oninput=()=>{byId('specification').value=json.value;byId('specification').dispatchEvent(new Event('input',{bubbles:true}));};
      advanced.append(button(setupText('Оновити JSON із форми','Generate JSON from form'),()=>{
        byId('generate-json').click();json.value=byId('specification').value;
        byId('specification').dispatchEvent(new Event('input',{bubbles:true}));
      }),json);
      advanced.open=source==='scene'||byId('use-json').checked;inputOptions.append(advanced);
      if(byId('use-json').checked && ['ps','sbas'].includes(kind) && byId('specification').value.trim()) {
        for(const stage of (kind==='ps'?['select','unwrap','estimate','solve']:['invert'])) {
          const section=el('details',undefined,'processing-burst');section.append(el('summary',stepName(stage)));
          detailedSettings(section,stage,kind,null);steps.append(section);
        }
      }
    }
    if (source==='scene' || byId('use-json')?.checked) return true;
    const cards=setupPlan(kind);syncSetup(cards,kind);
    const preparation=source==='safe' && !!valueOf('coreg-stage');
    const pending=source==='safe'&&!window.sarvexPreparation.approved();
    const openMap=()=>{
      stageRequested=false;setupOpen=-1;
      if(!valueOf('coregistration')){byId('coregistration').value='geometry';notifyForm('coregistration');}
      window.sarvexPreparation.open(()=>{
      syncSetup(cards,kind);
      setupDone=[true,true,true];setupOpen=technicalVisible?3:-1;lastRender='';forceSetupRender=true;render();
      }, stageDialog?.open ? stageDialog : null);
    };
    if(preparation&&!pending&&setupDone.length<3)setupDone=[true,true,true];
    if(pending&&setupDone.length)resetSetupFrom(0);
    // Defaults require no separate confirmation. Reference settings still require input.
    if(!technicalVisible && source==='safe' && !pending && setupDone.length>=3){
      while(setupDone.length<cards.length && cards[setupDone.length].id!=='bursts' && cards[setupDone.length].ready())
        setupDone.push(true);
    }
    if(!technicalVisible && source==='safe' && !pending){
      const first=cards.findIndex(card=>!card.ready());
      setupDone=Array(first<0?cards.length:first).fill(true);
    }
    const fraction=setupDone.length/cards.length;
    const overview=el('section',undefined,'processing-overview');
    const overviewHead=el('div',undefined,'processing-overview-head');
    overviewHead.append(el('strong',setupText('Блоки налаштування','Setup blocks')),
      el('span',setupDone.length+' / '+cards.length+' · '+pct(fraction)+'%'));
    overview.append(overviewHead,bar(fraction,setupText('Готовність налаштувань','Setup readiness')),
      el('small',!technicalVisible && pending
        ? setupText('Виберіть майстерзнімок і область, перегляньте та підтвердьте суміщення. Після цього з’являться наступні етапи.','Select the master and area, review and confirm alignment to reveal the next stages.')
        : setupText('Етапи виконуються під час обробки після попередньої перевірки.','Stages run during processing after preflight.')));
    setupOpen=Math.min(setupOpen,cards.length-1);
    const board=el('div',undefined,'processing-module-board');
    const groups=[
      [setupText('Вхідні дані','Inputs'),['sources','area','input']],
      [setupText('Геометрія й опора','Geometry and reference'),['dem','coreg','coregOptions','reference']],
      [setupText('Радіолокаційні продукти','Radar products'),['interferogram','filter','pairUnwrap','bursts']],
      [setupText('Параметри методу','Method settings'),['selection','unwrap','estimation','aps','execution','sbas-options','sbasMask','invert']]
    ];
    for(const [title,ids] of groups) {
      const members=cards.map((item,i)=>({item,i})).filter(({item,i})=>ids.includes(item.id) &&
          (technicalVisible ? (!preparation||!pending||i<3) :
            (source==='safe' ? (item.id==='sources'||(!pending && (item.id==='bursts'||!!guidedDescriptions[item.id]))) : true)));
      if(!members.length) continue;
      const group=el('section',undefined,'processing-module-group');
      const tiles=el('div',undefined,'processing-group-tiles');
      group.append(el('h4',title),tiles);
      for(const {item,i} of members) {
        if(item.ready())setupWarnings.get(setupProject)?.delete(item.id);
        const issue=blockIssue(item.id);
        const done=i<setupDone.length, available=i<=setupDone.length;
        const row=button('',()=>{
          methodPickerOpen=false;setupOpen=i;stageRequested=true;lastRender='';render();
        },'processing-module '+
          (issue==='failed'?'failed':issue==='warning'?'warning':done?'configured':available?'available next':'waiting')+(setupOpen===i?' selected':''));
        if(item.id==='sources')row.dataset.preparation='true';
        const help={
          sources:setupText('Виберіть знімки з папки проекту, майстерзнімок і робочу область. Перевірте кореєстрацію на карті.',
            'Select project images, the master and work area. Review coregistration on the map.'),
          bursts:setupText('Задайте опорні точки для аналізу зміщень у вибраній області.',
            'Set reference points for displacement analysis in the selected area.')
        }[item.id];
        row.dataset.help=help || (guidedDescriptions[item.id] ? tr(...guidedDescriptions[item.id]) :
          setupText('Відкрийте налаштування блоку «','Open settings for “')+item.title+
          setupText('».','”.'));
        const readiness=setupFraction(item,kind,done);
        tileFill(row,readiness);
        row.setAttribute('aria-pressed',String(setupOpen===i));
        row.append(el('span',title,'processing-module-category'),el('span',String(i+2).padStart(2,'0'),'processing-number'),el('strong',
          !technicalVisible && item.id==='sources' ? setupText('Дані й робоча область','Data and work area') :
          !technicalVisible && item.id==='bursts' ? setupText('Опорні точки','Reference points') : item.title),
          el('small',issue==='failed'?setupText('✕ Перевірку не пройдено','✕ Check failed'):issue==='warning'?setupText('⚠ Потрібна увага','⚠ Needs attention'):done?setupText('✓ Налаштовано','✓ Configured'):available?setupText('● Наступний крок','● Next step'):setupText('○ Очікує підтвердження','○ Awaiting confirmation')));
        if(!done && readiness>0)row.append(el('small',setupText('Заповнення · ','Inputs filled · ')+pct(readiness)+'%','processing-tile-percent'));
        tiles.append(row);
      }
      board.append(group);
    }
    board.prepend(methodGroup());overview.append(board);steps.prepend(overview);
    cards.forEach((item,i)=>{
      const available=i<=setupDone.length, done=i<setupDone.length;
      if(setupOpen!==i) return;
      const card=el('section',undefined,'processing-step setup-step active');
      const heading=el('div',undefined,'processing-editor-heading');
      heading.append(el('span',String(i+2).padStart(2,'0'),'processing-number'),el('strong',item.title),
        el('span',done?setupText('✓ Налаштовано','✓ Configured'):setupText('Налаштування','Settings'),'processing-status'),
        button(setupText('Закрити','Close'),()=>{setupOpen=-1;lastRender='';render();}));
      card.append(heading);
      const body=el('div',undefined,'processing-settings');
      if(item.id==='sources' && sourceControls){
        body.append(sourceControls);
        const areaStep=el('section',undefined,'processing-area-step');
        areaStep.append(el('strong',setupText('Робоча область і кореєстрація','Work area and coregistration')),
          el('small',setupText('Уточніть прямокутник на карті, потім запустіть і перевірте суміщення.',
            'Refine the rectangle on the map, then run and review alignment.')));
        const mapButton=button(setupText('Уточнити область на карті','Refine area on map'),()=>{
          if(sourceControls?.applySelection?.()===false){
            feedback.textContent=setupText('Виберіть знімки для обробки.','Select images for processing.');return;
          }
          if(sourceReady(window.sarvexProcessing.getDraftPlan().kind))openMap();
          else feedback.textContent=setupText('Виберіть щонайменше два знімки різних дат.','Select at least two acquisitions from different dates.');
        },'primary');
        const feedback=el('small','','processing-warning');feedback.setAttribute('role','status');
        areaStep.append(mapButton,feedback);body.append(areaStep);
        if(preparation&&pending)body.append(el('small',setupText('Поверніться на карту, щоб підтвердити суміщення.','Reopen the map to confirm alignment.')));
      }
      if(item.acquisitions && technicalVisible) {
        const items=window.sarvexGetAcquisitions?.()||[];
        const inventory=el('details',undefined,'processing-burst');
        inventory.append(el('summary',setupText('Знімки SAFE','SAFE images')+' · '+items.length));
        for(const [n,a] of items.entries()){
          const row=el('div',undefined,'processing-acquisition'), actions=el('div',undefined,'processing-actions');
          row.append(el('small',a.safe),el('small',a.orbit||setupText('Орбіта з SAFE або окремий EOF','Orbit from SAFE or separate EOF')));
          actions.append(button(setupText('Вибрати EOF','Select EOF'),()=>window.sarvexBrowseFile?.(path=>{const next=items.map((x,j)=>j===n?{...x,orbit:path}:x);window.sarvexSetAcquisitions?.(next);notifyForm('reference-date');})));
          if(!projectSourceReady(kind))actions.append(button(setupText('Вилучити','Remove'),()=>{const next=items.filter((_,j)=>j!==n);window.sarvexSetAcquisitions?.(next);notifyForm('reference-date');}));
          row.append(actions);inventory.append(row);
        }
        if(items.length) body.append(inventory);
        if(!projectSourceReady(kind))body.append(button(setupText('Додати SAFE або ZIP','Add SAFE or ZIP'),()=>byId('add-safe')?.click()));
        body.append(el('small',setupText('Додайте щонайменше два різні знімки.','Add at least two distinct acquisitions.')));
      }
      if(technicalVisible || source!=='safe')
        for(const key of setupFields(item)){const field=draftField(key);if(field)body.append(field);}
      if(item.params && (technicalVisible || source!=='safe'))parameterEditor(body,item,kind);
      if(!technicalVisible && source==='safe' && guidedDescriptions[item.id]){
        body.append(el('p',tr(...guidedDescriptions[item.id])),
          el('small',setupText('Типові параметри застосуються під час обробки. Для ручного налаштування натисніть F5.','Engine defaults apply during processing. Press F5 for manual settings.')));
      }
      if(item.id==='sbasMask')body.append(el('small',setupText('Поправки SBAS надаються файлами. Оцінювання APS у цьому маршруті не виконується.','SBAS corrections are supplied as files. This workflow does not estimate APS.')));
      if(item.id==='aps')body.append(el('small',setupText('APS оцінюється за залишками моделі PS. Когерентність відбору задається в блоці відбору точок.','APS is estimated from PS model residuals. Set the selection coherence threshold in the point selection block.')));
      if(blockIssue(item.id)==='failed' || blockIssue(item.id)==='warning') {
        const failed=blockIssue(item.id)==='failed';
        const issues=(failed?validation?.blocking_issues:validation?.warnings)||[];
        for(const issue of issues.filter(x=>issueBlocks[x?.code]===item.id))
          body.append(el('p',issue.message||issue.code,failed?'processing-error':'processing-warning'));
        if(setupWarnings.get(setupProject)?.has(item.id))body.append(el('p',setupText('Заповніть обов’язкові поля цього блоку.','Complete the required fields in this block.'),'processing-warning setup-warning'));
      }
      if(item.id==='coreg' && kind.startsWith('safe_')) window.sarvexCoreg.editor(body);
      if(item.id==='dem') body.append(el('small',setupText('Рушій використовує надану DEM. Окреме створення DEM у цьому маршруті недоступне.','The engine uses the supplied DEM. Standalone DEM generation is unavailable in this workflow.')));
      if(item.id==='coreg') body.append(el('small',setupText('Суміщення виконується під час обробки відносно обраного майстерзнімка. Для ESD потрібні окремі перевірені дані зміщення.','Coregistration runs during processing against the selected master. ESD requires separately verified shift evidence.')));
      if(item.bursts) burstEditor(body,kind);
      if(!done && !available) {
        body.append(el('small',setupText('Параметри можна редагувати зараз. Для підтвердження спочатку завершіть попередні блоки.','You can edit these settings now. Confirm earlier blocks first.')),
          button(setupText('До першого непідтвердженого блоку','Go to first unconfirmed block'),()=>{setupOpen=setupDone.length;lastRender='';render();}));
      }
      if(!done && available && !pending) body.append(button(setupText('Підтвердити й далі','Confirm and continue'),()=>{
        syncSetup(cards,kind);
        if(i>setupDone.length){lastRender='';render();return;}
        if (!item.ready()) {
          if(!setupWarnings.has(setupProject))setupWarnings.set(setupProject,new Set());
          setupWarnings.get(setupProject).add(item.id);lastRender='';render();return;
        }
        setupDone[i]=true;setupOpen=-1;closeStage();lastRender='';render();
        main.querySelector('.setup-step.active')?.scrollIntoView({block:'nearest'});
      },'primary'));
      card.append(body);
      presentStage(!technicalVisible && item.id==='sources' ? setupText('Дані й робоча область','Data and work area') :
        !technicalVisible && item.id==='bursts' ? setupText('Опорні точки','Reference points') : item.title,card);
    });
    if(setupDone.length===cards.length) steps.append(el('p',setupText('Налаштування заповнено. Виконайте попередню перевірку перед додаванням до черги.','Setup is complete. Run preflight before adding to the queue.'),'processing-ok'));
    return true;
  }
  function render() {
    if (!active() || !window.sarvexProcessing) return;
    const list = jobs(), job = current();
    if (selected !== 'draft' && !job) { selected = 'draft'; config = null; configId = null; }
    const workflow = job ? job.progress?.workflow : draft;
    const kind = job?.kind || window.sarvexProcessing.getDraftPlan().kind;
    const guided = !job && !kind.startsWith('scene_') && !byId('use-json')?.checked;
    const mode=JSON.stringify([selected,kind,guided]);
    if (guided) syncSetup(setupPlan(kind),kind);
    const chosen=valueOf('guided-method-choice');
    const methodReady=(chosen==='ps'&&method(kind)==='PS-InSAR')||(chosen==='sbas'&&method(kind)==='SBAS');
    const readyDefaults=!technicalVisible && kind.startsWith('safe_') && setupPlan(kind).every(card=>card.ready());
    const setupReady = methodReady && (byId('use-json')?.checked || !kind.startsWith('safe_') || (sourceReady(kind)&&window.sarvexPreparation.approved())) && (!guided || readyDefaults || setupDone.length === setupPlan(kind).length);
    const online = window.sarvexProcessing.isOnline?.() !== false;
    const signature = JSON.stringify([list.map(j=>[j.id,j.label,j.kind,j.state]),selected,workflow,kind,configId,validation,message,busy,online,logOpen,logText]);
    if (signature === lastRender) return;
    const restoreField=forceSetupRender && (main.contains(document.activeElement)||stageDialog?.contains(document.activeElement)) ? document.activeElement?.dataset.field : null;
    const caret=restoreField ? document.activeElement.selectionStart : null;
    if (mode===renderMode && (main.contains(document.activeElement)||stageDialog?.contains(document.activeElement)) &&
        (document.activeElement?.dataset.setup ||
          (!forceSetupRender && document.activeElement?.dataset.field))) return;
    renderMode=mode;
    forceSetupRender=false;
    lastRender = signature;
    const scroll = main.querySelector('.processing-steps')?.scrollTop || 0;
    renderQueue(list); main.replaceChildren();
    const head = el('header',undefined,'processing-head '+(job?'running-head':'draft-head'));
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
      if(job.kind==='safe_coreg'&&job.state==='COMPLETED'){
        head.append(el('small',tr('Суміщення готове. Підтвердьте його на карті відповідної чернетки.','Registration ready. Review it on the corresponding draft map.')));
      } else if (job.state === 'COMPLETED') {
        head.append(el('small',job.result?.products?.length ? tr('Продукти доступні в результатах.','Products are available in Results.') : tr('Продукти для перегляду не надано.','No viewable products supplied.')));
      }
    } else {
      head.append(el('p',draftSummary(kind),'processing-meta'));
      if (byId('use-json')?.checked) head.append(el('small',tr('Для запуску використовується JSON.','The run uses JSON.')));
    }
    const actions = el('div',undefined,'processing-actions');
    if (!job) {
      if (byId('use-json')?.checked) actions.append(button(tr('Редагувати JSON у методі','Edit JSON in method'),()=>document.querySelector('[data-project-stage="method"]')?.click()));
      const preflight=button(tr('Попередня перевірка','Preflight'),()=>action(async()=>{
        const stamp = revision, result = await window.sarvexProcessing.preflight();
        if (stamp !== revision) throw new Error(tr('Чернетка змінилася. Повторіть перевірку.','Draft changed. Check again.'));
        validation = result;
      })); preflight.disabled=!setupReady; actions.append(preflight);
      const submit = button(tr('Запустити обробку','Start processing'),()=>action(async()=>{
        const before = new Set(jobs().map(j=>j.id));
        const stamp=revision;
        let created;
        try {created=await window.sarvexProcessing.submit();}
        catch(error) {if(error.preflight && stamp===revision)validation=error.preflight;throw error;}
        validation = null;
        const added = jobs().find(j=>j.id===created?.id) || jobs().find(j=>!before.has(j.id));
        if (added) select(added.id);
        if(created?.project_saved===false)message=tr('Запуск створено, але його зв’язок із проектом не збережено.','Run created, but its project link could not be saved.');
      }),'primary');
      submit.disabled = !setupReady || busy || !online; actions.append(submit);
    } else {
      if (['QUEUED','RUNNING'].includes(job.state)) actions.append(button(tr('Скасувати','Cancel'),()=>action(()=>window.sarvexProcessing.cancel(job.id))));
      if (job.resume_available) actions.append(button(tr('Продовжити','Resume'),()=>action(()=>window.sarvexProcessing.resume(job.id))));
      if(job.kind==='safe_coreg' && window.sarvexPreparation.owns(job.id)){
        actions.append(button(tr('До карти й підтвердження','Open map and review'),()=>{
          select('draft');
          window.sarvexPreparation.open(()=>{lastRender='';forceSetupRender=true;render();});
        },'primary'));
      }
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
    if (!job && renderSetup(steps,kind)) {
      main.append(steps);
      steps.scrollTop=scroll;
      if(restoreField){const field=[...main.querySelectorAll('[data-field]')].find(x=>x.dataset.field===restoreField);if(field){field.focus({preventScroll:true});if(caret!=null)try{field.setSelectionRange(caret,caret);}catch{}}}
      return;
    }
    if (!workflow) steps.append(el('p',tr('План ще не отримано.','Plan unavailable.')));
    const runGroups=new Map();
    const runGroup = id => {
      const base=id.split(':')[0];
      if(['prepare','orbits','safe','input','stack_verify','scene','transfer'].includes(base)) return tr('Підготовка даних','Data preparation');
      if(['dem','reference','coreg','sar_products'].includes(base)) return tr('Геометрія та суміщення','Geometry and coregistration');
      if(['verify','publish','write','compare'].includes(base)) return tr('Перевірка й результати','Checks and results');
      return tr('Обчислення методу','Method calculation');
    };
    for (const [i,step] of (workflow?.steps || []).entries()) {
      const groupTitle=runGroup(step.id);
      if(!runGroups.has(groupTitle)) {
        const group=el('section',undefined,'processing-run-group');group.append(el('h4',groupTitle));
        runGroups.set(groupTitle,group);steps.append(group);
      }
      const group=runGroups.get(groupTitle);
      const status = job ? step.state : 'pending', state = states[status] || states.pending;
      const card = el('details',undefined,'processing-step ' + status +
        (status==='done' && step.checks?.length ? ' checked' : ''));
      const fraction=status==='done'?1:typeof step.fraction==='number'?step.fraction:null;
      tileFill(card,fraction);
      const key = (job?.id || 'draft') + ':' + step.id;
      card.open = open.has(key) || (!open.has('closed:'+key) && status==='active');
      const summary = el('summary');
      summary.append(el('span',String(i+1).padStart(2,'0'),'processing-number'),el('strong',stepName(step.id)),
        el('span',state[0]+' '+tr(state[1],state[2]),'processing-status'));
      if(fraction!==null)summary.append(el('span',pct(fraction)+'%','processing-tile-percent'));
      card.append(summary);
      if(status==='done'||status==='active'||status==='failed'||status==='stopped'){
        card.append(el('small',fraction===null?tr('Хід виконання невідомий','Progress unknown'):
          tr('Хід блоку · ','Block progress · ')+pct(fraction)+'%'),bar(fraction,tr('Хід блоку','Block progress')));
      }
      if(status==='pending'||status==='blocked'){
        summary.onclick=event=>event.preventDefault();
        card.append(el('small',status==='blocked'?tr('Заблоковано через помилку.','Blocked by an earlier failure.'):
          job?.state==='QUEUED'?tr('Очікує запуску.','Waiting to start.'):
          tr('Відкриється після попереднього блоку.','Available after the previous block.')));
        group.append(card);continue;
      }
      if (status==='active' && workflow.operation) {
        const op = operations[workflow.operation];
        const operation = el('small',tr('Поточна операція · ','Current operation · ')+(op?tr(...op):workflow.operation));
        card.append(operation);
        if (typeof workflow.operation_fraction==='number' && step.fraction==null)
          card.append(el('small',tr('Операція · ','Operation · ')+pct(workflow.operation_fraction)+'%'),bar(workflow.operation_fraction,tr('Хід операції','Operation progress')));
      }
      if (status==='failed' || status==='blocked') card.append(el('p',status==='failed'?(job?.error?.message||tr('Перевірте журнал.','Check the log.')):tr('Очікує усунення помилки попереднього етапу.','Blocked by an earlier failure.'),'processing-error'));
      if (job && step.id==='coreg' && ['safe_sbas','safe_ps','safe_coreg'].includes(job.kind)) {
        card.append(button(tr('Переглянути суміщення','View coregistration'),()=>window.sarvexCoreg.open(job.id),'coreg-open'));
      }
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
      group.append(card);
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
    if (headingStep) headingStep.textContent = active() ? '02' : initialHeading[0];
    if (headingTitle) headingTitle.textContent = active() ? tr('Параметри і обробка','Settings and processing') : initialHeading[1];
    if(active()){
    if (projectId !== window.sarvexActiveProjectId) {
      projectId = window.sarvexActiveProjectId; selected='draft'; config=null; configId=null; open=new Set(); openRunTabs=new Set();setupHistory.clear();parameterScopes.clear();queueExpanded=false;setPanelState('normal');serial++;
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
  root.addEventListener('focusout',()=>setTimeout(render,0));
  setInterval(()=>{if(active()){
    const acquisitions=JSON.stringify(window.sarvexGetAcquisitions?.()||[]);
    if(acquisitions!==acquisitionSignature){
      const previous=acquisitionSignature;acquisitionSignature=acquisitions;
      if(selected==='draft'){
        if(previous && !valueOf('project-asf-source') && byId('reference-date')?.value)clearAreaSelection();
        draftChanged();render();
      }
    }
    for(const node of root.querySelectorAll('[data-elapsed]')){const job=jobs().find(j=>j.id===node.dataset.elapsed);node.textContent=elapsed(job);}
  }},1000);
})();

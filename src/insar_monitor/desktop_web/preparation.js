'use strict';
(() => {
  const tr = (uk, en) => window.sarvexT?.(uk, en) ?? uk;
  const field = (id) => document.getElementById(id);
  const val = (id) => field(id).value.trim();
  const acquisitions = () =>
    window.sarvexGetAcquisitions().map(({ safe, orbit }) => (orbit ? { safe, orbit } : { safe }));
  const project = () => window.sarvexActiveProjectId || null;
  const read = () => JSON.parse(val('coreg-stage') || 'null');
  const indices = () => Object.keys(JSON.parse(val('bursts') || '{}')).map(Number);
  const identity = () =>
    JSON.stringify([project(), acquisitions(), val('swath'), val('safe-polarization')]);
  function signature() {
    return JSON.stringify([
      identity(),
      indices(),
      Object.entries(JSON.parse(val('guided-pair-parameters') || '{}'))
        .filter(
          ([key]) =>
            !key.startsWith('unwrap_') &&
            ![
              'looks',
              'coherence_estimator',
              'coherence_window',
              'minimum_valid_fraction',
              'filter_alpha',
              'filter_block_size',
              'max_unwrap_pixels',
              'unwrap',
              'timeout_seconds',
            ].includes(key),
        )
        .sort(([a], [b]) => a.localeCompare(b)),
      field('auto-precise-orbits').checked,
      ...[
        'reference-date',
        'dem',
        'pixel-roi',
        'coregistration',
        'esd-prior',
        'esd-residual-tolerance',
        'qualification-policy',
      ].map(val),
    ]);
  }
  function approved() {
    try {
      const rec = read();
      return !!rec?.source && rec.signature === signature();
    } catch {
      return false;
    }
  }
  function source() {
    if (!approved())
      throw Error(
        tr(
          'Відкрийте карту та підтвердьте кореєстрацію для поточних параметрів.',
          'Review and confirm coregistration on the map for these inputs.',
        ),
      );
    return read().source;
  }
  function save(record) {
    const control = field('coreg-stage');
    control.value = JSON.stringify(record);
    control.dispatchEvent(new Event('change', { bubbles: true }));
    window.sarvexProjectConfigurationChanged?.();
  }
  async function flush() {
    if (window.sarvexFlushProjectSave && !(await window.sarvexFlushProjectSave()))
      throw Error(tr('Не вдалося зберегти чернетку проекту', 'Could not save the project draft'));
  }
  function node(tag, cls = '', text = '') {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    el.textContent = text;
    return el;
  }
  function button(text, fn, cls = 'secondary') {
    const el = node('button', cls, text);
    el.type = 'button';
    el.onclick = fn;
    return el;
  }
  function label(text, control) {
    const el = node('label', 'prep-field');
    el.append(node('span', '', text), control);
    return el;
  }
  function clone(id) {
    const el = field(id).cloneNode(true);
    el.id = 'prep-' + id;
    el.value = val(id);
    el.hidden = false;
    el.removeAttribute('name');
    return el;
  }
  function open(next, host = null) {
    if (document.querySelector('.prep-dialog[open]')) return;
    const items = acquisitions(),
      pid = project(),
      kind = val('kind'),
      ps = kind === 'safe_ps';
    const rec = read(),
      same = rec?.identity === identity();
    let allowed = same ? rec.allowed : indices();
    const stored = JSON.parse(val('pixel-roi') || 'null');
    let numericDirty = false,
      radarWarning = stored?.space === 'radar';
    let roi = stored?.space === 'wgs84' ? stored.bbox : null;
    let record = same ? rec : null,
      selected = new Set(indices()),
      coverage = null,
      extraZones = [],
      zonesReady = false, manualSwath = false, switchPending = false,
      seq = 0,
      picture = 0,
      timer,
      waiting = false,
      submitting = false,
      reviewed = false,
      link = null;
    const previous = host ? {className:host.className, style:host.style.cssText,
      onclose:host.onclose, label:host.getAttribute('aria-label')} : null;
    const dlg = host || node('dialog', 'prep-dialog'),
      header = node('header'),
      layout = node('div', 'prep-layout'),
      left = node('section', 'prep-geo'),
      right = node('aside', 'prep-controls'),
      footer = node('footer');
    const title = node('div');
    title.append(
      node('small', '', '02   /   ' + (ps ? 'PS-InSAR' : 'SBAS') + '   ·   Sentinel-1 IW'),
      node('h2', '', tr('Робоча область і кореєстрація', 'Work area and coregistration')),
    );
    const close = button(tr('Закрити', 'Close'), () => dlg.close());
    header.append(title, close);
    dlg.setAttribute('aria-label', title.lastChild.textContent);
    if (host) {
      dlg.classList.add('prep-dialog');
      dlg.style.cssText = '';
      dlg.replaceChildren(header, layout, footer);
    } else dlg.append(header, layout, footer);
    layout.append(left, right);
    if (!host) document.body.append(dlg);
    const canvas = node('canvas', 'prep-map'),
      credit = node('small', 'prep-credit'),
      legend = node('div', 'prep-legend');
    canvas.setAttribute('aria-label', tr('Вибір прямокутника WGS84', 'Select WGS84 rectangle'));
    const toolbar = node('div', 'prep-tools'),
      view = node('div', 'prep-view'),
      photo = node('div', 'prep-image'),
      image = node('img'),
      caption = node('div');
    photo.hidden = true;
    photo.append(image, caption);
    const coords = node('div', 'prep-coords'),
      summary = node('output', 'prep-summary'),
      hint = node('small', 'prep-hint');
    const toolArea = node('div', 'prep-tool-area');
    const popover = node('div', 'prep-tool-popover');
    const closeToolPanel = button(tr('Закрити панель', 'Close panel'), () => {
      panelPinned=false;previewTool=null;renderToolPanel();
    });
    closeToolPanel.classList.add('prep-tool-close');
    popover.hidden=true;
    popover.append(closeToolPanel, coords);
    toolArea.append(toolbar, popover);
    left.append(toolArea, view, legend, summary, hint);
    view.append(canvas, credit, photo);
    let projectBox=null;
    try {
      const geom=JSON.parse(val('asf-stack-aoi')||'null');
      const pts=geom?.coordinates?.flat(geom.type==='MultiPolygon'?2:1);
      if(pts?.length && pts.every(p=>Array.isArray(p)&&p.length>=2&&p.slice(0,2).every(Number.isFinite))){
        const xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]);
        projectBox=[Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
        if(projectBox[0]===projectBox[2]||projectBox[1]===projectBox[3])projectBox=null;
      }
    } catch {}
    const map = window.sarvexPreparationMap.mount(canvas, credit, (box) => {
      roi = box;
      manualSwath = false;
      numericDirty = radarWarning = false;
      feedback.textContent = '';
      updateBox();
      availability();
    }, projectBox);
    const iconPaths={
      square:'M5 5h14v14H5z',point:'M4 4h16v16H4z M12 7v10 M7 12h10',
      pan:'M12 2v20M2 12h20M12 2l-3 3m3-3 3 3M12 22l-3-3m3 3 3-3M2 12l3-3m-3 3 3 3m17-3-3-3m3 3-3 3',
      add:'M12 22s7-7 7-13a7 7 0 0 0-14 0c0 6 7 13 7 13z M12 6v6m-3-3h6',
      remove:'M12 22s7-7 7-13a7 7 0 0 0-14 0c0 6 7 13 7 13z M9 9h6',
      fit:'M8 3H3v5m13-5h5v5M3 16v5h5m13-5v5h-5',
      satellite:'M4 9l5-5 5 5-5 5z M10 15l5-5 5 5-5 5z M3 21l5-5',
      street:'M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3z M9 3v15m6-12v15',
      zoomIn:'M5 12h14 M12 5v14',zoomOut:'M5 12h14',
      lock:'M6 10h12v11H6z M8 10V7a4 4 0 0 1 8 0v3',
      unlock:'M6 10h12v11H6z M8 10V7a4 4 0 0 1 7-3'
    };
    function iconButton(text,action,icon){
      const el=button(text,action);
      el.classList.add('prep-icon');el.dataset.tooltip=text;el.setAttribute('aria-label',text);
      el.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24"><path d="'+iconPaths[icon]+'"/></svg>';
      return el;
    }
    const addMark=iconButton(tr('Додати спільну точку карти','Add shared map marker'),()=>mode('marker-add'),'add'),
      removeMark=iconButton(tr('Видалити спільну точку карти','Remove shared map marker'),()=>mode('marker-remove'),'remove');
    const square=iconButton(tr('Намалювати квадрат перетягуванням','Draw square by dragging'),()=>mode('square'),'square'),
      point=iconButton(tr('Задати центр і розмір квадрата','Set square centre and size'),()=>mode('point'),'point'),
      pan=iconButton(tr('Перемістити','Pan'),()=>mode('pan'),'pan');
    let selectedTool = 'square', previewTool = null, panelPinned = false;
    function mode(name, pin=true){
      selectedTool = name;panelPinned=pin;previewTool=null;
      map.mode(name);
      for(const [el,key] of [[square,'square'],[point,'point'],[pan,'pan'],[addMark,'marker-add'],[removeMark,'marker-remove']])
        el.setAttribute('aria-pressed',String(name===key));
      renderToolPanel();
    }
    let satellite=true,locked=true;
    const base=node('select');
    base.append(new Option(tr('Супутник','Satellite'),'satellite'),new Option(tr('Вулиці','Streets'),'streets'));
    base.value='satellite';
    base.onchange=()=>map.imageryMode(base.value==='satellite');
    canvas.addEventListener('basemapchange',e=>{
      satellite=e.detail;base.value=satellite?'satellite':'streets';
    });
    const extentLock=iconButton(tr('Обмежити рух','Lock map extent'),()=>{
      locked=!locked;map.setLocked(locked);extentLock.setAttribute('aria-pressed',String(locked));
      extentLock.innerHTML='<svg aria-hidden="true" viewBox="0 0 24 24"><path d="'+iconPaths[locked?'lock':'unlock']+'"/></svg>';
    },'lock');
    extentLock.setAttribute('aria-pressed','true');
    toolbar.append(square,point,pan,addMark,removeMark,
      iconButton(tr('Зменшити масштаб','Zoom out'),()=>map.scale(-1),'zoomOut'),iconButton(tr('Збільшити масштаб','Zoom in'),()=>map.scale(1),'zoomIn'),
      iconButton(tr('До області','Fit area'),()=>map.fit(),'fit'),extentLock,
      label(tr('Підкладка карти','Map layer'),base));
    legend.append(node('span','',tr('Вибрані burst','Selected bursts')),
      node('span','',tr('Спільне покриття ≈','Common coverage ≈')),node('span','','AOI'),
      node('span','prep-outside',tr('Поза робочою зоною','Outside work area')));
    const size=node('input');
    size.type='number';size.min='10';size.max='100000';size.step='any';
    size.value=String(roi?Math.round(window.sarvexPreparationMap.sideOf(roi)):1000);
    const validSize=()=>Number.isFinite(size.valueAsNumber)&&size.valueAsNumber>=10&&size.valueAsNumber<=100000;
    size.oninput=()=>{size.setCustomValidity('');if(validSize())map.setSize(size.valueAsNumber);};
    function applySize(){
      if(!validSize()){size.reportValidity();return;}
      map.setSize(size.valueAsNumber);
      const centre=roi?[(roi[0]+roi[2])/2,(roi[1]+roi[3])/2]:map.getCenter();
      const box=window.sarvexPreparationMap.squareAt(centre,size.valueAsNumber);
      if(box)map.setBox(box);
    }
    size.onchange=applySize;
    size.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();applySize();}};
    coords.append(label(tr('Сторона квадрата, м','Square side, m'),size));
    map.setSize(size.valueAsNumber);
    hint.textContent=tr('Намалюйте квадрат або виберіть «Точка і розмір» та натисніть на карту.',
      'Draw a square or choose Point and size, then click the map.');
    const sw = clone('swath'),
      pol = clone('safe-polarization'),
      dem = clone('dem'),
      algorithm = clone('coregistration'),
      prior = clone('esd-prior'),
      tolerance = clone('esd-residual-tolerance');
    if (!algorithm.value) algorithm.value = 'esd';
    const precise = clone('auto-precise-orbits');
    precise.checked = field('auto-precise-orbits').checked;
    let chosenDate=val('reference-date');
    const master = node('select'),
      burst = node('select'),
      picks = node('div', 'prep-picks'),
      facts = node('small', 'prep-facts'),
      esd = node('div', 'prep-esd');
    master.id = 'prep-master';
    burst.id = 'prep-burst';
    const channel = node('div', 'prep-row'),
      file = node('div', 'prep-file'),
      amplitude = node('div', 'prep-file');
    channel.append(label('IW', sw), label(tr('Поляризація', 'Polarization'), pol));
    const pickDEM=()=>window.sarvexBrowseFile?.((path)=>{
      dem.value=path;
      multi.manualDEM(false);
      load(true);
    });
    file.append(dem,button('…',pickDEM));
    const preview = button(tr('Амплітуда master', 'Master amplitude'), showAmplitude);
    const back = button(tr('До карти', 'Back to map'), hideImage);
    photo.prepend(back);
    image.alt = tr('Амплітуда master, радарна геометрія', 'Master amplitude in radar coordinates');
    amplitude.append(burst, preview);
    esd.append(
      label(tr('Допуск ESD, пікс.', 'ESD tolerance, px'), tolerance),
      label('ESD prior · JSON', prior),
    );
    const reload = button(tr('Оновити покриття', 'Refresh coverage'), load);
    const advanced=node('section','prep-technical');
    advanced.append(label(tr('Майстерзнімок','Master image'),master),
      label(tr('DEM · еліпсоїдальні висоти','DEM · ellipsoidal heights'),file),channel,
      label(tr('Завантажити точні орбіти ESA (POEORB)', 'Download precise ESA orbits (POEORB)'),precise),
      amplitude);
    const syncTechnical=()=>{advanced.hidden=!window.sarvexProcessingTechnical;};
    syncTechnical();
    document.addEventListener('sarvex-processing-technical',syncTechnical);
    const markList=node('div','prep-picks'), markDetails=node('section','prep-marker-list');
    const markHint=node('small','prep-facts');
    markDetails.append(markHint,markList);
    popover.append(markDetails);
    function renderToolPanel(){
      const tool=previewTool||(panelPinned?selectedTool:null);
      const buttons={square,point,pan,'marker-add':addMark,'marker-remove':removeMark};
      popover.hidden=!['square','point','marker-add','marker-remove'].includes(tool);
      if(!popover.hidden){
        const anchor=buttons[tool].getBoundingClientRect(), host=toolArea.getBoundingClientRect();
        const width=Math.min(280,host.width);
        popover.style.left=Math.max(0,Math.min(anchor.left-host.left,host.width-width))+'px';
        popover.style.width=width+'px';
      }
      coords.hidden=!['square','point'].includes(tool);
      markDetails.hidden=!['marker-add','marker-remove'].includes(tool);
      markHint.textContent=tool==='marker-remove'
        ?tr('Виберіть точку на карті або видаліть зі списку.','Select a map point or remove it from the list.')
        :tr('Натисніть карту, щоб додати спільну точку.','Click the map to add a shared point.');
    }
    for(const [el,tool] of [[square,'square'],[point,'point'],[pan,'pan'],[addMark,'marker-add'],[removeMark,'marker-remove']]){
      el.addEventListener('pointerenter',()=>{previewTool=tool;renderToolPanel();});
      el.addEventListener('focus',()=>{previewTool=tool;renderToolPanel();});
    }
    toolArea.addEventListener('pointerleave',()=>{previewTool=null;renderToolPanel();});
    toolArea.addEventListener('focusout',e=>{
      if(e.relatedTarget && !toolArea.contains(e.relatedTarget)){
        previewTool=null;renderToolPanel();
      }
    });
    mode('square',false);
    function drawMarks(){
      markList.replaceChildren();
      const marks=window.sarvexMapGetMarkers?.()||[], ids=window.sarvexMapGetMarkerIdentity?.().ids||[];
      marks.forEach(([lon,lat],i)=>{
        const row=node('div','prep-file');
        row.append(node('small','','#'+ids[i]+' · '+lat.toFixed(5)+', '+lon.toFixed(5)),
          button(tr('Видалити','Remove'),()=>window.sarvexMapRemoveMarker?.(ids[i])));
        markList.append(row);
      });
      if(!marks.length)markList.append(node('small','',tr('Точок немає','No points')));
    }
    window.addEventListener('sarvex-map-markers-changed',drawMarks);drawMarks();
    const burstDetails=node('details','prep-burst-details');
    burstDetails.append(node('summary','',tr('Вибір burst вручну','Manual burst selection')),picks);
    const iwPicker=node('select'), iwLabel=label(tr('Підсмуга для обробки','Processing subswath'),iwPicker);
    const iwNotice=node('small','prep-facts');
    iwLabel.hidden=true;
    function switchSwath(value,manual=false){
      if(!['IW1','IW2','IW3'].includes(value)||waiting||submitting)return;
      manualSwath=manual;
      sw.value=value;allowed=[];selected.clear();
      iwNotice.textContent=tr('Підсмуга для обробки','Processing subswath')+' · '+value;
      load(true);
    }
    iwPicker.onchange=()=>switchSwath(iwPicker.value,true);
    right.append(
      node('strong', '', tr('Параметри суміщення', 'Alignment settings')),
      iwLabel,iwNotice,reload,
      facts,node('small','prep-facts',tr('Burst для обробки вибираються автоматично за квадратом.',
        'Bursts are selected automatically from the square.')),burstDetails,advanced,
    );
    const feedback = node('div', 'prep-feedback'),
      status = node('div', 'prep-state'),
      actions = node('div', 'prep-actions');
    feedback.setAttribute('role', 'alert');
    status.setAttribute('role', 'status');
    const run = button(tr('Запустити кореєстрацію', 'Start coregistration'), start, 'primary');
    const cancel = button(tr('Скасувати завдання', 'Cancel job'), async () => {
      try {
        await window.sarvexProcessing.cancel(record.id);
      } catch (e) {
        error(e);
      }
    });
    const review = button(tr('Переглянути результат', 'Review result'), () => {
      const current = record.id;
      window.sarvexCoreg.open(current, () => {
        if (record?.id === current && link) {
          reviewed = true;
          availability();
        }
      });
    });
    const approve = button(tr('Підтвердити й далі', 'Confirm and continue'), confirm, 'primary');
    cancel.hidden = review.hidden = approve.hidden = true;
    actions.append(cancel, run, review, approve);
    const messages = node('div'), coregMeter=node('div');
    messages.append(feedback, status, coregMeter);
    footer.append(messages, actions);
    const multi = window.sarvexMultiIW.mount({
      tr, node, button, label, map, right, run, actions, dem, algorithm, prior, tolerance,
      master, pol, precise, kind, pid, items, val, flush, error, dlg, availability, pickDEM,
      reload:()=>{selected=new Set(indices());load(true);},
      launchBlock: () => numericDirty ? tr('Застосуйте введені координати','Apply the entered coordinates') :
        radarWarning ? tr('Замініть радарне вікно на AOI','Replace the radar window with an AOI') :
        waiting || submitting ? tr('Зачекайте завершення поточної перевірки','Wait for the current check') : '',
      original: !!rec || radarWarning, active: () => dlg.open && project() === pid,
    });
    function error(e) {
      feedback.textContent = e.message || String(e);
    }
    function chosen() {
      return (coverage?.master.bursts || []).filter(
        (b) => selected.has(b.index) && window.sarvexPreparationMap.intersects(b.ring, roi),
      );
    }
    function updateBox() {
      if(roi && !numericDirty)size.value=String(Math.round(window.sarvexPreparationMap.sideOf(roi)));
      let area = tr('Робоча зона ≈ спільне покриття вибраних burst', 'Work area ≈ common coverage of selected bursts');
      if (roi) {
        const r = Math.PI / 180;
        area =
          'AOI ≈ ' +
          (
            6371.0088 ** 2 *
            (roi[2] - roi[0]) *
            r *
            (Math.sin(roi[3] * r) - Math.sin(roi[1] * r))
          ).toLocaleString(undefined, { maximumSignificantDigits: 5 }) +
          ' km²';
      }
      summary.textContent =
        area +
        '   ·   ' +
        (multi.all()?tr('Перегляд','Preview')+' '+sw.value:tr('До обробки', 'To process')) +
        '  ' +
        (chosen()
          .map((x) => 'B' + x.index)
          .join(', ') || '∅');
    }
    function currentSettings() {
      return (
        !!record &&
        record.signature === signature() &&
        precise.checked === field('auto-precise-orbits').checked &&
        master.value === val('reference-date') &&
        sw.value === val('swath') &&
        pol.value === val('safe-polarization') &&
        dem.value.trim() === val('dem') &&
        algorithm.value === val('coregistration') &&
        prior.value.trim() === val('esd-prior') &&
        tolerance.value.trim() === val('esd-residual-tolerance') &&
        JSON.stringify(chosen().map((b) => b.index)) === JSON.stringify(indices()) &&
        JSON.stringify(roi ? { space: 'wgs84', bbox: roi } : null) ===
          JSON.stringify(JSON.parse(val('pixel-roi') || 'null'))
      );
    }
    function availability() {
      const list = chosen();
      const matches=roi&&zonesReady ? [
        ...(list.length?[sw.value]:[]),
        ...extraZones.filter(z=>z.geometry && z.list.some(b=>window.sarvexPreparationMap.intersects(b.ring,roi))).map(z=>z.swath)
      ] : [];
      const available=[sw.value,...extraZones.map(z=>z.swath)];
      iwLabel.hidden=available.length<2;
      iwPicker.replaceChildren(...available.map(v=>new Option(v+(matches.includes(v)?' · ✓':''),v)));
      iwPicker.value=sw.value;
      if(roi && zonesReady && !list.length && matches.length===1 && matches[0]!==sw.value &&
          !multi.all() && !manualSwath && !switchPending && !waiting && !submitting){
        const next=matches[0], version=seq;
        switchPending=true;
        queueMicrotask(()=>{
          switchPending=false;
          if(version===seq && roi && !manualSwath && !waiting && !submitting && !chosen().length)
            switchSwath(next);
        });
      }
      if(matches.length>1)iwNotice.textContent=tr('Перетин із master','Master intersection')+' · '+matches.join(', ');
      else if(!matches.length && !waiting)iwNotice.textContent='';
      const adjacent = list.some((b, i) => i > 0 && b.index === list[i - 1].index + 1);
      esd.hidden = algorithm.value !== 'esd';
      preview.disabled = !coverage || !burst.value;
      master.disabled = !coverage;
      const reason = numericDirty
        ? tr(
            'Натисніть «Задати», щоб застосувати координати.',
            'Press Apply to use the entered coordinates.',
          )
        : radarWarning
          ? tr(
              'Для заміни радарного вікна виберіть AOI або «Весь вибір».',
              'Choose an AOI or Full selection to replace the radar window.',
            )
          : !roi
            ? tr('Виберіть квадрат на карті','Select a square on the map')
            : !coverage
            ? tr('Завантажте контури SAFE', 'Load SAFE outlines')
            : !coverage.common
              ? tr('Немає спільного покриття дат', 'No coverage shared by all dates')
              : items.length < (ps ? 4 : 2)
                ? tr('Замало дат для методу', 'Too few dates for this method')
                : !list.length
                  ? tr('AOI не перетинає вибрані burst', 'AOI misses selected bursts')
                  : !dem.value.trim()
                    ? tr('Виберіть DEM', 'Select a DEM')
                    : !algorithm.value
                      ? tr('Виберіть метод', 'Choose a method')
                      : algorithm.value === 'esd' && !adjacent
                        ? tr(
                            'Для ESD потрібні суміжні burst з перекриттям. Уточніть AOI.',
                            'ESD requires adjacent overlapping bursts. Adjust the AOI.',
                          )
                        : algorithm.value === 'esd' && !prior.value.trim()
                          ? tr('Вкажіть ESD prior', 'Supply an ESD prior')
                          : '';
      run.disabled = !!reason || submitting || waiting;
      run.title = reason;
      approve.disabled = !!reason || submitting || !link || !reviewed || !currentSettings();
      run.hidden = !!link && currentSettings();
      multi.update(roi, zonesReady, waiting || submitting || numericDirty || radarWarning);
      iwLabel.hidden ||= multi.all();
      burstDetails.hidden = multi.all();
      if(multi.all())run.hidden = approve.hidden = review.hidden = true;
      else if(link)review.hidden = approve.hidden = false;
      cancel.hidden = !waiting;
      if (multi.all()) status.textContent = multi.message();
      else if (!record && !submitting)
        status.textContent =
          reason || tr('Цей запуск лише сумістить знімки.', 'This run only coregisters images.');
      if (link && !multi.all())
        status.textContent =
          reason ||
          (!currentSettings()
            ? tr(
                'Параметри змінилися. Потрібна нова кореєстрація.',
                'Settings changed. Start a new coregistration.',
              )
            : reviewed
              ? tr('Підтвердження відкриє наступні етапи.', 'Confirm to unlock the next stages.')
              : tr(
                  'Перегляньте суміщення перед підтвердженням.',
                  'Review alignment before confirming.',
                ));
    }
    function hideImage() {
      picture++;
      photo.hidden = true;
      toolbar.inert = false;
      coords.inert = false;
      image.removeAttribute('src');
    }
    async function showAmplitude() {
      const req = ++picture;
      feedback.textContent = '';
      const date = coverage.master.date,
        epoch = coverage.dates.find((d) => d.date === date);
      try {
        caption.textContent = tr('Читання SLC…', 'Reading SLC…');
        photo.hidden = false;
        toolbar.inert = coords.inert = true;
        const data = await api('/api/processing/master', {
          acquisition: items[epoch.index],
          date,
          swath: sw.value,
          polarization: pol.value,
          burst: Number(burst.value),
        });
        if (req !== picture || !dlg.open) return;
        image.src = 'data:image/png;base64,' + data.png;
        await image.decode();
        if (req !== picture) return;
        caption.textContent =
          date +
          '   ·   B' +
          data.burst +
          '   ·   ' +
          data.shape.join(' × ') +
          '   ·   ' +
          data.unit +
          '   ·   ' +
          tr('радарна сітка', 'radar grid');
      } catch (e) {
        if (req === picture) {
          hideImage();
          error(e);
        }
      }
    }
    function renderCoverage(reset) {
      const list = coverage.master.bursts.filter((b) => selected.has(b.index));
      burst.replaceChildren(...list.map((b) => new Option('B' + b.index, String(b.index))));
      map.data(list, coverage.common, roi, reset, extraZones, sw.value);
      updateBox();
      availability();
    }
    async function load(preserveView=false) {
      preserveView=preserveView===true;
      zonesReady=false;
      const req = ++seq;
      hideImage();
      feedback.textContent = '';
      coverage = null;extraZones=[];
      map.data([], null, roi, !preserveView);
      burst.replaceChildren();
      picks.replaceChildren();
      facts.textContent = '';
      availability();
      updateBox();
      if (!items.length || !sw.value || !pol.value) {
        feedback.textContent = tr(
          'Додайте SAFE та виберіть IW і поляризацію.',
          'Add SAFE images and select IW and polarization.',
        );
        return;
      }
      const date = chosenDate;
      facts.textContent = tr('Читання метаданих…', 'Reading metadata…');
      try {
        const body = {
          acquisitions: items,
          reference_date: date,
          swath: sw.value,
          polarization: pol.value,
          dem: dem.value.trim(),
          bursts: multi.all()?[]:allowed,
        };
        let requested=['IW1','IW2','IW3'];
        if(!multi.all())try {requested=JSON.parse(val('safe-map-swaths')||'[]');}catch{}
        const others=Array.isArray(requested)?[...new Set(requested)].filter(x=>['IW1','IW2','IW3'].includes(x)&&x!==sw.value):[];
        const pending=others.map(async swath=>{
          try{
            const result=await api('/api/processing/outlines',{...body,swath,bursts:[]});
            return {swath,result};
          }catch(error){return {swath,error};}
        });
        let data;
        try {data=await api('/api/processing/outlines',body);}
        catch(e){
          if(multi.all()){
            const fallback=(await Promise.all(pending)).find(x=>x.result);
            if(req!==seq||!dlg.open)return;
            if(fallback){switchSwath(fallback.swath);return;}
          }
          if(!body.dem)throw e;
          data=await api('/api/processing/coverage',body);
        }
        if (req !== seq || !dlg.open) return;
        coverage = data;
        master.replaceChildren(
          ...data.dates.map((d) => new Option(d.date + '   ·   ' + d.platform, d.date)),
        );
        master.value = data.master.date;
        chosenDate = data.master.date;
        if (multi.all() || !selected.size) selected = new Set(data.master.bursts.map((b) => b.index));
        facts.textContent = [
          data.master.direction,
          data.master.track ? 'R' + data.master.track : '',
          data.dates.length + ' ' + tr('дат', 'dates'),
          ...new Set(data.master.bursts.map((b) => b.source)),
        ]
          .filter(Boolean)
          .join('  ·  ');
        for (const b of data.master.bursts) {
          const input = node('input');
          input.type = 'checkbox';
          input.checked = selected.has(b.index);
          input.onchange = () => {
            hideImage();
            manualSwath=true;
            if (input.checked) selected.add(b.index);
            else selected.delete(b.index);
            renderCoverage(false);
          };
          picks.append(label('B' + b.index, input));
        }
        renderCoverage(!preserveView);
        const results=await Promise.all(pending);
        if(req!==seq||!dlg.open)return;
        for(const {swath,result,error} of results){
          if(result)extraZones.push({list:result.master.bursts,geometry:result.common,swath});
          else facts.textContent+=' · '+swath+': '+tr('контури недоступні','outlines unavailable');
        }
        zonesReady=true;
        if(results.length)renderCoverage(!preserveView);
        else availability();
      } catch (e) {
        if (req === seq) {
          facts.textContent = tr('Не вдалося завантажити контури SAFE. Перевірте вхідні дані й оновіть покриття.',
            'Could not load SAFE outlines. Check inputs and refresh coverage.');
          error(e);
        }
      }
    }
    function syncForm() {
      const prev = JSON.parse(val('bursts') || '{}'),
        updated = {};
      for (const b of chosen())
        updated[b.index] =
          prev[b.index] ??
          (ps ? { parameters: {}, points: { window: null, stride: [1, 1] } } : { parameters: {} });
      for (const [id, control] of Object.entries({
        'reference-date': master,
        swath: sw,
        'safe-polarization': pol,
        dem: dem,
        coregistration: algorithm,
        'esd-residual-tolerance': tolerance,
        'esd-prior': prior,
      }))
        field(id).value = control.value;
      field('auto-precise-orbits').checked = precise.checked;
      field('bursts').value = JSON.stringify(updated);
      field('pixel-roi').value = roi ? JSON.stringify({ space: 'wgs84', bbox: roi }) : '';
      field('coreg-stage').dispatchEvent(new Event('change', { bubbles: true }));
    }
    function lock(value) {
      submitting = value;
      layout.inert = value;
      close.disabled = value;
      availability();
    }
    async function start() {
      if (run.disabled || pid !== project()) return;
      feedback.textContent = '';
      lock(true);
      try {
        syncForm();
        const specification = buildSpec('safe_coreg');
        const stamp = signature();
        await flush();
        if (pid !== project() || stamp !== signature())
          throw Error(tr('Чернетка змінилася', 'Draft changed'));
        const job = await api('/api/jobs', {
          specification,
          project_id: pid || undefined,
          project_revision: pid ? window.sarvexGetProjectRevision?.() : undefined,
          label: tr('Кореєстрація', 'Coregistration') + ' · ' + master.value,
        });
        coregMeter.replaceChildren(window.sarvexJobMeter(job));
        record = { id: job.id, allowed, identity: identity(), signature: stamp };
        reviewed = false;
        link = null;
        waiting = true;
        review.hidden = approve.hidden = true;
        save(record);
        poll();
        await flush();
        await window.sarvexProcessing.refresh?.();
      } catch (e) {
        error(e);
      } finally {
        lock(false);
      }
    }
    async function poll() {
      clearTimeout(timer);
      const id = record.id;
      try {
        const data = await api('/api/jobs/' + id + '/coreg');
        if (!dlg.open || id !== record.id) return;
        waiting = ['QUEUED', 'RUNNING', 'CANCELLING'].includes(data.state);
        link = data.coreg_source;
        coregMeter.replaceChildren(window.sarvexJobMeter(data,{
          done:data.completed_pairs,total:data.total_pairs
        }));
        status.textContent =
          data.state +
          '   ·   ' +
          data.dates.length +
          ' / ' +
          (items.length - 1) +
          (data.error ? '   ·   ' + data.error : '');
        review.hidden = !data.dates.length;
        approve.hidden = !link;
        availability();
        if (waiting) timer = setTimeout(poll, 1200);
      } catch (e) {
        if (dlg.open && id === record.id) {
          error(e);
          waiting = false;
          availability();
        }
      }
    }
    async function confirm() {
      if (approve.disabled || pid !== project()) return;
      feedback.textContent = '';
      lock(true);
      try {
        const data = await api('/api/jobs/' + record.id + '/coreg/confirm', {
          confirm: true,
          manifest_sha256: link.manifest_sha256,
          project_id: pid,
        });
        if (!currentSettings()) throw Error(tr('Вхідні дані змінилися', 'Inputs changed'));
        save({ ...record, source: data.coreg_source });
        await flush();
        dlg.close();
        next?.();
      } catch (e) {
        error(e);
      } finally {
        lock(false);
      }
    }
    sw.onchange=()=>switchSwath(sw.value,true);
    pol.onchange=()=>load(true);
    dem.oninput=()=>{multi.manualDEM();availability();};
    dem.onchange=()=>load(true);
    master.onchange=()=>{chosenDate=master.value;allowed=[];selected.clear();load(true);};
    for (const el of [algorithm, prior, tolerance, precise]) el.oninput = availability;
    burst.onchange = () => {
      if (!photo.hidden) {
        hideImage();
        showAmplitude();
      }
    };
    dlg.oncancel = (e) => {
      if (submitting) e.preventDefault();
    };
    dlg.onclose = (event) => {
      document.removeEventListener('sarvex-processing-technical',syncTechnical);
      window.removeEventListener('sarvex-map-markers-changed',drawMarks);
      clearTimeout(timer);
      multi.dispose();
      map.destroy();
      if (previous) {
        dlg.className = previous.className;
        dlg.style.cssText = previous.style;
        dlg.setAttribute('aria-label', previous.label || '');
        dlg.onclose = previous.onclose;
        previous.onclose?.call(dlg, event);
      } else dlg.remove();
    };
    if (!dlg.open) dlg.showModal();
    load();
    if (record) {
      waiting = true;
      availability();
      poll();
    }
    if (stored && stored.space !== 'wgs84')
      feedback.textContent = tr(
        'Ви мали радарне вікно. Запуск із цієї карти замінить його вибраною областю WGS84 або цілими burst.',
        'Starting from the map replaces your radar window with the selected WGS84 area or full bursts.',
      );
  }
  window.sarvexPreparation = { open, approved, source, owns: (id) => read()?.id === id };
})();

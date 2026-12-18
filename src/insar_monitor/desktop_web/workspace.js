'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const root = document.documentElement;
  const workspace = () => document.querySelector('.workspace');
  const state = {
    projectId: null,
    pane: 'table',
    left: 264,
    search: 316,
    inspector: 316,
    point: 240,
    bottom: 184,
    heights: {},
    collapsed: {left: false, right: false, bottom: true},
    resultCollapsed: {left: false, right: false},
    focus: false,
    resultSelection: null,
    saveTimer: 0,
  };
  const resetLayoutState = () => {
    state.pane = 'table';
    state.left = 264; state.search = 316; state.inspector = 316; state.point = 240; state.bottom = 184;
    state.heights = {};
    state.collapsed = {left: false, right: false, bottom: true};
    state.resultCollapsed = {left: false, right: false};
    state.focus = false;
  };
  const clamp = (value, min, max) => Math.max(min, Math.min(max, Number(value) || 0));
  const storageKey = id => `sarvex-workspace-v1:${encodeURIComponent(id)}`;
  const asfPanels = [...document.querySelectorAll('.asf-side-panel')];
  const mapColumn = document.querySelector('.discovery-grid .map-column');
  const discoveryGrid = document.querySelector('.discovery-grid');
  const heightPanels = new Map();
  function heightBounds(target, kind) {
    let max = window.innerHeight;
    if (kind === 'map' && mapColumn) {
      const siblings = [...mapColumn.children].filter(el => el !== target && el.getClientRects().length);
      const gap = parseFloat(getComputedStyle(mapColumn).rowGap) || 0;
      max = mapColumn.clientHeight - siblings.reduce((sum, el) => sum + el.getBoundingClientRect().height, 0) - gap * siblings.length;
    } else if (kind === 'asf') {
      max = (asfSide?.clientHeight || window.innerHeight) - 45;
    } else if (kind === 'card') {
      max = Math.max(120, (target.closest('.result-inspector')?.clientHeight || window.innerHeight) * 2);
    } else {
      max = workspace()?.clientHeight || window.innerHeight;
    }
    const min = kind === 'map' ? 100 : kind === 'panel' ? 100 : 60;
    return {min: Math.min(min, Math.max(1, max)), max: Math.max(1, Math.floor(max))};
  }
  function applyPanelHeights() {
    for (const [key, {target, handle, kind, label}] of heightPanels) {
      const translated = window.sarvexT?.('Змінити висоту', 'Resize height') || 'Змінити висоту';
      const names = {map:['Карта','Map'], compose:['Метод','Method'], jobs:['Черга','Queue'],
        viewer:['Результати','Results'], point:['Точка','Point'], series:['Часовий ряд','Time series'],
        provenance:['Походження','Provenance'], 'point-extra':['Додаткові показники','Additional metrics']};
      const name = kind === 'asf' ? target.parentElement.querySelector('summary')?.textContent.trim() :
        (window.sarvexT?.(...(names[key] || [label,label])) || label);
      handle.setAttribute('aria-label', translated + ' · ' + name);
      handle.title = translated + ' · ' + name;
      const height = state.heights[key];
      target.classList.toggle('height-adjusted', Number.isFinite(height));
      if (!target.getClientRects().length) {
        if (!Number.isFinite(height)) target.style.removeProperty('--panel-height');
        continue;
      }
      const bounds = heightBounds(target, kind);
      if (Number.isFinite(height)) target.style.setProperty('--panel-height', clamp(height, bounds.min, bounds.max) + 'px');
      else target.style.removeProperty('--panel-height');
      handle.setAttribute('aria-valuemin', String(Math.round(bounds.min)));
      handle.setAttribute('aria-valuemax', String(bounds.max));
      handle.setAttribute('aria-valuenow', String(Math.round(target.getBoundingClientRect().height)));
    }
  }
  function addHeightHandle(key, target, kind, label, inside = false) {
    if (!target || heightPanels.has(key)) return;
    const handle = document.createElement('button');
    handle.type = 'button'; handle.className = 'panel-height-handle';
    handle.setAttribute('role', 'separator'); handle.setAttribute('aria-orientation', 'horizontal');
    heightPanels.set(key, {target, handle, kind, label});
    if (inside) target.append(handle); else target.after(handle);
    const setHeight = value => {
      const {min, max} = heightBounds(target, kind);
      state.heights[key] = Math.round(clamp(value, min, max));
      applyPanelHeights();
      if (kind === 'map' || kind === 'panel') requestAnimationFrame(() => window.sarvexAppResize?.());
    };
    handle.addEventListener('pointerdown', event => {
      if (event.button !== 0) return;
      event.preventDefault(); event.stopPropagation();
      const y = event.clientY, height = target.getBoundingClientRect().height;
      handle.setPointerCapture(event.pointerId);
      const move = e => setHeight(height + e.clientY - y);
      const end = e => {
        handle.removeEventListener('pointermove', move);
        handle.removeEventListener('pointerup', end);
        handle.removeEventListener('pointercancel', end);
        if (handle.hasPointerCapture(e.pointerId)) handle.releasePointerCapture(e.pointerId);
        persist();
      };
      handle.addEventListener('pointermove', move);
      handle.addEventListener('pointerup', end);
      handle.addEventListener('pointercancel', end);
    });
    handle.addEventListener('keydown', event => {
      if (!['ArrowUp', 'ArrowDown', 'Home'].includes(event.key)) return;
      event.preventDefault();
      if (event.key === 'Home') { delete state.heights[key]; applyPanelHeights(); }
      else setHeight(target.getBoundingClientRect().height + (event.key === 'ArrowDown' ? 1 : -1) * (event.shiftKey ? 32 : 12));
      persist();
    });
  }
  for (const panel of asfPanels) {
    const summary = panel.querySelector('summary');
    addHeightHandle(summary.id, panel.querySelector('.asf-panel-body'), 'asf', summary.textContent.trim());
  }
  addHeightHandle('map', mapColumn?.querySelector('.geo-map'), 'map', 'Map');
  addHeightHandle('compose', $('compose-panel'), 'panel', 'Method', true);
  addHeightHandle('jobs', $('jobs-panel'), 'panel', 'Queue', true);
  addHeightHandle('viewer', $('viewer-panel'), 'panel', 'Results', true);
  addHeightHandle('point', document.querySelector('.selected-point-card'), 'card', 'Point');
  addHeightHandle('series', document.querySelector('.series-card'), 'card', 'Time series');
  addHeightHandle('provenance', $('result-provenance'), 'card', 'Provenance');
  const inspector = document.querySelector('.result-inspector');
  if (inspector) new MutationObserver(() => {
    const hadExtra = heightPanels.has('point-extra');
    addHeightHandle('point-extra', $('point-extra-details'), 'card', 'Additional metrics');
    if (!hadExtra && heightPanels.has('point-extra')) {
      const series = heightPanels.get('series');
      series?.target.after(series.handle);
    }
    applyPanelHeights();
  }).observe(inspector, {childList: true});
  window.addEventListener('resize', () => requestAnimationFrame(applyPanelHeights));
  const setAsfPanels = saved => {
    for (const panel of asfPanels) {
      const summary = panel.querySelector('summary');
      panel.open = typeof saved?.[summary.id] === 'boolean' ? saved[summary.id] : summary.id === 'asf-filters-heading';
    }
  };

  function persist() {
    if (!state.projectId) return;
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(() => {
      try {
        localStorage.setItem(storageKey(state.projectId), JSON.stringify({
          pane: state.pane, left: state.left, search: state.search, inspector: state.inspector, point: state.point, bottom: state.bottom,
          collapsed: state.collapsed, resultCollapsed: state.resultCollapsed, focus: state.focus, resultSelection: state.resultSelection, heights: state.heights,
          asfPanels: Object.fromEntries(asfPanels.map(panel => [panel.querySelector('summary').id, panel.open])),
        }));
      } catch { /* Layout remains available for this session when storage is unavailable. */ }
    }, 120);
  }
  const asfSide = document.querySelector('.search-side');
  function sizeAsfPanels() {
    if (!asfSide?.clientHeight) return;
    const headers=asfPanels.reduce((height,panel)=>height+panel.querySelector('summary').offsetHeight+2,0);
    const open=asfPanels.filter(panel=>panel.open).length || 1;
    const available=asfSide.clientHeight-headers-6*(asfPanels.length-1);
    asfSide.style.setProperty('--asf-panel-body-max',`${Math.max(55,Math.floor(available/open))}px`);
  }
  for (const panel of asfPanels) panel.addEventListener('toggle', ()=>{
    sizeAsfPanels(); applyPanelHeights(); persist();
  });
  if(asfSide) new ResizeObserver(sizeAsfPanels).observe(asfSide);

  function applyLayout() {
    root.style.setProperty('--workspace-left-width', `${state.left}px`);
    root.style.setProperty('--workspace-right-width', `${state.search}px`);
    root.style.setProperty('--workspace-search-width', `${state.search}px`);
    root.style.setProperty('--workspace-inspector-width', `${state.inspector}px`);
    root.style.setProperty('--workspace-point-width', `${state.point}px`);
    root.style.setProperty('--workspace-bottom-height', `${state.bottom}px`);
    const shell = document.querySelector('.app-shell');
    const grid = workspace();
    const discovery = document.querySelector('.discovery-grid');
    applyPanelHeights();
    shell?.classList.toggle('focus-layout', state.focus);
    const panels = currentStage() === 'results' ? state.resultCollapsed : state.collapsed;
    grid?.classList.toggle('left-collapsed', panels.left);
    grid?.classList.toggle('right-collapsed', panels.right);
    grid?.classList.toggle('bottom-collapsed', state.collapsed.bottom);
    grid?.classList.toggle('focus-layout', state.focus);
    discovery?.classList.toggle('left-collapsed', state.collapsed.left);
    discovery?.classList.toggle('right-collapsed', state.collapsed.right || state.focus);
    for (const [side, id] of [['left', 'workspace-left-toggle'], ['right', 'workspace-right-toggle'], ['bottom', 'workspace-bottom-toggle'], ['focus', 'workspace-focus-toggle']]) {
      const button = $(id);
      if (!button) continue;
      const stage = currentStage();
      if (side !== 'focus') button.hidden = !(stage === 'data' && (side === 'left' || side === 'right') || stage === 'results' && (side === 'left' || side === 'right' || side === 'bottom'));
      const pressed = side === 'focus' ? state.focus : (stage === 'results' ? {...state.resultCollapsed, bottom: state.collapsed.bottom} : state.collapsed)[side];
      const labels = side === 'focus'
        ? (pressed ? ['Відновити панелі', 'Restore panels'] : ['Розгорнути робочу область', 'Expand workspace'])
        : side === 'left'
          ? (pressed ? ['Розгорнути ліву панель', 'Expand left panel'] : ['Згорнути ліву панель', 'Collapse left panel'])
          : side === 'right'
            ? (pressed ? ['Розгорнути праву панель', 'Expand right panel'] : ['Згорнути праву панель', 'Collapse right panel'])
            : (pressed ? ['Розгорнути нижню панель', 'Expand bottom panel'] : ['Згорнути нижню панель', 'Collapse bottom panel']);
      const label = window.sarvexT?.(...labels) || labels[0];
      button.setAttribute('aria-pressed', String(pressed));
      button.setAttribute('aria-label', label);
      button.title = label;
    }
    const resetButton = $('workspace-reset-layout');
    if (resetButton) {
      const label = window.sarvexT?.('Відновити типовий макет', 'Restore default layout') || 'Відновити типовий макет';
      resetButton.setAttribute('aria-label', label); resetButton.title = label;
    }
    requestAnimationFrame(() => window.sarvexAppResize?.());
  }

  function resetLayout() {
    resetLayoutState();
    setAsfPanels();
    applyLayout();
    setPane('table', false);
    persist();
  }

  function setPane(name, save = true) {
    const supported = ['table', 'quality', 'log', 'artifacts', 'reports', 'fusion'];
    const pane = supported.includes(name) ? name : 'table';
    state.pane = pane;
    for (const button of document.querySelectorAll('[data-results-pane]')) {
      const active = button.dataset.resultsPane === pane;
      button.setAttribute('aria-selected', String(active));
      button.tabIndex = active ? 0 : -1;
    }
    for (const body of document.querySelectorAll('[data-results-pane-body]')) {
      body.hidden = body.dataset.resultsPaneBody !== pane;
    }
    if (save) persist();
    window.dispatchEvent(new CustomEvent('sarvex-results-pane-change', {detail: {pane}}));
    requestAnimationFrame(() => window.sarvexAppResize?.());
  }

  function setProject(projectId) {
    const nextProjectId = projectId || null;
    if (state.projectId === nextProjectId) return;
    state.projectId = nextProjectId;
    state.resultSelection = null;
    resetLayoutState();
    let savedPanels;
    if (state.projectId) {
      try {
        const saved = JSON.parse(localStorage.getItem(storageKey(state.projectId)) || 'null');
        if (saved && typeof saved === 'object') {
          state.pane = saved.pane || 'table';
          state.left = clamp(saved.left, 180, 520) || 264;
          state.search = clamp(saved.search ?? saved.right, 210, 560) || 316;
          state.inspector = clamp(saved.inspector ?? saved.right, 220, 560) || 316;
          state.point = clamp(saved.point || 240, 180, 480);
          state.bottom = clamp(saved.bottom, 110, 460) || 184;
          if (saved.heights && typeof saved.heights === 'object') {
            state.heights = Object.fromEntries(Object.entries(saved.heights)
              .filter(([key,value]) => typeof key === 'string' && Number.isFinite(value) && value > 0 && value <= 10000));
          }
          state.collapsed = {left: Boolean(saved.collapsed?.left), right: Boolean(saved.collapsed?.right), bottom: Boolean(saved.collapsed?.bottom)};
          state.resultCollapsed = {left: Boolean(saved.resultCollapsed?.left), right: Boolean(saved.resultCollapsed?.right)};
          state.focus = Boolean(saved.focus);
          state.resultSelection = saved.resultSelection && typeof saved.resultSelection === 'object' ? saved.resultSelection : null;
          savedPanels = saved.asfPanels;
        }
      } catch { /* Ignore an invalid local UI snapshot and use defaults. */ }
    }
    setAsfPanels(savedPanels);
    applyLayout();
    setPane(state.pane, false);
    syncActions();
  }

  function currentStage() { return $('home')?.dataset.workspaceStage || 'data'; }
  function syncActions() {
    const action = $('workspace-primary-action');
    const exportButton = $('workspace-export-action');
    const exportXlsxButton = $('workspace-export-xlsx-action');
    const stage = currentStage();
    if (action) {
      const labels = {
        data: ['До параметрів і обробки', 'To settings and processing'], method: ['До параметрів і обробки', 'To settings and processing'],
        processing: ['До результатів', 'To results'], results: ['Карта й точка', 'Map and point'],
      };
      action.textContent = window.sarvexT?.(...(labels[stage] || labels.data)) || labels[stage]?.[0] || 'Далі';
      action.hidden=stage==='results';
      action.disabled=stage==='method'&&Boolean($('submit')?.disabled);
    }
    if (exportButton) {
      const selected = Boolean(state.resultSelection?.query && state.resultSelection?.jobId);
      exportButton.hidden = stage !== 'results' || !selected;
      exportButton.disabled = !selected;
    }
    if (exportXlsxButton) {
      const selected = Boolean(state.resultSelection?.query && state.resultSelection?.jobId);
      exportXlsxButton.hidden = stage !== 'results' || !selected;
      exportXlsxButton.disabled = !selected;
    }
    const report = $('workspace-report-action');
    if (report) {
      const selected = Boolean(state.resultSelection?.query && state.resultSelection?.jobId);
      report.hidden = stage !== 'results';
      report.disabled = !selected;
    }
  }

  function moveResultsPanels() {
    const quality = $('results-quality-pane'), logPane = $('results-log-pane'), artifacts = $('results-artifacts-pane');
    if (quality) {
      for (const id of ['comparison-panel', 'comparison-report-panel']) {
        const panel = $(id); if (panel && panel.parentElement !== quality) quality.append(panel);
      }
    }
    if (logPane) {
      const log = $('log');
      const section = log?.closest('section.panel');
      if (section && section.parentElement !== logPane) logPane.append(section);
    }
    const special = $('workflow-screen-panel');
    if (special && artifacts && special.parentElement !== artifacts) artifacts.append(special);
  }

  function startResize(handle, event) {
    if (event.button !== 0) return;
    const kind = handle.dataset.resize;
    const grid = workspace();
    const discovery = document.querySelector('.discovery-grid');
    const content = $('viewer-content');
    const rect = (kind === 'data' ? discovery : kind === 'inspector' ? content : grid)?.getBoundingClientRect();
    if (!rect) return;
    event.preventDefault();
    const start = {x: event.clientX, y: event.clientY, left: state.left, search: state.search, inspector: state.inspector, point: state.point, bottom: state.bottom, rect};
    handle.setPointerCapture?.(event.pointerId);
    const move = moveEvent => {
      const dx = moveEvent.clientX - start.x, dy = moveEvent.clientY - start.y;
      if (kind === 'stage') state.left = clamp(start.left + dx, 180, Math.min(520, rect.width - 360));
      else if (kind === 'data' || kind === 'method') state.search = clamp(start.search - dx, 210, Math.min(560, rect.width - 300));
      else if (kind === 'point') state.point = clamp(start.point + dx, 180, Math.min(480, rect.width - state.inspector - 320));
      else if (kind === 'inspector') state.inspector = clamp(start.inspector - dx, 220, Math.min(560, rect.width - state.point - 320));
      else if (kind === 'bottom') state.bottom = clamp(start.bottom - dy, 110, Math.min(460, rect.height - 140));
      handle.setAttribute('aria-valuenow', String(Math.round(kind === 'stage' ? state.left : ['data','method'].includes(kind) ? state.search : kind === 'point' ? state.point : kind === 'inspector' ? state.inspector : state.bottom)));
      applyLayout();
    };
    const end = endEvent => {
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('pointerup', end);
      handle.removeEventListener('pointercancel', end);
      if (handle.hasPointerCapture?.(endEvent.pointerId)) handle.releasePointerCapture(endEvent.pointerId);
      persist();
    };
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', end);
    handle.addEventListener('pointercancel', end);
  }

  for (const button of document.querySelectorAll('[data-results-pane]')) {
    button.addEventListener('click', () => {
      if(state.collapsed.bottom){state.collapsed.bottom=false;applyLayout();}
      setPane(button.dataset.resultsPane);
    });
    button.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      const tabs = [...document.querySelectorAll('[data-results-pane]')];
      const index = tabs.indexOf(button);
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
        : (index + (event.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length;
      event.preventDefault(); tabs[next].focus(); tabs[next].click();
    });
  }
  for (const handle of document.querySelectorAll('[data-resize]')) {
    handle.addEventListener('pointerdown', event => startResize(handle, event));
    handle.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
      event.preventDefault(); const step = event.shiftKey ? 32 : 12; const kind = handle.dataset.resize;
      if (kind === 'stage') state.left = clamp(state.left + (event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0), 180, 520);
      else if (kind === 'data' || kind === 'method') state.search = clamp(state.search + (event.key === 'ArrowLeft' ? step : event.key === 'ArrowRight' ? -step : 0), 210, 560);
      else if (kind === 'point') state.point = clamp(state.point + (event.key === 'ArrowLeft' ? -step : event.key === 'ArrowRight' ? step : 0), 180, 480);
      else if (kind === 'inspector') state.inspector = clamp(state.inspector + (event.key === 'ArrowLeft' ? step : event.key === 'ArrowRight' ? -step : 0), 220, 560);
      else state.bottom = clamp(state.bottom + (event.key === 'ArrowUp' ? step : event.key === 'ArrowDown' ? -step : 0), 110, 460);
      applyLayout(); persist();
    });
  }
  $('workspace-left-toggle')?.addEventListener('click', () => { const panels=currentStage()==='results'?state.resultCollapsed:state.collapsed; panels.left=!panels.left; applyLayout(); persist(); });
  $('workspace-right-toggle')?.addEventListener('click', () => { const panels=currentStage()==='results'?state.resultCollapsed:state.collapsed; panels.right=!panels.right; applyLayout(); persist(); });
  $('workspace-bottom-toggle')?.addEventListener('click', () => { state.collapsed.bottom = !state.collapsed.bottom; applyLayout(); persist(); });
  $('workspace-focus-toggle')?.addEventListener('click', () => { state.focus = !state.focus; applyLayout(); persist(); });
  $('workspace-reset-layout')?.addEventListener('click', resetLayout);
  $('workspace-primary-action')?.addEventListener('click', () => {

    const next = {data: 'processing', method: 'processing', processing: 'results'}[currentStage()];
    if (next) document.querySelector(`[data-project-stage="${next}"]`)?.click();
    else setPane('table');
  });
  if($('submit'))new MutationObserver(syncActions).observe($('submit'),{attributes:true,attributeFilter:['disabled']});
  $('workspace-export-action')?.addEventListener('click', () => $('export-observation')?.click());
  $('workspace-export-xlsx-action')?.addEventListener('click', () => window.sarvexExportObservationXlsx?.());
  $('workspace-report-action')?.addEventListener('click', () => window.sarvexCreateObservationReport?.());
  window.addEventListener('sarvex-result-selection', event => {
    state.resultSelection = event.detail && typeof event.detail === 'object' ? event.detail : null;
    syncActions(); persist();
  });
  window.addEventListener('sarvex-stage-change', event => {
    const stage = event.detail?.stage;
    if ($('home')) $('home').dataset.workspaceStage = stage || '';
    const grid = workspace();
    if (grid) {
      grid.classList.toggle('workflow-results', stage === 'results');
      grid.classList.toggle('workflow-method', stage === 'method');
      grid.classList.toggle('workflow-processing', stage === 'processing');
      grid.classList.toggle('workflow-single', stage === 'results');
    }
    const methodPanel=$('method-map-panel'),splitter=$('workspace-stage-splitter');
    if(methodPanel)methodPanel.hidden=stage!=='method';
    window.sarvexMapSetReadOnly?.(false);
    if(splitter){splitter.dataset.resize='stage';
      splitter.setAttribute('aria-label','Змінити ширину панелей проекту');}
    const data = $('asf-stack-panel');
    if (data) data.hidden = stage !== 'data';
    const results = $('results-bottom-panel');
    if (results) results.hidden = stage !== 'results';
    const bottomSplitter = $('workspace-bottom-splitter');
    if (bottomSplitter) bottomSplitter.hidden = stage !== 'results';
    $('results-subnav')?.toggleAttribute('hidden', stage !== 'results');
    applyLayout();
    syncActions();
    requestAnimationFrame(applyPanelHeights);
    requestAnimationFrame(() => window.sarvexAppResize?.());
  });
  window.addEventListener('sarvex-open-results-pane', event => {
    const pane = event.detail?.pane || 'table';
    if (currentStage() !== 'results') document.querySelector('[data-project-stage="results"]')?.click();
    setPane(pane);
  });
  window.sarvexWorkspaceSetProject = setProject;
  window.sarvexWorkspaceRefreshLabels = applyLayout;
  window.sarvexWorkspaceGetResultSelection = () => state.resultSelection;
  window.sarvexWorkspaceSetPane = setPane;
  window.sarvexWorkspaceGetPane = () => state.pane;
  window.sarvexWorkspaceGetStage = currentStage;
  window.sarvexWorkspaceSetStage = stage => window.dispatchEvent(new CustomEvent('sarvex-stage-change', {detail: {stage}}));
  $('method-back-to-area')?.addEventListener('click', () => document.querySelector('[data-project-stage="data"]')?.click());
  moveResultsPanels();
  setPane('table', false);
  applyLayout();
  syncActions();
})();

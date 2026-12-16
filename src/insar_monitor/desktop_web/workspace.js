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
    bottom: 184,
    collapsed: {left: false, right: false, bottom: true},
    focus: false,
    resultSelection: null,
    saveTimer: 0,
  };
  const resetLayoutState = () => {
    state.pane = 'table';
    state.left = 264; state.search = 316; state.inspector = 316; state.bottom = 184;
    state.collapsed = {left: false, right: false, bottom: true};
    state.focus = false;
  };
  const clamp = (value, min, max) => Math.max(min, Math.min(max, Number(value) || 0));
  const storageKey = id => `sarvex-workspace-v1:${encodeURIComponent(id)}`;
  const asfPanels = [...document.querySelectorAll('.asf-side-panel')];
  const mapColumn = document.querySelector('.discovery-grid .map-column');
  const discoveryGrid = document.querySelector('.discovery-grid');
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
          pane: state.pane, left: state.left, search: state.search, inspector: state.inspector, bottom: state.bottom,
          collapsed: state.collapsed, focus: state.focus, resultSelection: state.resultSelection,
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
  for (const panel of asfPanels) panel.addEventListener('toggle', ()=>{sizeAsfPanels();persist();});
  if(asfSide) new ResizeObserver(sizeAsfPanels).observe(asfSide);

  function applyLayout() {
    root.style.setProperty('--workspace-left-width', `${state.left}px`);
    root.style.setProperty('--workspace-right-width', `${state.search}px`);
    root.style.setProperty('--workspace-search-width', `${state.search}px`);
    root.style.setProperty('--workspace-inspector-width', `${state.inspector}px`);
    root.style.setProperty('--workspace-bottom-height', `${state.bottom}px`);
    const shell = document.querySelector('.app-shell');
    const grid = workspace();
    const discovery = document.querySelector('.discovery-grid');
    shell?.classList.toggle('focus-layout', state.focus);
    grid?.classList.toggle('left-collapsed', state.collapsed.left);
    grid?.classList.toggle('right-collapsed', state.collapsed.right);
    grid?.classList.toggle('bottom-collapsed', state.collapsed.bottom);
    grid?.classList.toggle('focus-layout', state.focus);
    discovery?.classList.toggle('left-collapsed', state.collapsed.left);
    discovery?.classList.toggle('right-collapsed', state.collapsed.right || state.focus);
    for (const [side, id] of [['left', 'workspace-left-toggle'], ['right', 'workspace-right-toggle'], ['bottom', 'workspace-bottom-toggle'], ['focus', 'workspace-focus-toggle']]) {
      const button = $(id);
      if (!button) continue;
      const pressed = side === 'focus' ? state.focus : state.collapsed[side];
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
          state.bottom = clamp(saved.bottom, 110, 460) || 184;
          state.collapsed = {left: Boolean(saved.collapsed?.left), right: Boolean(saved.collapsed?.right), bottom: Boolean(saved.collapsed?.bottom)};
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
        data: ['До методу', 'To method'], method: ['Додати до черги', 'Add to queue'],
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
    const start = {x: event.clientX, y: event.clientY, left: state.left, search: state.search, inspector: state.inspector, bottom: state.bottom, rect};
    handle.setPointerCapture?.(event.pointerId);
    const move = moveEvent => {
      const dx = moveEvent.clientX - start.x, dy = moveEvent.clientY - start.y;
      if (kind === 'stage') state.left = clamp(start.left + dx, 180, Math.min(520, rect.width - 360));
      else if (kind === 'data' || kind === 'method') state.search = clamp(start.search - dx, 210, Math.min(560, rect.width - 300));
      else if (kind === 'inspector') state.inspector = clamp(start.inspector - dx, 220, Math.min(560, rect.width - 360));
      else if (kind === 'bottom') state.bottom = clamp(start.bottom - dy, 110, Math.min(460, rect.height - 140));
      handle.setAttribute('aria-valuenow', String(Math.round(kind === 'stage' ? state.left : ['data','method'].includes(kind) ? state.search : kind === 'inspector' ? state.inspector : state.bottom)));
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
      else if (kind === 'inspector') state.inspector = clamp(state.inspector + (event.key === 'ArrowLeft' ? step : event.key === 'ArrowRight' ? -step : 0), 220, 560);
      else state.bottom = clamp(state.bottom + (event.key === 'ArrowUp' ? step : event.key === 'ArrowDown' ? -step : 0), 110, 460);
      applyLayout(); persist();
    });
  }
  $('workspace-left-toggle')?.addEventListener('click', () => { state.collapsed.left = !state.collapsed.left; applyLayout(); persist(); });
  $('workspace-right-toggle')?.addEventListener('click', () => { state.collapsed.right = !state.collapsed.right; applyLayout(); persist(); });
  $('workspace-bottom-toggle')?.addEventListener('click', () => { state.collapsed.bottom = !state.collapsed.bottom; applyLayout(); persist(); });
  $('workspace-focus-toggle')?.addEventListener('click', () => { state.focus = !state.focus; applyLayout(); persist(); });
  $('workspace-reset-layout')?.addEventListener('click', resetLayout);
  $('workspace-primary-action')?.addEventListener('click', () => {
    if(currentStage()==='method'){$('job-form')?.requestSubmit($('submit'));return;}
    const next = {data: 'method', processing: 'results'}[currentStage()];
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
      grid.classList.toggle('workflow-single', stage === 'results');
    }
    const methodPanel=$('method-map-panel'),methodHost=$('method-map-host'),splitter=$('workspace-stage-splitter');
    if(methodPanel)methodPanel.hidden=stage!=='method';
    if(mapColumn&&discoveryGrid){
      if(stage==='method')methodHost.append(mapColumn);
      else discoveryGrid.insertBefore(mapColumn,$('workspace-data-splitter'));
    }
    window.sarvexMapSetReadOnly?.(stage==='method');
    if(splitter){splitter.dataset.resize=stage==='method'?'method':'stage';
      splitter.setAttribute('aria-label',stage==='method'?'Змінити ширину параметрів':'Змінити ширину панелей проекту');}
    const data = $('asf-stack-panel');
    if (data) data.hidden = stage !== 'data';
    const results = $('results-bottom-panel');
    if (results) results.hidden = stage !== 'results';
    const bottomSplitter = $('workspace-bottom-splitter');
    if (bottomSplitter) bottomSplitter.hidden = stage !== 'results';
    $('results-subnav')?.toggleAttribute('hidden', stage !== 'results');
    syncActions();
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
  moveResultsPanels();
  setPane('table', false);
  applyLayout();
  syncActions();
})();

'use strict';
(() => {
  // Counts represent published pairs or engine-reported workflow progress.
  window.sarvexJobMeter=(job,pairs=null)=>{
    const tr=(uk,en)=>window.sarvexT?.(uk,en)??uk;
    const box=document.createElement('div');box.className='prep-job-meter';
    const caption=document.createElement('small'), bar=document.createElement('progress');
    const workflow=job.progress?.workflow, state=job.state;
    const parts=[];
    if(pairs && pairs.total>0){
      bar.max=pairs.total;bar.value=pairs.done;
      parts.push(tr('Готові пари','Published pairs')+' '+pairs.done+'/'+pairs.total);
    }else if(state==='COMPLETED'){
      bar.max=1;bar.value=1;parts.push('100%');
    }else if(Number.isFinite(workflow?.overall_fraction)){
      bar.max=100;bar.value=Math.min(99,Math.max(0,workflow.overall_fraction*100));
      parts.push((workflow.overall_exact?'':'≥ ')+Math.floor(bar.value)+'%');
    }else{
      bar.removeAttribute('value');parts.push(tr('Очікуємо дані про прогрес','Waiting for progress data'));
    }
    const start=Date.parse(job.started_utc), end=Date.parse(job.finished_utc);
    const seconds=Number.isFinite(start)?Math.max(0,Math.floor(((Number.isFinite(end)?end:Date.now())-start)/1000)):null;
    const duration=n=>{
      const h=Math.floor(n/3600),m=Math.floor(n%3600/60),s=n%60;
      return (h?h+':':'')+String(m).padStart(2,'0')+':'+String(s).padStart(2,'0');
    };
    if(seconds!==null)parts.push(tr('Минуло','Elapsed')+' '+duration(seconds));
    if(pairs && pairs.done>0 && pairs.done<pairs.total && seconds>0 &&
       ['RUNNING','CANCELLING'].includes(state))
      parts.push(tr('Орієнтовно до завершення пар','Estimated time for remaining pairs')+' '+duration(Math.ceil(seconds*(pairs.total-pairs.done)/pairs.done)));
    caption.textContent=parts.join(' · ');
    bar.setAttribute('aria-label',tr('Прогрес обробки','Processing progress'));
    box.append(caption,bar);return box;
  };
  const runs = '/api/processing/iw-runs';
  const pending = (job) => ['RUNNING', 'QUEUED', 'CANCELLING'].includes(job.state);
  const drafts = new Map();
  function mount(c) {
    const {
      tr,
      node,
      button,
      label,
      map,
      right,
      actions,
      dem,
      algorithm,
      prior,
      tolerance,
      master,
      pol,
      precise,
      kind,
      pid,
      items,
      val,
      flush,
      error,
      active,
      availability,
      pickDEM,
    } = c;
    let plan, area, key, automaticPath, demJob, current, pendingPlan, pendingDem, pendingRun;
    let generation = 0,
      disposed = false,
      busy = false,
      blocked = false,
      settings = {},
      reason = '',
      lastMode;
    const ps = kind === 'safe_ps';
    const terrain = node('select');
    terrain.add(new Option('Copernicus GLO-30 · EGM2008', 'auto'));
    terrain.add(new Option(tr('Власний DEM', 'Manual DEM'), 'manual'));
    if (dem.value.trim() || c.original) terrain.value = 'manual';
    const all = () => true;
    const pane = node('section', 'iw-panel'),
      summary = node('div', 'iw-coverage'),
      fields = node('div', 'iw-fields'),
      history = node('div', 'iw-history'),
      demStatus = node('div', 'iw-status'),
      demMeter = node('div'),
      demTools = node('div', 'prep-actions'),
      retry = button(tr('Повторити DEM', 'Retry DEM'), () => prepare(generation)),
      stopDEM = button(tr('Скасувати DEM', 'Cancel DEM'), async () => {
        try {
          await api('/api/jobs/' + demJob.id + '/cancel', {});
        } catch (e) {
          error(e);
        }
      });
    stopDEM.hidden = retry.hidden = true;
    summary.setAttribute('aria-live', 'polite');
    demStatus.setAttribute('role', 'status');
    demTools.append(retry, stopDEM);
    const credit = node(
      'small',
      'prep-facts',
      tr(
        'Автоматично з AWS і PROJ. Передаються номери плиток. DSM враховує будівлі та рослинність.',
        'Automatic downloads from AWS and PROJ disclose tile IDs. DSM includes structures and vegetation.',
      ),
    );
    const run = button(tr('Запустити всю AOI', 'Run entire AOI'), start, 'primary');
    run.dataset.action = 'run-all-iw';
    const ties = node('input'),
      step = node('input'),
      joint = node('details');
    ties.type = 'checkbox';
    ties.checked = true;
    joint.open = true;
    step.type = 'number';
    step.min = '.01';
    step.max = '30';
    step.step = 'any';
    step.value = '1';
    joint.append(
      node('summary', '', tr('Узгодження IFG у перекритті', 'Overlap phase ties')),
      label(tr('Повторно обчислити IFG на спільній сітці', 'Recompute IFGs on a shared grid'), ties),
      label(tr('Макс. крок, кутові секунди', 'Max spacing, arc seconds'), step),
      node(
        'small',
        '',
        tr(
          'Додатковий прохід SAR потребує диска й часу. Для режиму geometry. Окремі ряди PS і SBAS зберігаються.',
          'An extra SAR pass uses time and disk. Geometry mode only. PS and SBAS series remain separate.',
        ),
      ),
    );
    const merged = node('input'),
      sceneControls = node('div', 'iw-shared'),
      datum = node('select'),
      cell = node('div', 'iw-reference'),
      row = node('input'),
      col = node('input'),
      spacing = node('input'),
      gridInfo = node('small'),
      solver = node('textarea');
    merged.type = 'checkbox';
    merged.checked = true;
    merged.dataset.action = 'joint-iw';
    const mergeLabel = label(
      tr('Одна карта й часовий ряд для всієї AOI', 'One map and time series for the AOI'),
      merged,
    );
    datum.add(new Option(tr('Автоматична відносна опора', 'Automatic relative reference'), 'auto'));
    datum.add(new Option(tr('Комірка сітки', 'Grid cell'), 'cell'));
    const fallback = node('input');
    fallback.type = 'checkbox';
    fallback.checked = true;
    const fallbackLabel = label(
      tr(
        'Якщо фазовий зв’язок відхилено, обробити IW окремо з власними опорами',
        'If phase ties fail, process IWs separately with independent references',
      ),
      fallback,
    );
    datum.onchange = () => {
      cell.hidden = datum.value === 'auto';
      fallbackLabel.hidden = !cell.hidden;
    };
    row.type = col.type = spacing.type = 'number';
    row.min = col.min = '0';
    spacing.min = '.01';
    spacing.max = '30';
    spacing.step = 'any';
    spacing.value = '1';
    cell.hidden = true;
    cell.append(
      label(tr('Рядок від 0', 'Row from 0'), row),
      label(tr('Стовпець від 0', 'Column from 0'), col),
    );
    function gridLabel() {
      if (!plan || !Number(spacing.value)) return;
      const [w, s, e, n] = plan.bbox;
      const size = Number(spacing.value) / 3600;
      const width = Math.ceil((e - w) / size),
        height = Math.ceil((n - s) / size);
      gridInfo.textContent =
        width + ' × ' + height + ' · ' + tr('початок на північному заході', 'origin at northwest');
      row.max = String(height - 1);
      col.max = String(width - 1);
    }
    spacing.oninput = gridLabel;
    solver.rows = 5;
    solver.value = JSON.stringify(
      ps
        ? { parameters: {}, ps_points: { window: null, stride: [1, 1] } }
        : { parameters: { uncertainty_mode: 'none' } },
      null,
      2,
    );
    function controlFile() {
      const file = node('input');
      file.type = 'file';
      file.accept = '.json,application/json';
      file.dataset.action = 'esd-control';
      return file;
    }
    async function readControl(file) {
      const chosen = file.files[0];
      if (!chosen || !chosen.size || chosen.size > 512 * 1024)
        throw Error(tr('Оберіть JSON до 512 КіБ', 'Choose a JSON file up to 512 KiB'));
      return chosen.text();
    }
    const evidence = controlFile();
    const evidenceLabel = label(
      tr('Незалежні виміри ESD · JSON за наявності', 'Independent ESD measurements · optional JSON'),
      evidence,
    );
    const controls = node('details');
    controls.append(node('summary', '', tr('Параметри інверсії', 'Solver options') + ' · JSON'), solver);
    sceneControls.append(
      node(
        'small',
        '',
        tr(
          'Спершу узгоджуємо фазу, потім обчислюємо один відносний ряд. Автоматична опора використовує когерентність на всіх парах. Її нерухомість не підтверджено.',
          'Phase alignment precedes one relative inversion. Automatic reference ranking uses coherence on every pair. Reference stability is unverified.',
        ),
      ),
      label(tr('Макс. крок, кутові секунди', 'Max spacing, arc seconds'), spacing),
      gridInfo,
      label(tr('Спільна опора', 'Shared reference'), datum),
      cell,
      fallbackLabel,
      evidenceLabel,
      controls,
    );
    merged.onchange = () => {
      if (plan) references();
      availability();
    };
    const review = node(
      'small',
      'prep-facts',
      tr(
        'Один запуск виконає кореєстрацію та аналіз без паузи. Задайте опору окремо для кожної IW і burst.',
        'One launch runs coregistration and analysis without pausing. Specify each IW and burst reference.',
      ),
    );
    const demLabel = label(tr('Початковий DEM', 'Initial DEM'), terrain);
    const chooseManual=button(tr('Вибрати файл DEM','Choose DEM file'),()=>pickDEM());
    const methodLabel = label(tr('Метод кореєстрації', 'Coregistration method'), algorithm);
    const toleranceLabel = label(tr('Допуск залишку ESD, пікселі','ESD residual tolerance, pixels'), tolerance);
    const singlePriorLabel = label(tr('ESD prior · JSON','ESD prior · JSON'), prior);
    const priorMode = node('select'), priorModeLabel = label(tr('Оцінка ESD prior','ESD prior estimation'), priorMode);
    priorMode.add(new Option(tr('Автоматично','Automatic'),'auto'));
    priorMode.add(new Option(tr('Власний prior','Explicit prior'),'explicit'));
    const defaultTolerance = '0.01'; // PairConfig default, in pixels
    if (window.sarvexProcessingTechnical && prior.value.trim()) priorMode.value = 'explicit';
    if (!window.sarvexProcessingTechnical) algorithm.value = 'esd';
    if (!window.sarvexProcessingTechnical || !(Number(tolerance.value) > 0)) tolerance.value = defaultTolerance;
    priorMode.onchange = () => { if (plan) references(); availability(); };
    const modeNote = node('small','prep-facts');
    pane.append(summary, demLabel, chooseManual, credit, demStatus, demMeter, demTools,
      methodLabel, modeNote, priorModeLabel, toleranceLabel, singlePriorLabel);
    right.prepend(pane);
    const body = node('section', 'iw-panel');
    body.append(mergeLabel, review, fields, sceneControls, joint);
    right.append(body);
    pane.after(history);
    let launchBusy = false, launchError = '', progressIssue = '', submissionProgress = null;
    const submissionKey = 'sarvex-aoi-submission:' + (pid || 'local') + ':' + kind;
    let pendingSubmission;
    try { pendingSubmission = sessionStorage.getItem(submissionKey); } catch {}
    function rememberSubmission(id) {
      pendingSubmission = id;
      try {
        if (id) sessionStorage.setItem(submissionKey, id);
        else sessionStorage.removeItem(submissionKey);
      } catch {}
    }
    function deadline(promise, ms) {
      let timer;
      return Promise.race([promise, new Promise((_, reject) => {
        timer=setTimeout(()=>reject(Error(tr('Локальний сервер не відповідає. Перевірте стан запуску.',
          'Local server did not respond. Check the submission status.'))), ms);
      })]).finally(()=>clearTimeout(timer));
    }
    const progressDialog = node('dialog', 'aoi-progress-dialog');
    progressDialog.setAttribute('aria-label', tr('Прогрес обробки AOI', 'AOI processing progress'));
    const progressBody = node('div', 'aoi-progress-body');
    const progressHeader = node('header');
    progressHeader.append(node('strong','',tr('Прогрес обробки AOI','AOI processing progress')),
      button(tr('Закрити','Close'), () => progressDialog.close()));
    const progressFooter = node('footer');
    const cancelProgress = button(tr('Перервати','Interrupt'), async () => {
      if (launchBusy && pendingSubmission) {
        cancelProgress.disabled = true;
        try {
          const result = await api(submissions + pendingSubmission + '/cancel', {});
          if (result.state === 'COMPLETED' && result.batch_id)
            await api(runs + '/' + result.batch_id + '/cancel', {});
        } catch (e) { error(e); }
        finally { cancelProgress.disabled = false; }
      } else if (current?.state === 'ACTIVE') await follow(current.id, 'cancel');
    });
    const removeProgress = button(tr('Видалити запуск','Remove run'), async () => {
      if (!current?.id || !window.confirm(tr(
        'Прибрати запуск зі списку і перервати активні завдання? Файли та результати залишаться.',
        'Remove this run from the list and interrupt active jobs? Files and results will be retained.'))) return;
      await window.sarvexRemoveRun({id:current.id,batch:true,active:current.state==='ACTIVE',
        children:Object.values(current.children||{}).map(job=>job.id)});
      current = null; clearTimeout(pendingRun); pollVersion++;
      history.replaceChildren(); progressDialog.close(); renderProgress(); availability();
      await window.sarvexReloadRunHistory?.(pid);
    });
    progressFooter.append(cancelProgress, removeProgress);
    progressDialog.append(progressHeader, progressBody, progressFooter);
    c.dlg.append(progressDialog);
    const progressButton = button(tr('Прогрес','Progress'), () => {
      openProgress();
      if (pendingSubmission && !launchBusy) resumeSubmission();
    });
    progressButton.hidden = true;
    actions.append(progressButton);
    const stepNames = {
      prepare: tr('Підготовка','Preparation'), orbits: tr('Орбіти','Orbits'),
      safe: tr('Читання SAFE','Read SAFE'), dem: 'DEM', roi: tr('Обрізання AOI','Crop AOI'),
      reference: tr('Опорний знімок','Reference image'), coreg: tr('Кореєстрація','Coregistration'),
      sar_products: tr('SAR продукти','SAR products'), stack_verify: tr('Перевірка стеку','Stack verification'),
      input: tr('Перевірка входів','Input validation'), invert: tr('Інверсія SBAS','SBAS inversion'),
      verify: tr('Перевірка результату','Output verification'), solve: tr('Інверсія PS','PS inversion'),
      select: tr('Вибір PS','PS selection'), unwrap: tr('Розгортання фази','Phase unwrapping'),
      estimate: tr('Оцінювання PS','PS estimation'), write: tr('Запис результатів','Write results'),
      scene_prepare: tr('Підготовка IW','Prepare IWs'), scene_ties: tr('Узгодження фази','Phase alignment'),
      scene_mosaic: tr('Зшивання','Mosaicking'), scene_export: tr('Експорт стеку','Stack export'),
      scene: tr('Об’єднання IW','Combine IWs'), publish: tr('Публікація','Publish'),
    };
    function stepName(id) {
      if (!id) return tr('Очікуємо дані','Waiting for data');
      const [base, burst] = id.split(':');
      return (stepNames[base] || base) + (burst === undefined ? '' : ' · B' + burst);
    }
    function meter(title, value, exact, detail = '') {
      const box = node('div','aoi-progress-meter');
      const bar = node('progress');
      bar.max = 1;
      if (Number.isFinite(value)) bar.value = Math.max(0, Math.min(1,value));
      bar.setAttribute('aria-label',title);
      const percent = Number.isFinite(value) ? (exact ? '' : '≥ ') + Math.floor(bar.value*100) + '%' :
        tr('Невідомо','Unknown');
      box.append(node('strong','',title + ' · ' + percent),bar);
      if (detail) box.append(node('small','',detail));
      return box;
    }
    function exclusionSummary(batch) {
      const info = batch?.esd_exclusions, control = batch?.auto_esd;
      if (!info && !control?.reason && control?.state !== 'REVIEW' && !batch?.auto_esd_pending) return null;
      const box = node('section', 'iw-fields');
      if (batch.auto_esd_pending) box.append(node('small', '', tr(
        'Автоматична перевірка заблокованих пар…', 'Automatically reviewing blocked pairs…')));
      if (control?.state === 'REVIEW') box.append(node('small', 'iw-gap', tr(
        'Перегляньте причини та виберіть дати для нового запуску. Дати залишаються в початковому запуску.',
        'Review the reasons and select dates for a new run. The original run retains all dates.')));
      if (info?.dates?.length) {
        box.append(node('strong', '', tr('Виключені пари ESD', 'Excluded ESD pairs')));
        for (const day of info.dates) {
          const reasons = Object.entries(info.reasons?.[day] || {}).map(([iw, reason]) => iw + ' · ' + reason).join(' | ');
          box.append(node('small', 'iw-gap', (info.reference_date ? info.reference_date + ' → ' : '') + day + ' · ' + reasons));
        }
      }
      if (control?.reason) {
        const reason=String(control.reason);
        box.append(node('small', 'iw-gap', reason.includes('ESD_EXCLUSION_SUPPORT')
          ? tr('Повтор зупинено. Після відхилення пар залишилося менше двох дат.',
               'Retry stopped. Fewer than two dates remain after rejecting pairs.')
          : tr('Автоматичний повтор зупинено', 'Automatic retry stopped') + ' · ' + reason));
      }
      if (['REVIEW', 'STOPPED'].includes(control?.state)) {
        const groups=new Map();
        for (const [day, reasons] of Object.entries(control.rejected || {}))
          for (const [iw, reason] of Object.entries(reasons)) {
            const key=JSON.stringify([iw,reason]);
            if (!groups.has(key)) groups.set(key,{iw,reason,days:[]});
            groups.get(key).days.push(day);
          }
        for (const {iw,reason,days} of groups.values()) {
          const detail=String(reason);
          const readable=detail.includes('Range alignment is inconsistent') || detail.includes('Range alignment rejected')
            ? tr('Вирівнювання за дальністю не пройшло перевірку', 'Range alignment failed its check') : detail;
          box.append(node('small','iw-gap',iw+' · '+readable+' · '+
            (batch.reference_date ? batch.reference_date+' → ' : '')+days.join(', ')));
        }
      }
      return box;
    }
    function jobErrorText(error) {
      if (!error) return '';
      if (error.code === 'ESD_AUTO_RETRY_FAILED')
        return tr('Пари ESD не пройшли перевірку. Причини збережено у звіті запуску.',
                  'ESD pairs failed validation. Reasons are saved in the run report.');
      if (error.code === 'DEPENDENCY_FAILED')
        return tr('Спільний етап пропущено через незавершену обробку IW.',
                  'Joint processing was skipped because an IW did not complete.');
      return error.message || error.code || '';
    }
    function renderProgress() {
      const batch = launchBusy || launchError ? null : current;
      const children = Object.entries(batch?.children || {});
      const completed = children.filter(([,j]) => j.state === 'COMPLETED').length;
      const total = children.length;
      let weight = 0, done = 0, exact = true, known = total > 0;
      for (const [,job] of children) {
        const w = job.progress?.workflow;
        if (!w || !Number.isFinite(w.overall_fraction) || !w.total_steps) { known=false; continue; }
        weight += w.total_steps;
        done += w.overall_fraction*w.total_steps;
        exact &&= !!w.overall_exact;
      }
      const blockedCount = Object.keys(batch?.blocked || {}).length;
      const allDone = batch?.state === 'COMPLETED' && !blockedCount;
      const overall = allDone ? 1 : known && weight ? Math.min(.99,done/weight) : null;
      const parts = [];
      if (launchError) parts.push(node('div','iw-gap',launchError));
      else if (launchBusy) {
        const stage=submissionProgress?.stage;
        const names={save:tr('Збереження проекту…','Saving project…'), queued:tr('Очікує перевірки…','Waiting for validation…'),
          coverage:tr('Перевірка контурів SAFE та покриття…','Checking SAFE outlines and coverage…'),
          preflight:tr('Перевірка входів і постановка IW у чергу','Validating inputs and queueing IW'),
          finalize:tr('Підготовка спільного завдання…','Preparing combined job…')};
        const p=submissionProgress;
        parts.push(node('div','',names[stage] || tr('Підготовка запуску…','Preparing submission…')));
        if (p?.total) parts.push(node('small','', (p.iw ? p.iw+' · ' : '') + p.current + '/' + p.total));
      }
      else if (batch) parts.push(node('div','',states[batch.state] || batch.state));
      if (progressIssue) parts.push(node('small','iw-gap',progressIssue));
      parts.push(meter(tr('Загальний прогрес','Overall progress'),overall,allDone || exact,
        total ? tr('Завершено завдань','Completed jobs') + ' ' + completed + '/' + total : ''));
      if (batch && !allDone && Number.isFinite(overall))
        parts.push(node('small','',exact ? tr('Залишок за шкалою','Remaining on scale') + ' · ' + Math.ceil((1-overall)*100) + '%' :
          tr('Залишок за шкалою невідомий','Remaining progress unknown')));
      const live = children.find(([,j]) => j.state === 'RUNNING') ||
        children.find(([,j]) => j.state === 'CANCELLING') ||
        children.find(([,j]) => j.state === 'QUEUED');
      if (live) {
        const [iw,job] = live, w = job.progress?.workflow;
        const step = w?.steps?.find(x => x.id === w.current_step);
        parts.push(meter(tr('Поточний етап','Current stage') + ' · ' + iw + ' · ' + stepName(w?.current_step),
          step?.fraction, Number.isFinite(step?.fraction),
          w ? tr('Етапи','Stages') + ' ' + w.completed_steps + '/' + w.total_steps : ''));
        if (w?.operation?.startsWith('esd_auto_') && w.operation_detail?.attempt) {
          const detail = w.operation_detail;
          parts.push(node('small','',tr('Автоматична перевірка ESD · спроба ','Automatic ESD check · attempt ') +
            detail.attempt + '/2' + (detail.code ? ' · ' + detail.code : '')));
        }
        const operations = {
          safe_prepare: tr('Перевірка SAFE','SAFE validation'),
          safe_cache_verify: tr('Перевірка кешу TIFF','TIFF cache verification'),
          safe_cache_stage: tr('Підготовка кешу TIFF','TIFF cache preparation'),
          safe_source_verify: tr('Контрольні суми джерел SAFE','SAFE source checksums'),
          dem_verify: tr('Контрольна сума DEM','DEM checksum'),
          dem_prepare: tr('Завантаження DEM','Loading DEM')
        };
        if (Number.isFinite(w?.operation_fraction))
          parts.push(meter(tr('Поточна операція','Current operation') + ' · ' +
            (operations[w.operation] || w.operation), w.operation_fraction, true));
      }
      if (total) {
        const list = node('div','aoi-progress-jobs');
        for (const [iw,j] of children)
          list.append(node('small','',iw + ' · ' + (states[j.state] || j.state) +
            (j.state === 'RUNNING' ? ' · ' + stepName(j.progress?.workflow?.current_step) : '') +
            (j.error ? ' · ' + jobErrorText(j.error) : '')));
        parts.push(list);
      }
      for (const [iw,msg] of Object.entries(batch?.blocked || {}))
        parts.push(node('small','iw-gap',iw + ' · ' + msg));
      const exclusions = exclusionSummary(batch);
      if (exclusions) parts.push(exclusions);
      progressBody.replaceChildren(...parts);
      cancelProgress.hidden = !(current?.state === 'ACTIVE' ||
        (launchBusy && pendingSubmission && window.sarvexAdmissionCancelAvailable));
      removeProgress.hidden = !current?.id || launchBusy;
      progressFooter.hidden = cancelProgress.hidden && removeProgress.hidden;
      progressButton.hidden = !current && !launchBusy && !launchError && !pendingSubmission;
    }
    function openProgress() {
      renderProgress();
      if (!progressDialog.open && c.dlg.open) progressDialog.showModal();
    }
    actions.prepend(run);
    const syncTechnical=()=>{
      const technical = !!window.sarvexProcessingTechnical;
      methodLabel.hidden = priorModeLabel.hidden = modeNote.hidden = mergeLabel.hidden = !technical;
      toleranceLabel.hidden = !technical || algorithm.value !== 'esd';
      singlePriorLabel.hidden = !technical || algorithm.value !== 'esd' || all() || priorMode.value !== 'explicit';
      evidenceLabel.hidden = !technical || algorithm.value !== 'esd';
      review.hidden = !technical || merged.checked;
      sceneControls.hidden = !merged.checked || !technical;
      fields.querySelectorAll('[data-iw-technical]').forEach(el => { el.hidden = !technical; });
      fields.querySelectorAll('[data-iw-automatic]').forEach(el => { el.hidden = technical; });
    };
    function technicalChanged() {
      if (!window.sarvexProcessingTechnical) {
        algorithm.value = 'esd';
        priorMode.value = 'auto';
        tolerance.value = defaultTolerance;
        merged.checked = true;
        datum.value = 'auto';
        fallback.checked = true;
        spacing.value = '1';
        evidence.value = '';
        solver.value = JSON.stringify(ps
          ? { parameters: {}, ps_points: { window: null, stride: [1, 1] } }
          : { parameters: { uncertainty_mode: 'none' } }, null, 2);
        if (plan) references();
      }
      syncTechnical();
      availability();
    }
    document.addEventListener('sarvex-processing-technical',technicalChanged);
    const ok = (g) => !disposed && active() && generation === g;
    const ready = () => Object.entries(plan?.iw || {}).filter(([, x]) => x.state === 'READY');
    const pct = (n) => (n * 100).toFixed(1) + '%';
    const km = (n) => n.toLocaleString(undefined, { maximumSignificantDigits: 4 }) + ' km²';
    const states = {
      QUEUED: tr('У черзі', 'Queued'),
      RUNNING: tr('Виконується', 'Running'),
      ACTIVE: tr('У роботі', 'Active'),
      COMPLETED: tr('Завершено', 'Completed'),
      FAILED: tr('Помилка', 'Failed'),
      CANCELLED: tr('Скасовано', 'Cancelled'),
      CANCELLING: tr('Скасування', 'Cancelling'),
      INTERRUPTED: tr('Перервано', 'Interrupted'),
      PARTIAL: tr('Частково', 'Partial'),
      BLOCKED: tr('Заблоковано', 'Blocked'),
      UNAVAILABLE: tr('Недоступна', 'Unavailable'),
      OUTSIDE: tr('Поза AOI', 'Outside AOI'),
      NO_COMMON_DATES: tr('Немає спільного покриття', 'No common coverage'),
      INCOMPLETE_IW: tr('Потрібні завершені IW', 'Complete all IWs first'),
      NO_COMMON_OVERLAP: tr('Немає перекриття', 'No overlap'),
      PHASE_LINK_FAILED: tr('Фазовий зв’язок не підтверджено', 'Phase link failed'),
      PHASE_LINK_UNVERIFIED: tr('Фазовий зв’язок не перевірено', 'Phase link unverified'),
      SEPARATE_PRODUCTS: tr(
        'Окремі інверсії IW з власними опорами. Ряди не об’єднано.',
        'Independent IW inversions with separate references. Series remain separate.',
      ),
      RELATIVE_SERIES: tr('Один відносний ряд', 'Combined relative series'),
      JOINT_PENDING: tr('Очікуємо спільний результат', 'Combined analysis pending'),
      JOINT_BLOCKED: tr(
        'Спільний результат заблоковано. Доступні завершені кореєстрації IW.',
        'Combined result blocked. Completed IW preparations are retained.',
      ),
      WRAPPED_ONLY: tr('Узгоджено лише загорнуту фазу IFG', 'Only wrapped IFGs aligned'),
      SINGLE_IW: tr('Одна IW', 'One IW'),
    };
    const progress = (j) =>
      (states[j.state] || j.state) + ' · ' + pct(j.progress?.workflow?.overall_fraction || 0);
    const currentDraft = () => [pid, plan.id, kind].join('/');
    function remember() {
      if (!plan) return;
      drafts.set(currentDraft(), settings);
      if (drafts.size > 30) drafts.delete(drafts.keys().next().value);
    }
    function references() {
      fields.replaceChildren();
      gridLabel();
      settings = drafts.get(currentDraft()) || {};
      const existing = JSON.parse(val('bursts') || '{}');
      for (const [iw, item] of ready()) {
        const channel = (settings[iw] ??= { bursts: {} });
        const details = node('details');
        if (ps) details.dataset.iwTechnical = '';
        details.open = true;
        details.append(node('summary', '', iw + ' · ' + pol.value));
        for (const i of item.bursts) {
          const prev =
            iw === val('swath') &&
            pol.value === val('safe-polarization') &&
            master.value === val('reference-date')
              ? existing[i]
              : null;
          const entry = (channel.bursts[i] ??=
            prev ||
            (ps ? { parameters: {}, points: { window: null, stride: [1, 1] } } : { parameters: {} }));
          const p = (entry.parameters ??= {});
          const line = node('div', 'iw-reference');
          line.append(node('strong', '', 'B' + i));
          function add(title, value, update, type = 'text') {
            const field = node(type === 'select' ? 'select' : 'input');
            if (type === 'select') {
              for (const [v, t] of [
                ['', tr('Виберіть', 'Choose')],
                ['none', tr('Лише зміщення', 'Displacement only')],
                ['residual_iid', tr('За залишками', 'Residuals')],
                ['provided', tr('Надана', 'Provided')],
              ])
                field.add(new Option(t, v));
            } else {
              field.type = type;
              if (type === 'number') {
                field.min = 0;
                field.step = 1;
              }
            }
            field.value = value ?? '';
            field.oninput = () => {
              update(field.value.trim());
              remember();
              availability();
            };
            field.setAttribute('aria-label', iw + ' B' + i + ' ' + title);
            line.append(label(title, field));
          }
          if (ps) {
            add(
              tr('ID опорної PS', 'Reference PS ID'),
              p.reference_point_id,
              (v) => (p.reference_point_id = v),
            );
          } else {
            [tr('Рядок', 'Row'), tr('Стовпець', 'Column')].forEach((name, k) =>
              add(
                name,
                p.reference_pixel?.[k],
                (v) => {
                  (p.reference_pixel ??= [null, null])[k] = v === '' ? null : Number(v);
                },
                'number',
              ),
            );
            add(tr('Епоха', 'Epoch'), p.reference_epoch, (v) => (p.reference_epoch = v === '0' ? 0 : v));
            add(
              tr('Невизначеність', 'Uncertainty'),
              p.uncertainty_mode,
              (v) => (p.uncertainty_mode = v),
              'select',
            );
          }
          if (!merged.checked) details.append(line);
        }
        const advanced = node('details'),
          raw = node('textarea');
        advanced.dataset.iwTechnical = '';
        raw.rows = 6;
        advanced.append(node('summary', '', iw + ' · JSON / ESD prior'), raw);
        if (
          algorithm.value === 'esd' &&
          iw === val('swath') &&
          prior.value.trim() &&
          !channel.esd_prior
        ) {
          try {
            channel.esd_prior = JSON.parse(prior.value);
          } catch {}
        }
        advanced.ontoggle = () => {
          if (advanced.open)
            raw.value = JSON.stringify(
              merged.checked ? { esd_prior: settings[iw].esd_prior ?? null } : settings[iw],
              null,
              2,
            );
        };
        const apply = button(tr('Застосувати JSON', 'Apply JSON'), () => {
          try {
            const parsed = JSON.parse(raw.value);
            if (merged.checked) {
              if (!parsed?.esd_prior) throw Error(tr('Потрібен ESD prior', 'An ESD prior is required'));
              settings[iw].esd_prior = parsed.esd_prior;
            } else if (!parsed?.bursts || !item.bursts.every((i) => parsed.bursts[i]?.parameters))
              throw Error('Invalid burst JSON');
            else settings[iw] = parsed;
            remember();
            references();
            availability();
          } catch (e) {
            error(e);
          }
        });
        advanced.append(apply);
        details.append(advanced);
        fields.append(details);
        if (algorithm.value === 'esd' && priorMode.value === 'explicit') {
          const priorPanel = node('details', 'iw-esd-prior');
          priorPanel.dataset.iwTechnical = '';
          const rawPrior = node('textarea'), file = node('input'), info = node('small');
          rawPrior.rows = 5;
          rawPrior.spellcheck = false;
          rawPrior.value = channel.esd_prior ? JSON.stringify(channel.esd_prior, null, 2) : '';
          file.type = 'file';
          file.accept = '.json,application/json';
          const refreshInfo = () => {
            info.textContent = channel.esd_prior ? tr('Prior додано','Prior supplied') :
              tr('Потрібна незалежна початкова оцінка для точних пар знімків',
                 'An independent coarse estimate for the exact image pairs is required');
          };
          function applyPrior(text) {
            try {
              const value = JSON.parse(text);
              if (value?.schema_version !== 'isce2-s1-esd-prior/1' ||
                  value?.axis !== 'secondary_azimuth_sampling_row' || !value?.source ||
                  !Array.isArray(value.pairs) || !value.pairs.length)
                throw Error(tr('Некоректна структура ESD prior','Invalid ESD prior structure'));
              channel.esd_prior = value;
              rawPrior.value = JSON.stringify(value, null, 2);
              remember(); refreshInfo(); availability();
            } catch (e) {
              delete channel.esd_prior;
              remember(); availability();
              info.textContent = e.message;
            }
          }
          rawPrior.oninput = () => {
            delete channel.esd_prior;
            remember(); availability();
            info.textContent = tr('Застосуйте змінений prior','Apply the edited prior');
          };
          file.onchange = async () => {
            const selected = file.files[0];
            if (!selected) return;
            delete channel.esd_prior;
            remember(); availability(); refreshInfo();
            if (selected.size > 512 * 1024) {
              info.textContent = tr('Максимум 512 КіБ','Maximum 512 KiB'); return;
            }
            try { applyPrior(await selected.text()); } catch (e) { info.textContent = e.message; }
          };
          priorPanel.append(node('summary','',iw + ' · ESD prior'), info,
            label(tr('Файл prior JSON','Prior JSON file'), file),
            label(tr('Або вставте JSON','Or paste JSON'), rawPrior),
            button(tr('Застосувати prior','Apply prior'), () => applyPrior(rawPrior.value)));
          refreshInfo();
          fields.append(priorPanel);
        }
      }
      if (ps && ready().length) {
        const note = node('small', '', tr(
          'Опорні PS вибираються автоматично з відібраних точок. Стійкість ґрунту не підтверджена.',
          'Reference PS points are selected automatically from accepted points. Ground stability is unverified.'
        ));
        note.dataset.iwAutomatic = '';
        fields.append(note);
      }
      syncTechnical();
      remember();
    }
    algorithm.addEventListener('input', () => {
      if (plan) references();
      availability();
    });
    function showPlan() {
      summary.replaceChildren();
      for (const [iw, item] of Object.entries(plan.iw)) {
        const text =
          item.state === 'READY'
            ? pct(item.fraction) +
              ' · ' +
              km(item.common_km2) +
              ' · ' +
              item.bursts.map((b) => 'B' + b).join(', ')
            : states[item.state];
        const row = node('div', 'iw-line', iw + '   ' + text);
        if (item.missing_indices?.length)
          row.append(
            node(
              'small',
              '',
              tr('Відсутні дати', 'Missing dates') +
                ' · ' +
                item.missing_indices
                  .map((i) => plan.identity?.[2]?.find((d) => d[2] === i)?.[0] || '#' + (i + 1))
                  .join(', '),
            ),
          );
        if (item.reason) {
          row.title = item.reason;
          const why = node('details');
          why.append(node('summary', '', row.textContent), node('small', '', item.reason));
          summary.append(why);
        } else summary.append(row);
      }
      summary.append(
        node(
          'small',
          '',
          tr('Оцінка за всіма датами', 'All-date estimate') +
            ' · ' +
            km(plan.covered_km2) +
            ' / ' +
            km(plan.aoi_km2),
        ),
        node('div', 'iw-gap', tr('Прогалини', 'Gaps') + ' · ' + km(plan.gap_km2)),
        node('div', 'iw-overlap', tr('Перекриття', 'Overlap') + ' · ' + km(plan.overlap_km2)),
      );
      map.coverageMasks(plan.gaps, plan.overlaps);
      references();
    }
    function manualDEM(clearAutomatic=true) {
      if (clearAutomatic && automaticPath === dem.value) dem.value = '';
      terrain.value = 'manual';
      automaticPath = null;
      stopDEM.hidden = retry.hidden = true;
      clearTimeout(pendingDem);
      demMeter.replaceChildren();
      demStatus.textContent = tr('Ручний DEM · еліпсоїдальні метри', 'Manual DEM · ellipsoidal metres');
    }
    async function prepare(g) {
      if (!plan || !ready().length || terrain.value !== 'auto') return;
      retry.hidden = true;
      demStatus.textContent = tr('Підготовка DEM…', 'Preparing DEM…');
      try {
        let job = await api('/api/processing/initial-dem', {
          area,
          plan_id: plan.id,
          project_id: pid || undefined,
        });
        while (ok(g) && terrain.value === 'auto') {
          demJob = job;
          demMeter.replaceChildren(window.sarvexJobMeter(job));
          demStatus.textContent = 'DEM · ' + progress(job);
          stopDEM.hidden = !pending(job);
          if (!pending(job)) {
            if (job.state !== 'COMPLETED') throw Error(job.error?.message || states[job.state]);
            const report = job.result.report;
            automaticPath = dem.value = report.path;
            demStatus.textContent =
              tr('DEM готовий', 'DEM ready') + ' · ' + (report.reused ? tr('кеш', 'cached') : 'WGS84 h');
            demStatus.title = report.path + ' · SHA-256 ' + report.sha256;
            availability();
            return;
          }
          await new Promise((resolve) => {
            pendingDem = setTimeout(resolve, 900);
          });
          if (!ok(g) || terrain.value !== 'auto') return;
          job = await api('/api/jobs/' + job.id);
        }
      } catch (e) {
        if (!ok(g) || terrain.value !== 'auto') return;
        stopDEM.hidden = true;
        retry.hidden = false;
        demStatus.textContent =
          tr('DEM недоступний. Виберіть власний DEM. ', 'DEM unavailable. Select a manual DEM. ') +
          e.message;
      }
    }
    async function assess(g) {
      try {
        const data = await api('/api/processing/iw-plan', area);
        if (!ok(g)) return;
        plan = data;
        showPlan();
        availability();
        if (terrain.value === 'auto') prepare(g);
      } catch (e) {
        if (ok(g)) summary.textContent = e.message;
      }
    }
    function update(roi, loaded, locked) {
      blocked = locked;
      const next =
        roi && loaded
          ? { bbox: roi, acquisitions: items, reference_date: master.value, polarization: pol.value }
          : null;
      const id = JSON.stringify(next);
      if (id !== key) {
        key = id;
        evidence.value = '';
        area = next;
        plan = null;
        generation++;
        clearTimeout(pendingPlan);
        clearTimeout(pendingDem);
        if (automaticPath === dem.value) dem.value = '';
        automaticPath = demJob = null;
        demMeter.replaceChildren();
        stopDEM.hidden = retry.hidden = true;
        if (terrain.value === 'auto') demStatus.textContent = '';
        summary.textContent = next ? tr('Перевіряю IW…', 'Checking IWs…') : '';
        map.coverageMasks(null, null);
        fields.replaceChildren();
        const g = generation;
        if (next) pendingPlan = setTimeout(() => assess(g), 450);
      }
      credit.hidden = terrain.value !== 'auto';
      chooseManual.hidden = terrain.value !== 'manual';
      run.hidden = !all();
      body.hidden = !all() || !plan;
      syncTechnical();
      modeNote.textContent = algorithm.value === 'esd' ? (priorMode.value === 'auto'
        ? tr('ESD · початковий зсув оцінюється автоматично','ESD · automatic coarse shift')
        : tr('ESD · власний prior','ESD · explicit prior')) : tr('Лише геометрія','Geometry only');
      syncTechnical();
      fields.hidden = merged.checked && (algorithm.value !== 'esd' || priorMode.value === 'auto');
      joint.hidden = merged.checked || !(plan?.overlap_km2 > 0) || algorithm.value !== 'geometry';
      const explicitESD = algorithm.value === 'esd' && priorMode.value === 'explicit';
      const esdToleranceInvalid = explicitESD && Number(tolerance.value) > 0 &&
        ready().some(([iw]) => !Array.isArray(settings[iw]?.esd_prior?.pairs) ||
          settings[iw].esd_prior.pairs.some(p => !Number.isFinite(p?.half_width_pixels) ||
            Number(tolerance.value) >= p.half_width_pixels));
      reason = c.launchBlock?.() || (!area
        ? tr('Виберіть квадрат AOI', 'Select an AOI square')
        : !plan ? tr('Зачекайте перевірки покриття IW', 'Wait for IW coverage checks')
        : !ready().length ? tr('Немає спільного покриття для вибраних дат', 'No common coverage for the selected dates')
        : !dem.value.trim() || (terrain.value === 'auto' && !automaticPath)
          ? tr('Потрібен готовий початковий DEM', 'A ready initial DEM is required')
        : !algorithm.value ? tr('Виберіть метод кореєстрації', 'Select a coregistration method')
        : explicitESD && ready().some(([iw]) => !settings[iw]?.esd_prior)
          ? tr('Додайте ESD prior для кожної вибраної IW нижче', 'Supply an ESD prior for each selected IW below')
        : algorithm.value === 'esd' && !(Number(tolerance.value) > 0)
          ? tr('Вкажіть додатний допуск залишку ESD', 'Enter a positive ESD residual tolerance')
        : esdToleranceInvalid
          ? tr('Допуск має бути меншим за half_width_pixels усіх prior', 'Tolerance must be below every prior half-width')
        : '');
      run.disabled = false;
      run.title = reason || tr('Запустити обробку вибраної AOI', 'Run the selected AOI');
      run.textContent = current?.state === 'ACTIVE' ? tr('Переглянути прогрес','View progress') :
        tr('Запустити всю AOI','Run entire AOI');
      progressButton.hidden = !current && !launchBusy && !launchError && !pendingSubmission;
      if (lastMode !== all()) {
        lastMode = all();
        map.refresh();
      }
    }
    terrain.onchange = () => {
      if (terrain.value === 'manual') manualDEM();
      else {
        dem.value = '';
        key = undefined;
      }
      availability();
    };

    const submissions='/api/processing/iw-submissions/';
    async function watchSubmission(id, initial) {
      let state=initial, failures=0;
      while (!disposed && active()) {
        if (!state) {
          try { state=await deadline(api(submissions+id),20000); failures=0; }
          catch (e) {
            if (++failures >= 3 || /Unknown AOI submission/.test(e.message)) throw e;
            await new Promise(resolve=>setTimeout(resolve,2000));
            continue;
          }
        }
        submissionProgress=state;
        renderProgress();
        if (state.state==='COMPLETED') {
          const batch=await deadline(api(runs+'/'+state.batch_id),20000);
          rememberSubmission(null);
          return batch;
        }
        if (state.state === 'CANCELLED') {
          rememberSubmission(null);
          throw Error(tr('Підготовку запуску перервано.', 'Run preparation was interrupted.'));
        }
        if (['FAILED','INTERRUPTED'].includes(state.state)) {
          rememberSubmission(null);
          throw Error(state.error || state.state);
        }
        await new Promise(resolve=>setTimeout(resolve,1200));
        state=null;
      }
      return null;
    }
    async function resumeSubmission() {
      if (!pendingSubmission || launchBusy || disposed) return;
      launchBusy=true; launchError=''; submissionProgress=null;
      openProgress();
      try {
        const batch=await watchSubmission(pendingSubmission);
        if (batch && !disposed) { pollVersion++; showRun(batch); }
      } catch(e) {
        if (/Unknown AOI submission/.test(e.message)) rememberSubmission(null);
        launchError=e.message || String(e); error(e);
      } finally {
        launchBusy=false; renderProgress(); if (active()) availability();
      }
    }
    async function start() {
      if (!active()) return;
      if (busy || current?.state === 'ACTIVE') { openProgress(); return; }
      if (pendingSubmission) { await resumeSubmission(); return; }
      launchError = '';
      if (reason) { launchError = reason; openProgress(); return; }
      launchBusy = true;
      openProgress();
      const g = generation;
      busy = true;
      availability();
      try {
        await new Promise(resolve => setTimeout(resolve, 50));
        const resolved = structuredClone(settings);
        let shared;
        if (merged.checked) {
          const options = JSON.parse(solver.value);
          if (
            datum.value === 'cell' &&
            (!row.value || !col.value || !row.checkValidity() || !col.checkValidity())
          )
            throw Error(tr('Вкажіть дійсну комірку сітки', 'Enter a valid grid cell'));
          shared = {
            ...options,
            fallback: datum.value === 'auto' && fallback.checked,
            seconds: Number(spacing.value),
            reference: datum.value === 'auto' ? 'auto' : [Number(row.value), Number(col.value)],
          };
          if (window.sarvexProcessingTechnical && algorithm.value === 'esd' && evidence.files.length)
            shared.esd_control = await readControl(evidence);
        }
        const timeout = Number(val('timeout') || 60) * 60;
        const pair = {
          ...JSON.parse(val('guided-pair-parameters') || '{}'),
          polarization: pol.value,
          coregistration: algorithm.value,
          backend: 'auto',
          unwrap: !ps,
          timeout_seconds: timeout,
        };
        delete pair.esd_prior;
        pair.esd_prior_mode = algorithm.value === 'esd' ? priorMode.value : 'explicit';
        pair.esd_residual_tolerance_pixels = Number(tolerance.value);
        for (const [iw, channel] of Object.entries(resolved)) {
          if (shared) resolved[iw] = algorithm.value === 'esd' && priorMode.value === 'explicit' ? { esd_prior: channel.esd_prior } : {};
          else
            for (const [id, entry] of Object.entries(channel.bursts)) {
              const p = entry.parameters;
              if (ps && (!window.sarvexProcessingTechnical || p.reference_point_id == null || p.reference_point_id === '')) {
                delete p.reference_point_id;
              }
              if (ps) normalizePointIds({ kind, bursts: { [id]: entry } });
              if (
                ps
                  ? false
                  : !p.reference_pixel ||
                    !p.reference_pixel.every((v) => Number.isInteger(v) && v >= 0) ||
                    p.reference_epoch == null ||
                    p.reference_epoch === '' ||
                    !p.uncertainty_mode
              )
                throw Error(
                  iw +
                    ' B' +
                    id +
                    ' · ' +
                    tr('Заповніть параметри опори', 'Complete the reference settings'),
                );
            }
          if (algorithm.value === 'esd' && priorMode.value === 'explicit') {
            if (!channel.esd_prior)
              throw Error(
                iw +
                  ' · ' +
                  tr('Потрібен окремий ESD prior у JSON', 'Supply this IW’s ESD prior in JSON'),
              );
            pair.esd_residual_tolerance_pixels = validateEsdResidualTolerance(
              channel.esd_prior,
              tolerance.value,
            );
          }
        }
        const spec = {
          kind,
          schema_version: 'insar-native-job/1',
          timeout_seconds: timeout,
          acquisitions: items,
          dem: dem.value.trim(),
          reference_date: master.value,
          pair_config: pair,
        };
        if (precise.checked) spec.auto_fetch_precise_orbits = true;
        if (val('qualification-policy')) spec.qualification_policy = val('qualification-policy');
        if (ps) spec.ps_execution = window.sarvexProcessingTechnical ? psExecution() : { mode: 'tiled' };
        else if (val('sbas-connections')) spec.connections = Number(val('sbas-connections'));
        submissionProgress={stage:'save'}; renderProgress();
        await deadline(flush(),30000);
        if (!ok(g) || !plan) throw Error(tr('Область змінилася', 'AOI changed'));
        const request = {
          area,
          plan_id: plan.id,
          settings: resolved,
          joint: shared,
          specification: spec,
          project_id: pid || undefined,
          project_revision: pid ? window.sarvexGetProjectRevision?.() : undefined,
          dem_job: automaticPath ? demJob.id : undefined,
          tie_grid_arcsec: !joint.hidden && ties.checked ? Number(step.value) : undefined,
        };
        const id=Array.from(crypto.getRandomValues(new Uint8Array(16)), b=>b.toString(16).padStart(2,'0')).join('');
        rememberSubmission(id);
        renderProgress();
        const initial=await deadline(api(submissions+id,request),20000);
        const batch=await watchSubmission(id,initial);
        if (batch && !disposed) {
          pollVersion++;
          showRun(batch);
        }
        if (batch && pid) await window.sarvexReloadRunHistory?.(pid);
        await window.sarvexProcessing?.refresh?.();
      } catch (e) {
        launchError = e.message || String(e);
        renderProgress();
        error(e);
      } finally {
        launchBusy = false;
        busy = false;
        renderProgress();
        if (active()) availability();
      }
    }
    let pollVersion = 0;
    async function follow(id, action) {
      const version = ++pollVersion;
      try {
        const batch = await api(runs + '/' + id + (action ? '/' + action : ''), action ? {} : undefined);
        if (!disposed && active() && version === pollVersion && (!current || current.id === id)) {
          showRun(batch);
          if (action === 'rerun' && pid) await window.sarvexReloadRunHistory?.(pid);
        }
      } catch (e) {
        if (!disposed && version === pollVersion) {
          progressIssue = tr('Не вдалося оновити прогрес. Повторюю запит.', 'Progress update failed. Retrying.') + ' ' + e.message;
          renderProgress();
          if (current?.state === 'ACTIVE' && active()) {
            clearTimeout(pendingRun);
            pendingRun = setTimeout(() => follow(id), 3000);
          }
        }
      }
    }
    function showRun(batch) {
      current = batch;
      progressIssue = '';
      launchError = '';
      launchBusy = false;
      renderProgress();
      clearTimeout(pendingRun);
      history.replaceChildren(
        node('strong', '', tr('Завдання IW', 'IW jobs') + ' · ' + states[batch.state]),
        node(
          'small',
          '',
          batch.created_utc.slice(0, 19) + ' UTC · ' + batch.bbox.map((n) => n.toFixed(4)).join(', '),
        ),
      );
      if (batch.gap_km2 > 0)
        history.append(
          node(
            'small',
            'iw-gap',
            tr('Поза спільним покриттям', 'Outside common coverage') + ' · ' + km(batch.gap_km2),
          ),
        );
      for (const [iw, msg] of Object.entries(batch.blocked))
        history.append(node('div', 'iw-gap', iw + ' · ' + msg));
      for (const [iw, job] of Object.entries(batch.children)) {
        const row = node('div', 'iw-line', iw + ' · ' + progress(job));
        row.append(window.sarvexJobMeter(job));
        if (job.fallback_error) row.append(node('div', 'iw-gap', job.fallback_error));
      if (job.error) row.append(node('div', 'iw-gap', jobErrorText(job.error)));
        if (job.state === 'COMPLETED') {
          if (iw === 'IFG') row.append(node('small', '', job.result.report.path));
          else
            row.append(
              button(tr('Результат', 'Result'), async () => {
                c.dlg.close();
                await window.sarvexShowJob?.(job.id);
              }),
            );
        }
        history.append(row);
      }
      const exclusions = exclusionSummary(batch);
      if (exclusions) history.append(exclusions);
      if ((!batch.auto_esd || ['REVIEW', 'STOPPED'].includes(batch.auto_esd.state)) &&
          batch.state !== 'ACTIVE' && Object.values(batch.children).some(j =>
        j.state === 'FAILED' && ['ESD_AUTO_RETRY_FAILED', 'ESD_PAIR_REJECTED'].includes(j.error?.code))) {
        const recovery = node('section', 'iw-fields');
        const review = button(tr('Переглянути заблоковані дати', 'Review blocked dates'), async () => {
          review.disabled = true;
          try {
            const data = await api(runs + '/' + batch.id + '/esd-exclusions');
            const choices = [];
            recovery.replaceChildren(node('small', 'iw-gap', tr(
              'Вибрані дати буде виключено з усіх IW. Створиться новий запуск, попередній збережеться.',
              'Selected dates will be excluded from all IWs. A new run will be created; the previous run is retained.')));
            if (data.retry_warning) recovery.append(node('small', 'iw-gap', data.retry_warning));
            for (const [day, reasons] of Object.entries(data.candidates).sort()) {
              const check = node('input');
              check.type = 'checkbox'; check.checked = false;
              choices.push([day, check]);
              recovery.append(label(day + ' · ' + Object.keys(reasons).join(', '), check));
              recovery.append(node('small', '', Object.entries(reasons).map(([iw, reason]) => iw + ' · ' + reason).join(' | ')));
            }
            const retry = button(tr('Виключити вибрані дати й повторити', 'Exclude selected dates and retry'), async () => {
              retry.disabled = true;
              try {
                const dates = choices.filter(([, check]) => check.checked).map(([day]) => day);
                if (!dates.length) throw Error(tr('Виберіть хоча б одну дату', 'Select at least one date'));
                const value = await api(runs + '/' + batch.id + '/retry-without-dates', { dates });
                if (!disposed && active() && current?.id === batch.id) {
                  pollVersion++; showRun(value); openProgress();
                }
                if (pid) await window.sarvexReloadRunHistory?.(pid);
              } catch (e) { error(e); }
              finally { retry.disabled = false; }
            });
            recovery.append(retry);
          } catch (e) { error(e); review.disabled = false; }
        });
        recovery.append(review);
        history.append(recovery);
      }
      if (batch.tie_issue)
        history.append(
          node('small', 'iw-gap', tr('Сітку IFG відхилено. ', 'IFG grid rejected. ') + batch.tie_issue),
        );
      if (batch.project_saved === false)
        history.append(
          node(
            'small',
            'iw-gap',
            tr(
              'Історію проекту не оновлено. Завдання є в черзі.',
              'Project history not updated. Jobs remain in the queue.',
            ),
          ),
        );
      if (batch.joint) {
        history.append(node('strong', '', states[batch.merge]));
        if (batch.children.AOI?.legacy_esd)
          history.append(
            node(
              'div',
              'iw-gap',
              tr(
                'Попередній результат ESD створено без нового контролю. Для перевірки повторіть запуск.',
                'This earlier ESD result predates the new check. Rerun to assess it.',
              ),
            ),
          );
        if (batch.children.AOI?.needs_esd_check) {
          const file = controlFile();
          const retryCheck = button(
            tr('Перевірити без повторної кореєстрації', 'Recheck without repeating coregistration'),
            async () => {
              retryCheck.disabled = true;
              const version = ++pollVersion;
              try {
                const value = await api(runs + '/' + batch.id + '/esd-check', {
                  scene: batch.scene,
                  esd_control: await readControl(file),
                });
                if (!disposed && active() && version === pollVersion && current?.id === batch.id)
                  showRun(value);
                if (pid) await window.sarvexReloadRunHistory?.(pid);
                await window.sarvexProcessing?.refresh?.();
              } catch (e) {
                error(e);
              } finally {
                retryCheck.disabled = false;
              }
            },
          );
          retryCheck.dataset.action = 'recheck-esd';
          history.append(
            node(
              'small',
              'iw-gap',
              tr(
                'Перевірте поправки за датами у файлі esd-check.json. Підтвердіть їх незалежними вимірами для цієї орбіти. Кореєстрації збережено.',
                'Review offsets by date in esd-check.json. Supply independent measurements for the same track. Preparations have been retained.',
              ),
            ),
            label(tr('Контрольні виміри ESD', 'ESD measurements'), file),
            retryCheck,
          );
        }
        const report = batch.children.AOI?.result?.report;
        if (report?.esd)
          history.append(
            node(
              'small',
              '',
              tr('Макс. зміна ESD від початкової оцінки', 'Max ESD change from prior') +
                ' · ' +
                report.esd.max_change_px.toPrecision(5) +
                ' px',
            ),
          );
        if (report?.support) {
          const s = report.support;
          const coverage = (range) => range.map((n) => pct(n / s.total_cells)).join(' … ');
          const values = Object.entries(s.by_swath).map(([iw, range]) => iw + ' ' + coverage(range));
          history.append(
            node(
              'small',
              '',
              tr('Покриття за парами IFG', 'Coverage across IFG pairs') + ' · ' + values.join(' · '),
            ),
            node('small', 'iw-gap', tr('Прогалини', 'Gaps') + ' ' + coverage(s.gap_cells)),
            node(
              'small',
              'iw-overlap',
              tr('Перекриття IW', 'IW overlap') + ' ' + coverage(s.overlap_cells),
            ),
          );
        }
        if (report?.selected) {
          const p = report.selected;
          history.append(
            node(
              'div',
              'iw-line',
              tr('Відносна опора', 'Relative reference') +
                ' · ' +
                p.cell.join(', ') +
                ' · ' +
                p.lat.toFixed(6) +
                ', ' +
                p.lon.toFixed(6),
            ),
            node(
              'small',
              '',
              tr('Мін. когерентність', 'Min coherence') +
                ' ' +
                p.min_coherence.toFixed(3) +
                ' · ' +
                tr('Кандидати', 'Candidates') +
                ' ' +
                report.eligible +
                ' · ' +
                tr('Нерухомість не перевірено', 'Stability unverified'),
            ),
          );
        }
      } else if (batch.merge !== 'SINGLE_IW')
        history.append(
          node(
            'small',
            '',
            states[batch.merge] +
              '. ' +
              tr(
                'Окремі ряди. Спільна просторова опора не доведена. PS не підсумовуються.',
                'Separate series. Shared spatial reference unproven. PS counts are kept separate.',
              ),
          ),
        );
      if (batch.state === 'ACTIVE') {
        history.append(button(tr('Перервати всі', 'Interrupt all'), () => follow(batch.id, 'cancel')));
        pendingRun = setTimeout(() => follow(batch.id), 1500);
      } else if (
        Object.values(batch.children).some(
          (j) => j.resume_available && !(batch.separate && j.id === batch.scene),
        )
      )
        history.append(
          button(tr('Відновити незавершені', 'Resume unfinished'), () => follow(batch.id, 'resume')),
        );
      if (batch.state !== 'ACTIVE' && batch.id) {
        const again = button(tr('Повторити збережений запуск', 'Repeat saved run'), async () => {
          again.disabled = true;
          try {
            await follow(batch.id, 'rerun');
          } finally {
            again.disabled = false;
          }
        });
        history.append(again);
      }
      availability();
    }
    if (pendingSubmission) setTimeout(()=>resumeSubmission(),0);
    api(runs + (pid ? '?project_id=' + encodeURIComponent(pid) : ''))
      .then((data) => {
        const recent = data.runs.find((g) => g.kind === kind && !window.sarvexRunHidden?.(g.id));
        if (!disposed && !current && recent) follow(recent.id);
      })
      .catch(error);
    return {
      update,
      all,
      manualDEM,
      message: () => reason,
      dispose() {
        disposed = true;
        if (progressDialog.open) progressDialog.close();
        progressDialog.remove();
        progressButton.remove();
        document.removeEventListener('sarvex-processing-technical',technicalChanged);
        clearTimeout(pendingPlan);
        clearTimeout(pendingDem);
        clearTimeout(pendingRun);
      },
    };
  }
  window.sarvexMultiIW = { mount };
})();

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
    const allowed = same ? rec.allowed : indices();
    const stored = JSON.parse(val('pixel-roi') || 'null');
    let numericDirty = false,
      radarWarning = stored?.space === 'radar';
    let roi = stored?.space === 'wgs84' ? stored.bbox : null;
    let record = same ? rec : null,
      selected = new Set(indices()),
      coverage = null,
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
    left.append(toolbar, view, legend, coords, summary, hint);
    view.append(canvas, credit, photo);
    const map = window.sarvexPreparationMap.mount(canvas, credit, (box) => {
      roi = box;
      numericDirty = radarWarning = false;
      feedback.textContent = '';
      updateBox();
      availability();
    });
    const draw = button(tr('Прямокутник', 'Rectangle'), () => mode('select')),
      square = button(tr('Квадрат', 'Square'), () => mode('square')),
      pan = button(tr('Перемістити', 'Pan'), () => mode('pan'));
    function mode(name) {
      map.mode(name);
      draw.setAttribute('aria-pressed', name === 'select');
      square.setAttribute('aria-pressed', name === 'square');
      pan.setAttribute('aria-pressed', name === 'pan');
    }
    mode('select');
    const base = node('input');
    base.type = 'checkbox';
    base.checked = true;
    base.onchange = () => map.imageryMode(base.checked);
    toolbar.append(
      draw,
      square,
      pan,
      button('−', () => map.scale(-1)),
      button('+', () => map.scale(1)),
      button(tr('До меж', 'Fit'), () => map.fit()),
      button(tr('Весь вибір', 'Full selection'), () => map.setBox(null)),
      label(tr('Супутник', 'Satellite'), base),
    );
    legend.append(
      node('span', '', tr('Вибрані burst', 'Selected bursts')),
      node('span', '', tr('Спільне покриття ≈', 'Common coverage ≈')),
      node('span', '', 'AOI'),
    );
    const numbers = ['W', 'S', 'E', 'N'].map((name) => {
      const input = node('input');
      input.type = 'number';
      input.step = 'any';
      input.placeholder = '°';
      input.oninput = () => {
        numericDirty = true;
        availability();
      };
      input.setAttribute('aria-label', name);
      coords.append(label(name, input));
      return input;
    });
    coords.append(
      button(tr('Задати', 'Apply'), () => {
        const v = numbers.map((n) => n.valueAsNumber);
        if (!(
          v.every(Number.isFinite) &&
          v[0] >= -180 &&
          v[2] <= 180 &&
          v[1] >= -85.05112878 &&
          v[3] <= 85.05112878 &&
          v[2] > v[0] &&
          v[3] > v[1]
        ))
          return error(Error(tr('Перевірте межі W, S, E, N.', 'Check W, S, E, N bounds.')));
        map.setBox(v);
      }),
    );
    hint.textContent = tr(
      'Тягніть мишею, щоб задати AOI заново. Shift для зсуву, колесо для масштабу. Контури орієнтовні. Маску визначають центри пікселів.',
      'Drag to redraw. Shift to pan, scroll to zoom. Outlines are approximate. Pixel centres determine the final mask.',
    );
    const sw = clone('swath'),
      pol = clone('safe-polarization'),
      dem = clone('dem'),
      algorithm = clone('coregistration'),
      prior = clone('esd-prior'),
      tolerance = clone('esd-residual-tolerance');
    const precise = clone('auto-precise-orbits');
    precise.checked = field('auto-precise-orbits').checked;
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
    file.append(
      dem,
      button('…', () =>
        window.sarvexBrowseFile?.((path) => {
          dem.value = path;
          load();
        }),
      ),
    );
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
    advanced.append(channel,
      label(tr('Завантажити точні орбіти ESA (POEORB)', 'Download precise ESA orbits (POEORB)'),precise),
      label(tr('Метод кореєстрації', 'Coregistration method'),algorithm),esd);
    const syncTechnical=()=>{advanced.hidden=!window.sarvexProcessingTechnical;};
    syncTechnical();
    document.addEventListener('sarvex-processing-technical',syncTechnical);
    right.append(
      node('strong', '', tr('Вибір майстерзнімка', 'Master image selection')),
      label(tr('Майстерзнімок', 'Master image'), master),
      label(tr('DEM · еліпсоїдальні висоти', 'DEM · ellipsoidal heights'), file),
      reload,
      facts,picks,amplitude,advanced,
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
    const messages = node('div');
    messages.append(feedback, status);
    footer.append(messages, actions);
    function error(e) {
      feedback.textContent = e.message || String(e);
    }
    function chosen() {
      return (coverage?.master.bursts || []).filter(
        (b) => selected.has(b.index) && window.sarvexPreparationMap.intersects(b.ring, roi),
      );
    }
    function updateBox() {
      if (!numericDirty)
        numbers.forEach((n, i) => {
          n.value = roi ? String(roi[i]) : '';
        });
      let area = tr('Усі валідні пікселі', 'All valid pixels');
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
        tr('До обробки', 'To process') +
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
      cancel.hidden = !waiting;
      if (!record && !submitting)
        status.textContent =
          reason || tr('Цей запуск лише сумістить знімки.', 'This run only coregisters images.');
      if (link)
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
      map.data(list, coverage.common, roi, reset);
      updateBox();
      availability();
    }
    async function load() {
      const req = ++seq;
      hideImage();
      feedback.textContent = '';
      coverage = null;
      map.data([], null, roi);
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
      const date = master.value || val('reference-date');
      facts.textContent = tr('Читання метаданих…', 'Reading metadata…');
      try {
        const data = await api('/api/processing/coverage', {
          acquisitions: items,
          reference_date: date,
          swath: sw.value,
          polarization: pol.value,
          dem: dem.value.trim(),
          bursts: allowed,
        });
        if (req !== seq || !dlg.open) return;
        coverage = data;
        master.replaceChildren(
          ...data.dates.map((d) => new Option(d.date + '   ·   ' + d.platform, d.date)),
        );
        master.value = data.master.date;
        if (!selected.size) selected = new Set(data.master.bursts.map((b) => b.index));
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
            if (input.checked) selected.add(b.index);
            else selected.delete(b.index);
            renderCoverage(false);
          };
          picks.append(label('B' + b.index, input));
        }
        renderCoverage(true);
      } catch (e) {
        if (req === seq) {
          facts.textContent = '';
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
    for (const el of [sw, pol, master, dem]) el.onchange = load;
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
      clearTimeout(timer);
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

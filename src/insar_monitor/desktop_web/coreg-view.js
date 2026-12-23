/* Diagnostic viewer for the Desktop SAFE worker. No processing commands or file paths. */
(() => {
  'use strict';
  const tr = (ua, en) => window.sarvexT?.(ua, en) ?? ua;
  const el = (tag, text, cls) => {
    const item = document.createElement(tag);
    if (text != null) item.textContent = text;
    if (cls) item.className = cls;
    return item;
  };
  function button(label, fn) {
    const b = el('button', label, 'secondary');
    b.type = 'button';
    b.onclick = fn;
    return b;
  }
  function select(label, options = []) {
    const s = el('select');
    s.setAttribute('aria-label', label);
    for (const [value, name] of options) s.add(new Option(name, value));
    return s;
  }
  function rectangle(raw) {
    let a = JSON.parse(raw);
    if (a?.type === 'Feature') a = a.geometry;
    let box = a;
    if (a?.type === 'Polygon' && a.coordinates?.length === 1) {
      const ring = a.coordinates[0];
      if (
        ring.length !== 5 ||
        !ring.every((p) => Array.isArray(p) && p.length === 2 && p.every(Number.isFinite)) ||
        ring[0].some((v, i) => v !== ring[4][i]) ||
        new Set(ring.map((p) => p.join(','))).size !== 4 ||
        ring.slice(1).some(([x, y], i) => x !== ring[i][0] && y !== ring[i][1])
      )
        throw Error();
      const xs = ring.map((p) => p[0]),
        ys = ring.map((p) => p[1]);
      box = [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
    }
    if (!Array.isArray(box) || box.length !== 4 || !box.every(Number.isFinite)) throw Error();
    const [w, s, e, n] = box;
    if (w < -180 || e > 180 || s < -90 || n > 90 || w >= e || s >= n) throw Error();
    return { space: 'wgs84', bbox: box };
  }

  function editor(parent) {
    const source = document.getElementById('pixel-roi');
    const group = el('div', null, 'coreg-editor'),
      current = el('output'),
      msg = el('small');
    const input = el('input');
    input.placeholder = tr(
      'рядок₀, рядок₁, стовпець₀, стовпець₁',
      'row start, row end, column start, column end',
    );
    input.setAttribute('aria-label', input.placeholder);
    input.dataset.setup = 'pixel-roi';
    const show = () => {
      try {
        const r = JSON.parse(source.value || 'null');
        current.textContent = r
          ? (r.bbox ? 'WGS84 · ' : 'Radar · ') + (r.bbox || r.window).join(', ')
          : tr('Увесь burst', 'Whole burst');
        input.value = r?.window?.join(', ') || '';
      } catch {
        current.textContent = tr('Перевірте межі ROI', 'Check ROI limits');
      }
    };
    const set = (r) => {
      source.value = r ? JSON.stringify(r) : '';
      show();
      msg.textContent = '';
      for (const event of ['input', 'change']) source.dispatchEvent(new Event(event, { bubbles: true }));
    };
    const actions = el('div', null, 'coreg-actions');
    actions.append(
      button(tr('Взяти прямокутник з карти', 'Use map rectangle'), () => {
        try {
          set(rectangle(document.getElementById('asf-stack-aoi').value));
        } catch {
          msg.textContent = tr(
            'Намалюйте прямокутник на карті або задайте BBOX. Поточні межі збережено.',
            'Draw a rectangle or enter a BBOX. Current limits retained.',
          );
        }
      }),
      button(tr('Увесь burst', 'Whole burst'), () => set(null)),
    );
    const manual = el('div', null, 'coreg-manual');
    manual.append(
      el('strong', tr('Задати за пікселями', 'Set pixel window')),
      el(
        'small',
        tr(
          'Відлік від 0 у кожному burst. Кінцеві індекси не входять.',
          'Zero-based in each burst. End indices excluded.',
        ),
      ),
      input,
      button(tr('Застосувати межі', 'Apply bounds'), () => {
        const v = input.value.split(',').map((s) => (/^\d+$/.test(s.trim()) ? Number(s) : NaN));
        if (
          v.length !== 4 ||
          !v.every((n) => Number.isSafeInteger(n) && n < 2 ** 31) ||
          v[0] >= v[1] ||
          v[2] >= v[3]
        ) {
          msg.textContent = tr('Перевірте чотири межі у пікселях.', 'Check the four pixel limits.');
          return;
        }
        set({ space: 'radar', window: v });
      }),
    );
    msg.setAttribute('role', 'status');
    group.append(
      el('strong', tr('Область обробки після суміщення', 'Region after coregistration')),
      current,
      actions,
      el(
        'small',
        tr(
          'Межі карти копіюються один раз. Опора має бути всередині. Суміщення й ESD використовують повні bursts.',
          'Map bounds are copied once. Include the reference. Coregistration and ESD use full bursts.',
        ),
      ),
      manual,
      msg,
    );
    show();
    parent.append(group);
  }

  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const formatDate = (d) => d.slice(0, 4) + '-' + d.slice(4, 6) + '-' + d.slice(6);
  function open(jobId, onDisplayed) {
    document.querySelector('dialog.coreg-dialog')?.close();
    const base = '/api/jobs/' + encodeURIComponent(jobId) + '/coreg';
    const dialog = el('dialog', null, 'coreg-dialog');
    const title = el('strong', tr('Суміщення знімків', 'Coregistration'));
    dialog.setAttribute('aria-label', title.textContent);
    const heading = el('header'),
      tools = el('div', null, 'coreg-actions');
    const state = el('small'),
      info = el('div', null, 'coreg-info'),
      point = el('output'),
      status = el('small');
    status.setAttribute('role', 'status');
    const date = select(tr('Дата знімка', 'Acquisition date')),
      burst = select('Burst');
    const layer = select(tr('Шар', 'Layer'), [
      ['overlay', tr('Накладання', 'Overlay')],
      ['split', tr('Шторка', 'Swipe')],
      ['master', tr('Опорний', 'Reference')],
      ['secondary', tr('Суміщений', 'Resampled')],
      ['mask', tr('Спільна маска', 'Common mask')],
    ]);
    const slider = el('input');
    slider.type = 'range';
    slider.min = 0;
    slider.max = 100;
    slider.value = 50;
    slider.hidden = true;
    slider.setAttribute('aria-label', tr('Позиція шторки', 'Swipe position'));
    const stage = el('div', null, 'coreg-stage'),
      canvas = el('canvas');
    const context = canvas.getContext('2d', { willReadFrequently: true });
    canvas.hidden = true;
    const pane = el('div', null, 'coreg-pane');
    const divider = el('div', null, 'coreg-divider');
    const mark = el('div', null, 'coreg-selection');
    mark.hidden = divider.hidden = true;
    pane.append(canvas, divider, mark);
    stage.append(pane);
    const bounds = el('input');
    bounds.readOnly = true;
    bounds.hidden = true;
    bounds.setAttribute('aria-label', tr('Межі у пікселях', 'Pixel bounds'));
    bounds.onclick = () => bounds.select();
    const region = button(tr('Виділити вікно', 'Select window'), () => {
      const enable = region.getAttribute('aria-pressed') !== 'true';
      region.setAttribute('aria-pressed', String(enable));
      mark.hidden = bounds.hidden = true;
      if (enable)
        status.textContent = tr(
          'Протягніть мишею по зображенню. Межі можна скопіювати в нову чернетку.',
          'Drag over the image. Copy the limits to a new draft.',
        );
      else
        status.textContent = tr(
          'Колесо для масштабу · тягніть для зсуву · клік для виміру',
          'Wheel to zoom · drag to pan · click to sample',
        );
    });
    region.setAttribute('aria-pressed', 'false');
    const footer = el('div', null, 'coreg-footer'),
      legend = el('div', null, 'coreg-legend');
    const ref = el('span'),
      sec = el('span');
    legend.append(ref, sec, el('span', 'NoData', 'coreg-nodata'));
    let frame = null,
      raw = null,
      token = 0,
      pick = 0,
      drag = null,
      timer,
      zoomTimer,
      pending = null;
    const fitCanvas = () =>
      canvas.classList.toggle(
        'wide-preview',
        canvas.width * stage.clientHeight > canvas.height * stage.clientWidth,
      );
    const resize = new ResizeObserver(fitCanvas);
    resize.observe(stage);
    const route = () => base + '/' + date.value + '/' + burst.value;
    function draw() {
      slider.hidden = layer.value !== 'split';
      legend.classList.toggle('is-overlay', layer.value === 'overlay');
      if (!raw) return;
      const image = new ImageData(new Uint8ClampedArray(raw.data), canvas.width, canvas.height);
      const d = image.data,
        cut = (canvas.width * slider.value) / 100;
      for (let i = 0; i < d.length; i += 4) {
        if (!d[i + 3]) continue;
        if (layer.value === 'overlay') d[i + 2] = d[i];
        else {
          const left = layer.value === 'master' || (layer.value === 'split' && (i / 4) % canvas.width < cut);
          const v = layer.value === 'mask' ? 255 : d[i + (left ? 0 : 1)];
          d[i] = d[i + 1] = d[i + 2] = v;
        }
      }
      context.putImageData(image, 0, 0);
      divider.hidden = slider.hidden;
      divider.style.left = (100 * Math.ceil(cut)) / canvas.width + '%';
    }
    function showInfo(data) {
      const [a, b, c, d] = data.box;
      const px = (v) => (v == null ? 'N/A' : v.toFixed(5) + ' px');
      const limits = data.log1p_limits?.map((v) => v.toPrecision(4)).join(' … ');
      info.replaceChildren();
      const items = [
        [tr('Вікно', 'Window'), '[ ' + a + ', ' + b + ' ) × [ ' + c + ', ' + d + ' )'],
        [tr('Метод', 'Method'), data.method],
        [tr('Зсув за азимутом', 'Azimuth shift'), px(data.applied_shift_px)],
        ['ESD', data.esd_applied ? tr('застосовано', 'applied') : tr('без корекції', 'no correction')],
        [tr('Залишок ESD', 'ESD residual'), px(data.esd_residual_px)],
        [tr('Валідні у burst', 'Valid in burst'), (100 * data.full_valid_fraction).toFixed(1) + '%'],
        ['log(1 + |SLC|)', limits || 'NoData'],
      ];
      for (const [label, value] of items) {
        const cell = el('div');
        cell.append(el('small', label), el('b', value));
        info.append(cell);
      }
    }
    async function load(box = null) {
      if (!date.value || !burst.value) return;
      clearTimeout(zoomTimer);
      pending = null;
      drag = null;
      region.setAttribute('aria-pressed', 'false');
      mark.hidden = bounds.hidden = true;
      const id = ++token;
      pick++;
      point.textContent = '';
      status.textContent = tr('Читаю дані…', 'Loading…');
      if (!box) {
        frame = raw = null;
        canvas.hidden = true;
        info.replaceChildren();
      }
      try {
        const data = await api(route() + (box ? '?box=' + box.join(',') : ''));
        if (id !== token) return;
        const img = new Image();
        img.src = 'data:image/png;base64,' + data.png;
        await img.decode();
        if (id !== token) return;
        canvas.width = img.width;
        canvas.height = img.height;
        context.drawImage(img, 0, 0);
        raw = context.getImageData(0, 0, img.width, img.height);
        frame = data;
        ref.textContent = tr('Опорний', 'Master') + ' · ' + data.reference_id;
        sec.textContent =
          tr('Суміщений', 'Resampled') + ' · ' + data.secondary_id + ' · B' + data.secondary_burst;
        draw();
        canvas.hidden = false;
        fitCanvas();
        showInfo(data);
        if (data.valid_samples) onDisplayed?.();
        status.textContent = data.valid_samples
          ? tr(
              'Колесо для масштабу · тягніть для зсуву · клік для виміру',
              'Wheel to zoom · drag to pan · click to sample',
            )
          : tr('У прев’ю немає спільних валідних пікселів', 'No common valid preview samples');
      } catch (err) {
        if (id !== token) return;
        frame = raw = null;
        canvas.hidden = true;
        info.replaceChildren();
        status.textContent = err.message;
      }
    }
    function replace(s, values, label) {
      const current = s.value;
      if (Array.from(s.options, (o) => o.value).join() === values.join()) return;
      s.replaceChildren(...values.map((v) => new Option(label(v), String(v))));
      if (values.map(String).includes(current)) s.value = current;
    }
    async function refresh() {
      let active = false;
      try {
        const result = await api(base);
        if (!dialog.open) return;
        active = ['RUNNING', 'QUEUED', 'CANCELLING'].includes(result.state);
        state.textContent = result.swath + ' · ' + result.polarization + ' · ' + result.state;
        title.textContent = tr('Суміщення', 'Coregistration') + ' · ' + formatDate(result.reference);
        const prev = route();
        replace(date, result.dates, formatDate);
        replace(burst, result.bursts, (b) => 'Burst ' + b);
        if (!date.value) {
          token++;
          pick++;
          frame = raw = null;
          canvas.hidden = true;
          info.replaceChildren();
          point.textContent = '';
          status.textContent = active
            ? tr('Очікую на першу готову пару…', 'Waiting for the first completed pair…')
            : tr('Завершених пар немає. Перевірте журнал.', 'No completed pairs. Check the job log.');
        } else if (prev !== route()) load();
      } catch (err) {
        state.textContent = err.message;
      }
      if (active && dialog.open) timer = setTimeout(refresh, 2200);
    }
    const position = (e) => {
      const r = canvas.getBoundingClientRect();
      return [(e.clientY - r.top) / r.height, (e.clientX - r.left) / r.width];
    };
    function fit(y, x, h, w) {
      const [a, b, c, d] = frame.window;
      h = clamp(Math.round(h), 1, b - a);
      w = clamp(Math.round(w), 1, d - c);
      y = clamp(Math.round(y), a, b - h);
      x = clamp(Math.round(x), c, d - w);
      return [y, y + h, x, x + w];
    }
    function zoom(scale, [v, u] = [0.5, 0.5]) {
      if (!frame) return;
      const [a, b, c, d] = pending || frame.box,
        [y0, y1, x0, x1] = frame.window;
      const h = b - a,
        w = d - c;
      // Keep the parent pixel aspect even when zooming out of a tiny viewport.
      const fraction = clamp(
        scale * Math.max(h / (y1 - y0), w / (x1 - x0)),
        Math.min(1, 4 / Math.min(y1 - y0, x1 - x0)),
        1,
      );
      const nh = Math.round(fraction * (y1 - y0)),
        nw = Math.round(fraction * (x1 - x0));
      pending = fit(a + v * (h - nh), c + u * (w - nw), nh, nw);
      clearTimeout(zoomTimer);
      zoomTimer = setTimeout(() => load(pending), 110);
    }
    canvas.addEventListener(
      'wheel',
      (e) => {
        e.preventDefault();
        zoom(e.deltaY > 0 ? 1.45 : 1 / 1.45, position(e));
      },
      { passive: false },
    );
    canvas.onpointerdown = (e) => {
      if (!frame || e.button !== 0) return;
      canvas.setPointerCapture(e.pointerId);
      drag = position(e);
    };
    function selectPixels(event) {
      const [v, u] = position(event);
      const [y0, y1, x0, x1] = frame.box;
      const h = y1 - y0,
        w = x1 - x0;
      const pixel = (t, n) => clamp(Math.floor(t * n), 0, n - 1);
      const ya = pixel(Math.min(v, drag[0]), h),
        yb = pixel(Math.max(v, drag[0]), h) + 1;
      const xa = pixel(Math.min(u, drag[1]), w),
        xb = pixel(Math.max(u, drag[1]), w) + 1;
      mark.style.left = (100 * xa) / w + '%';
      mark.style.top = (100 * ya) / h + '%';
      mark.style.width = (100 * (xb - xa)) / w + '%';
      mark.style.height = (100 * (yb - ya)) / h + '%';
      mark.hidden = false;
      bounds.value = [ya + y0, yb + y0, xa + x0, xb + x0].join(', ');
    }
    canvas.onpointermove = (event) => {
      if (drag && frame && region.getAttribute('aria-pressed') === 'true') selectPixels(event);
    };
    canvas.onpointercancel = () => {
      drag = null;
      mark.hidden = bounds.hidden = true;
    };
    canvas.onpointerup = async (e) => {
      if (!drag || !frame) return;
      if (region.getAttribute('aria-pressed') === 'true') {
        selectPixels(e);
        drag = null;
        bounds.hidden = false;
        status.textContent = tr(
          'Межі на радарній сітці для нової чернетки · клікніть у полі, щоб скопіювати вручну.',
          'Radar bounds for a new draft · click the field and copy the values.',
        );
        bounds.select();
        return;
      }
      const [v, u] = position(e),
        dy = drag[0] - v,
        dx = drag[1] - u;
      drag = null;
      const [a, b, c, d] = frame.box,
        h = b - a,
        w = d - c;
      if (Math.hypot(dy * canvas.clientHeight, dx * canvas.clientWidth) > 4) {
        load(fit(a + h * dy, c + w * dx, h, w));
        return;
      }
      // Same centre-based sampling as the server, including for decimated previews.
      const offset = (v, n, size) => Math.floor(((clamp(Math.floor(v * n), 0, n - 1) + 0.5) * size) / n);
      const row = a + offset(v, canvas.height, h),
        col = c + offset(u, canvas.width, w),
        id = ++pick;
      try {
        const p = await api(route() + '?row=' + row + '&col=' + col);
        if (id !== pick) return;
        point.textContent =
          'r ' +
          row +
          ' · c ' +
          col +
          '    ' +
          (p.valid
            ? 'A₁ ' +
              p.master_amplitude.toPrecision(7) +
              '  ·  A₂ ' +
              p.secondary_amplitude.toPrecision(7) +
              '  ·  ' +
              p.latitude.toFixed(7) +
              '°, ' +
              p.longitude.toFixed(7) +
              '°'
            : 'NoData');
      } catch (err) {
        if (id === pick) point.textContent = err.message;
      }
    };
    date.onchange = burst.onchange = () => load();
    layer.onchange = slider.oninput = draw;
    heading.append(
      title,
      state,
      button(tr('Закрити', 'Close'), () => dialog.close()),
    );
    tools.append(
      date,
      burst,
      layer,
      slider,
      button('−', () => zoom(1.6)),
      button('+', () => zoom(1 / 1.6)),
      button(tr('До меж', 'Fit'), () => load()),
      region,
      bounds,
    );
    footer.append(
      status,
      point,
      el(
        'small',
        tr(
          'Колір показує різницю амплітуд. Оцінка точності потребує незалежної перевірки.',
          'Colour indicates amplitude differences. Accuracy needs independent validation.',
        ),
      ),
    );
    dialog.append(heading, tools, legend, stage, info, footer);
    dialog.onclose = () => {
      resize.disconnect();
      token++;
      pick++;
      clearTimeout(timer);
      clearTimeout(zoomTimer);
      dialog.remove();
    };
    document.body.append(dialog);
    dialog.showModal();
    refresh();
  }
  window.sarvexCoreg = { editor, open };
})();

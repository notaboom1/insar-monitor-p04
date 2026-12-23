'use strict';
(() => {
  const rad = Math.PI / 180;
  const project = ([x, y]) => [(x + 180) / 360, (1 - Math.asinh(Math.tan(rad * y)) / Math.PI) / 2];
  const geographic = ([x, y]) => [360 * x - 180, Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) / rad];
  const clamp = (a, lo, hi) => Math.max(lo, Math.min(a, hi));
  function extent(points) {
    const xs = points.map((p) => p[0]),
      ys = points.map((p) => p[1]);
    return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  }
  // Sutherland-Hodgman. Ignore touches, keep any positive area. The final
  // selection is made by the engine on actual radar pixel centres.
  function intersects(ring, box) {
    if (!box) return true;
    let out = ring;
    for (let k = 0; k < 4; k++) {
      const axis = k % 2,
        limit = box[k],
        inside = (p) => (k < 2 ? p[axis] >= limit : p[axis] <= limit);
      const input = out;
      if (input.length < 3) return false;
      let a = input.at(-1);
      out = [];
      for (const b of input) {
        if (inside(a) !== inside(b)) {
          const t = (limit - a[axis]) / (b[axis] - a[axis]);
          out.push(a.map((v, i) => v + t * (b[i] - v)));
        }
        if (inside(b)) out.push(b);
        a = b;
      }
    }
    if (out.length < 3) return false;
    const [x, y] = out[0];
    return (
      Math.abs(
        out.reduce((sum, [ax, ay], i) => {
          const [bx, by] = out[(i + 1) % out.length];
          return sum + (ax - x) * (by - y) - (bx - x) * (ay - y);
        }, 0),
      ) > 1e-19
    );
  }
  function mount(canvas, credit, changed) {
    const ctx = canvas.getContext('2d'),
      imagery = window.sarvexImagery;
    let center = [0.5, 0.5],
      zoom = 2,
      box = null,
      parts = [],
      common = [],
      drag = null,
      mode = 'select',
      satellite = true,
      frame,
      disposed = false;
    const tiles = new Map();
    const size = () => 256 * 2 ** zoom;
    const local = ([x, y]) => [
      (x - center[0]) * size() + canvas.width / 2,
      (y - center[1]) * size() + canvas.height / 2,
    ];
    const world = ([x, y]) => [
      center[0] + (x - canvas.width / 2) / size(),
      center[1] + (y - canvas.height / 2) / size(),
    ];
    function redraw() {
      if (!frame && !disposed) frame = requestAnimationFrame(draw);
    }
    function path(ring) {
      ring.forEach((p, i) => {
        const [x, y] = local(project(p));
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      });
      ctx.closePath();
    }
    const offline = document.createElement('small');
    offline.className = 'prep-offline';
    offline.textContent =
      window.sarvexT?.(
        'Підкладка недоступна · показано контури',
        'Basemap unavailable · outlines only',
      ) ?? 'Підкладка недоступна · показано контури';
    offline.hidden = true;
    credit.after(offline);
    function background() {
      let loaded = false,
        pending = false;
      ctx.fillStyle = '#233c47';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      if (satellite && imagery && parts.length) {
        const level = Math.min(zoom, imagery.maxZoom()),
          n = 2 ** level,
          step = size() / n;
        const [x0, y0] = world([0, 0]).map((v) => Math.floor(v * n));
        const [x1, y1] = world([canvas.width, canvas.height]).map((v) => Math.floor(v * n));
        for (let x = Math.max(x0, 0); x <= Math.min(n - 1, x1); x++)
          for (let y = Math.max(y0, 0); y <= Math.min(n - 1, y1); y++) {
            const url = imagery.tileUrl(level, y, x);
            let image = tiles.get(url);
            if (!image) {
              image = new Image();
              image.referrerPolicy = imagery.referrerPolicy();
              image.onload = image.onerror = redraw;
              image.src = url;
              if (tiles.size >= 96) tiles.delete(tiles.keys().next().value);
            } else tiles.delete(url);
            tiles.set(url, image);
            if (!image.complete) pending = true;
            if (image.naturalWidth) {
              loaded = true;
              const [px, py] = local([x / n, y / n]);
              ctx.drawImage(image, Math.round(px), Math.round(py), step, step);
            }
          }
      }
      offline.hidden = !satellite || !parts.length || pending || loaded;
      credit.hidden = !satellite || !loaded;
      ctx.strokeStyle = 'rgba(212,241,246,.15)';
      ctx.beginPath();
      const [ox, oy] = local([0, 0]);
      for (let x = ox % 96; x < canvas.width; x += 96) {
        ctx.moveTo(x, 0);
        ctx.lineTo(x, canvas.height);
      }
      for (let y = oy % 96; y < canvas.height; y += 96) {
        ctx.moveTo(0, y);
        ctx.lineTo(canvas.width, y);
      }
      ctx.stroke();
    }
    function draw() {
      frame = null;
      if (disposed || canvas.clientWidth === 0) return;
      canvas.width = canvas.clientWidth;
      canvas.height = canvas.clientHeight;
      ctx.save();
      ctx.filter = 'grayscale(100%) brightness(42%)';
      background();
      ctx.restore();
      if (!parts.length) return;
      ctx.save();
      ctx.beginPath();
      for (const p of parts) path(p.ring);
      ctx.clip();
      if (common.length) {
        ctx.beginPath();
        common.forEach(path);
        ctx.clip('evenodd');
        background();
        ctx.fillStyle = 'rgba(30,206,175,.10)';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
      }
      ctx.restore();
      ctx.lineWidth = 1.8;
      ctx.strokeStyle = '#4ee2c3';
      ctx.font = 'bold 12px system-ui';
      for (const p of parts) {
        ctx.beginPath();
        path(p.ring);
        ctx.stroke();
        const [x, y] = local(project(p.ring[0]));
        const tx = clamp(x, 3, canvas.width - 52),
          ty = clamp(y - 21, 4, canvas.height - 24);
        if (x >= 0 && x < canvas.width && y >= 0 && y < canvas.height) {
          ctx.fillStyle = '#102725';
          ctx.fillRect(tx, ty, 48, 21);
          ctx.fillStyle = '#7dffe4';
          ctx.fillText('B' + p.index, tx + 6, ty + 15);
        }
      }
      ctx.save();
      ctx.beginPath();
      for (const p of parts) path(p.ring);
      ctx.clip();
      ctx.lineWidth = 1;
      ctx.setLineDash([6, 5]);
      ctx.strokeStyle = '#fff';
      ctx.beginPath();
      common.forEach(path);
      ctx.stroke();
      ctx.restore();
      if (box) {
        const [w, s, e, n] = box,
          [x, y] = local(project([w, n])),
          [r, b] = local(project([e, s]));
        ctx.fillStyle = 'rgba(255,185,51,.15)';
        ctx.fillRect(x, y, r - x, b - y);
        ctx.strokeStyle = '#ffc358';
        ctx.lineWidth = 2.5;
        ctx.strokeRect(x, y, r - x, b - y);
        ctx.fillStyle = '#ffc358';
        for (const a of [x, r]) for (const t of [y, b]) ctx.fillRect(a - 3, t - 3, 6, 6);
      }
      ctx.fillStyle = '#09161dd9';
      ctx.fillRect(0, canvas.height - 24, canvas.width, 24);
      ctx.fillStyle = '#d2e3ea';
      ctx.font = '12px monospace';
      ctx.fillText(
        'WGS84   ' +
          geographic(center)
            .map((v) => v.toFixed(6) + '°')
            .join('   ') +
          '     z' +
          zoom,
        10,
        canvas.height - 8,
      );
    }
    function fit() {
      if (!parts.length) return;
      const [x, y, r, b] = extent(parts.flatMap((p) => p.ring.map(project)));
      center = [(x + r) / 2, (y + b) / 2];
      zoom = clamp(
        Math.floor(
          Math.log2(
            Math.min((canvas.clientWidth - 48) / (r - x), (canvas.clientHeight - 60) / (b - y)) / 256,
          ),
        ),
        1,
        22,
      );
      redraw();
    }
    function scale(delta, p = [canvas.width / 2, canvas.height / 2]) {
      if (drag) return;
      const a = world(p);
      zoom = clamp(zoom + delta, 1, 22);
      const b = world(p);
      center = center.map((v, i) => clamp(v + a[i] - b[i], 0, 1));
      redraw();
    }
    const pos = (e) => {
      const rect = canvas.getBoundingClientRect();
      return [clamp(e.clientX - rect.left, 0, rect.width), clamp(e.clientY - rect.top, 0, rect.height)];
    };
    canvas.onwheel = (e) => {
      e.preventDefault();
      scale(e.deltaY < 0 ? 1 : -1, pos(e));
    };
    canvas.onpointerdown = (e) => {
      if (!parts.length || drag || e.button !== 0) return;
      canvas.setPointerCapture(e.pointerId);
      drag = { id: e.pointerId, start: pos(e), center, box, pan: mode === 'pan' || e.shiftKey };
    };
    canvas.onpointermove = (e) => {
      if (!drag || drag.id !== e.pointerId) return;
      const p = pos(e);
      if (drag.pan) center = drag.center.map((v, i) => clamp(v + (drag.start[i] - p[i]) / size(), 0, 1));
      else {
        let end = p;
        if (mode === 'square') {
          const dx=p[0]-drag.start[0], dy=p[1]-drag.start[1];
          const sx=dx<0?-1:1, sy=dy<0?-1:1;
          const side=Math.min(Math.abs(dx), Math.abs(dy),
            sx<0?drag.start[0]:canvas.width-drag.start[0],
            sy<0?drag.start[1]:canvas.height-drag.start[1]);
          end=[drag.start[0]+sx*side,drag.start[1]+sy*side];
        }
        box = end.every((v, i) => Math.abs(v - drag.start[i]) > 3)
          ? extent([drag.start, end].map((a) => geographic(world(a).map((v) => clamp(v, 0, 1)))))
          : drag.box;
        changed(box);
      }
      redraw();
    };
    canvas.onpointerup = (e) => {
      if (drag?.id === e.pointerId) {
        canvas.onpointermove(e);
        drag = null;
      }
    };
    canvas.onlostpointercapture = (e) => {
      if (drag?.id === e.pointerId) {
        box = drag.box;
        drag = null;
        changed(box);
        redraw();
      }
    };
    const observer = new ResizeObserver(redraw);
    observer.observe(canvas);
    function imageryMode(on) {
      satellite = on;
      credit.hidden = !on;
      if (on) imagery?.credit(credit);
      redraw();
    }
    imageryMode(true);
    return {
      fit,
      scale,
      imageryMode,
      mode(next) {
        mode = next;
        canvas.style.cursor = mode === 'pan' ? 'grab' : 'crosshair';
      },
      data(list, geometry, roi, reset = true) {
        parts = list;
        box = roi;
        drag = null;
        common =
          geometry?.type === 'Polygon'
            ? geometry.coordinates
            : geometry?.type === 'MultiPolygon'
              ? geometry.coordinates.flat()
              : [];
        if (reset) fit();
        redraw();
      },
      setBox(next) {
        box = next;
        changed(box);
        redraw();
      },
      destroy() {
        disposed = true;
        observer.disconnect();
        cancelAnimationFrame(frame);
        tiles.clear();
      },
    };
  }
  window.sarvexPreparationMap = { mount, intersects };
})();

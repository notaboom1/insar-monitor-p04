// Coordinates passed across this module's boundary are zero-based source pixels.
// The shared camera lives in normalized image space, independently of PNG resolution.
const STATUS = new Map([
  ["candidate", "#f5bd42"],
  ["selected", "#29d6b1"],
  ["rejected", "#f16d65"],
  ["reference", "#60a5fa"],
]);
const INK = "#101e2b";
const MAX_PIXELS = 4 * 1024 * 1024;
const clamp = (x, low, high) => Math.max(low, Math.min(high, x));
const TAU = 2 * Math.PI;

function metricColor({ range, ramp }) {
  if (
    !range?.every(Number.isFinite) ||
    range.length !== 2 ||
    range[0] > range[1] ||
    !ramp?.length ||
    !ramp.every((c) => /^#[a-f0-9]{6}$/i.test(c))
  )
    return () => null;
  const [lo, hi] = range;
  const rgb = ramp.map((c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)));
  // Quantize only the marker paint. Selection always returns the original point ID.
  const colors = Array.from({ length: 129 }, (_, i) => {
    const t = (i / 128) * (rgb.length - 1);
    const j = Math.floor(t);
    const next = rgb[Math.min(j + 1, rgb.length - 1)];
    return "rgb(" + rgb[j].map((v, k) => Math.round(v + (next[k] - v) * (t - j))).join(",") + ")";
  });
  return (v) =>
    Number.isFinite(v) ? colors[lo === hi ? 64 : Math.round(128 * clamp((v - lo) / (hi - lo), 0, 1))] : null;
}

function prepare(layer) {
  const { overlay, info, metric } = layer;
  if (!overlay) return layer;
  const color = metricColor(layer);
  const byId = new Map(),
    groups = new Map(),
    edges = [];
  for (const point of overlay.points) {
    const paint =
      metric && metric !== "status" ? color(point.metrics?.[metric]?.value) : STATUS.get(point.status);
    if (!paint) continue;
    const item = {
      point,
      u: (point.col + 0.5) / info.width,
      v: (point.row + 0.5) / info.height,
      x: 0,
      y: 0,
    };
    byId.set(point.id, item);
    if (!groups.has(paint)) groups.set(paint, []);
    groups.get(paint).push(item);
  }
  for (const { source, target } of overlay.edges || []) {
    const a = byId.get(source),
      b = byId.get(target);
    if (a && b) edges.push([a, b]);
  }
  return { ...layer, byId, groups, edges };
}

function drawOverlay(ctx, layer, box, panelWidth, panelHeight, zoom) {
  const { byId, groups, edges } = layer;
  const r = clamp(
    (Math.sqrt((panelWidth * panelHeight) / Math.max(1, byId.size)) / 5) * Math.sqrt(zoom),
    1.7,
    4.5,
  );
  for (const p of byId.values()) {
    p.x = box.x + box.w * p.u;
    p.y = box.y + box.h * p.v;
  }
  ctx.lineWidth = 1;
  ctx.strokeStyle = "rgba(195,236,251,.55)";
  ctx.beginPath();
  let count = 0;
  for (const [a, b] of edges) {
    if (
      (a.x < 0 && b.x < 0) ||
      (a.y < 0 && b.y < 0) ||
      (a.x > panelWidth && b.x > panelWidth) ||
      (a.y > panelHeight && b.y > panelHeight)
    )
      continue;
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    if (++count % 2048 === 0) {
      ctx.stroke();
      ctx.beginPath();
    }
  }
  ctx.stroke();
  ctx.strokeStyle = "rgba(0,15,28,.85)";
  ctx.lineWidth = r > 2 ? 1.25 : 0.7;
  for (const [paint, points] of groups) {
    ctx.fillStyle = paint;
    ctx.beginPath();
    count = 0;
    for (const p of points) {
      if (p.x < -r || p.x > panelWidth + r || p.y < -r || p.y > panelHeight + r) continue;
      ctx.moveTo(p.x + r, p.y);
      ctx.arc(p.x, p.y, r, 0, TAU);
      if (++count % 1024 === 0) {
        ctx.fill();
        ctx.stroke();
        ctx.beginPath();
      }
    }
    ctx.fill();
    ctx.stroke();
  }
}

function drawSelection(ctx, x, y) {
  ctx.beginPath();
  ctx.arc(x, y, 9, 0, TAU);
  for (const [dx, dy] of [
    [1, 0],
    [-1, 0],
    [0, 1],
    [0, -1],
  ]) {
    ctx.moveTo(x + dx * 7, y + dy * 7);
    ctx.lineTo(x + dx * 14, y + dy * 14);
  }
  ctx.lineWidth = 4;
  ctx.strokeStyle = "rgba(0,15,28,.85)";
  ctx.stroke();
  ctx.lineWidth = 1.8;
  ctx.strokeStyle = "#fff";
  ctx.stroke();
}

function drawTitle(ctx, text, width) {
  if (!text || width < 60) return;
  ctx.font = "600 12px system-ui, sans-serif";
  let label = String(text).slice(0, 150);
  const maxWidth = width - 42;
  while (label.length > 1 && ctx.measureText(label + "…").width > maxWidth) {
    label = label.slice(0, -1);
  }
  if (label !== text) label += "…";
  ctx.fillStyle = "rgba(6,17,29,.82)";
  ctx.fillRect(10, 10, ctx.measureText(label).width + 20, 26);
  ctx.fillStyle = "#f4fbff";
  ctx.textBaseline = "middle";
  ctx.fillText(label, 20, 23);
}

export class Viewport {
  constructor(canvas, onSelect = () => {}, onZoom = () => {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d", { alpha: false });
    this.onSelect = onSelect;
    this.onZoom = onZoom;
    this.layers = [];
    this.camera = { x: 0.5, y: 0.5, z: 1 };
    this.pointers = new Map();
    this.controller = new AbortController();
    if (canvas.tabIndex < 0) canvas.tabIndex = 0;
    if (!canvas.hasAttribute("aria-label"))
      canvas.setAttribute(
        "aria-label",
        "Карта. Стрілки для переміщення, плюс і мінус для масштабу, 0 для огляду, Enter для вибору в центрі.",
      );
    canvas.style.touchAction = "none";
    canvas.style.cursor = "crosshair";
    const listen = (event, fn) =>
      canvas.addEventListener(event, fn, { signal: this.controller.signal, passive: false });
    listen("pointerdown", (e) => this._start(e));
    listen("pointermove", (e) => this._move(e));
    listen("pointerup", (e) => this._end(e));
    listen("pointercancel", (e) => this._end(e));
    listen("lostpointercapture", (e) => this._end(e));
    listen("wheel", (e) => this._wheel(e));
    listen("keydown", (e) => this._key(e));
    this.resize = new ResizeObserver(() => this._schedule());
    this.resize.observe(canvas);
    this.redraw();
  }

  setLayers(left, right = null, preserve = false) {
    if (!left) return this.clear();
    this._stopGestures();
    this.layers = right ? [prepare(left), prepare(right)] : [prepare(left)];
    if (!preserve) {
      this.selected = null;
      this.camera = { x: 0.5, y: 0.5, z: 1 };
    }
    this.redraw();
    this.onZoom(this.camera.z);
  }

  fit() {
    this.camera = { x: 0.5, y: 0.5, z: 1 };
    this._schedule();
    this.onZoom(1);
  }

  zoomBy(factor) {
    if (!this.layers.length || !Number.isFinite(factor) || factor <= 0) return;
    const { w, h } = this._layout();
    this._navigate(w / 2, h / 2, 0, 0, factor);
  }

  select(point) {
    this.selected = point;
    this._schedule();
  }

  clear() {
    this._stopGestures();
    this.layers = [];
    this.selected = null;
    this.camera = { x: 0.5, y: 0.5, z: 1 };
    this.redraw();
  }

  destroy() {
    this.controller.abort();
    this.resize.disconnect();
    this._stopGestures();
    this.layers = [];
    cancelAnimationFrame(this.frame);
    this.canvas.width = this.canvas.height = 1;
  }

  _layout() {
    const bounds = this.canvas.getBoundingClientRect();
    const w = bounds.width / (this.layers.length || 1);
    return { bounds, w, h: bounds.height };
  }

  _box(w, h) {
    const { width, height } = this.layers[0].info;
    const camera = this.camera;
    const fit = Math.min(w / width, h / height);
    const iw = width * fit * camera.z,
      ih = height * fit * camera.z;
    // Retain at most the margins of the fitted image. Anchored zoom must also
    // keep the cursor over its original source pixel on a letterboxed axis.
    const margin = 0.5 / camera.z;
    camera.x = clamp(camera.x, margin, 1 - margin);
    camera.y = clamp(camera.y, margin, 1 - margin);
    return { x: w / 2 - camera.x * iw, y: h / 2 - camera.y * ih, w: iw, h: ih };
  }

  _schedule() {
    if (!this.frame && !this.controller.signal.aborted) {
      this.frame = requestAnimationFrame(() => this.redraw());
    }
  }

  redraw() {
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    const { bounds, w, h } = this._layout();
    const { canvas, ctx } = this;
    if (!w || !h || !this.layers.length) {
      canvas.width = canvas.height = 1;
      ctx.fillStyle = INK;
      ctx.fillRect(0, 0, 1, 1);
      return;
    }
    const ratio = Math.min(
      window.devicePixelRatio || 1,
      4096 / Math.max(bounds.width, h),
      Math.sqrt(MAX_PIXELS / (bounds.width * h)),
    );
    const cw = Math.max(1, Math.floor(bounds.width * ratio));
    const ch = Math.max(1, Math.floor(h * ratio));
    if (canvas.width !== cw) canvas.width = cw;
    if (canvas.height !== ch) canvas.height = ch;
    ctx.setTransform(cw / bounds.width, 0, 0, ch / h, 0, 0);
    ctx.fillStyle = INK;
    ctx.fillRect(0, 0, bounds.width, h);
    ctx.imageSmoothingEnabled = false;

    const box = this._box(w, h);
    this.layers.forEach((layer, i) => {
      const { image, info } = layer;
      ctx.save();
      ctx.translate(i * w, 0);
      ctx.beginPath();
      ctx.rect(0, 0, w, h);
      ctx.clip();
      // Only draw the visible source region, including at very high zoom.
      const x = Math.max(0, box.x),
        y = Math.max(0, box.y);
      const dw = Math.min(w, box.x + box.w) - x;
      const dh = Math.min(h, box.y + box.h) - y;
      const sx = (image.naturalWidth || image.width) / box.w;
      const sy = (image.naturalHeight || image.height) / box.h;
      ctx.drawImage(image, (x - box.x) * sx, (y - box.y) * sy, dw * sx, dh * sy, x, y, dw, dh);
      if (layer.overlay) drawOverlay(ctx, layer, box, w, h, this.camera.z);
      if (this.selected) {
        const { col, row } = this.selected;
        const px = box.x + ((col + 0.5) / info.width) * box.w;
        const py = box.y + ((row + 0.5) / info.height) * box.h;
        if (px >= 0 && px < w && py >= 0 && py < h) drawSelection(ctx, px, py);
      }
      if (this.layers.length > 1) drawTitle(ctx, layer.title, w);
      ctx.restore();
    });
    if (this.layers.length > 1) {
      ctx.fillStyle = "#e7edf2";
      ctx.fillRect(w - 1, 0, 2, h);
    }
  }

  _navigate(x, y, dx, dy, factor) {
    const { w, h } = this._layout();
    if (!w || !h || !this.layers.length) return;
    const camera = this.camera;
    const old = this._box(w, h);
    const z = clamp(camera.z * factor, 1, 65536);
    const scale = z / camera.z;
    // Anchor the same world location under the moving pointer or pinch centre.
    camera.x += ((x - w / 2) * (1 - 1 / scale) - dx / scale) / old.w;
    camera.y += ((y - h / 2) * (1 - 1 / scale) - dy / scale) / old.h;
    camera.z = z;
    this._box(w, h);
    this._schedule();
    if (scale !== 1) this.onZoom(z);
  }

  _pick(x, y, tolerance) {
    const { w, h } = this._layout();
    if (!w || !h || !this.layers.length) return;
    const panel = x >= w && this.layers.length === 2 ? 1 : 0;
    x -= panel * w;
    const box = this._box(w, h);
    const u = (x - box.x) / box.w,
      v = (y - box.y) / box.h;
    if (u < 0 || v < 0 || u >= 1 || v >= 1) return;
    const layer = this.layers[panel];
    let hit;
    if (layer.overlay) {
      let closest = tolerance * tolerance;
      for (const p of layer.byId.values()) {
        const px = box.x + box.w * p.u,
          py = box.y + box.h * p.v;
        if (px < 0 || px >= w || py < 0 || py >= h) continue;
        const d2 = (px - x) ** 2 + (py - y) ** 2;
        if (d2 <= closest) {
          closest = d2;
          hit = { col: p.point.col, row: p.point.row, point_id: p.point.id };
        }
      }
    } else {
      hit = { col: Math.floor(u * layer.info.width), row: Math.floor(v * layer.info.height) };
    }
    if (hit) {
      this.select(hit);
      this.onSelect(hit);
    }
  }

  _wheel(e) {
    if (!this.layers.length || !e.deltaY) return;
    e.preventDefault();
    const { bounds, w } = this._layout();
    const delta = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 500 : 1);
    this._navigate(
      (e.clientX - bounds.left) % w,
      e.clientY - bounds.top,
      0,
      0,
      Math.exp(clamp(-0.002 * delta, -1, 1)),
    );
  }

  _key(e) {
    if (!this.layers.length || e.ctrlKey || e.altKey || e.metaKey) return;
    const { w, h } = this._layout();
    switch (e.key) {
      case "+":
      case "=":
        this.zoomBy(1.35);
        break;
      case "-":
        this.zoomBy(1 / 1.35);
        break;
      case "0":
      case "Home":
        this.fit();
        break;
      case "Enter":
        this._pick(w / 2, h / 2, 10);
        break;
      case "ArrowLeft":
        this._navigate(0, 0, 48, 0, 1);
        break;
      case "ArrowRight":
        this._navigate(0, 0, -48, 0, 1);
        break;
      case "ArrowUp":
        this._navigate(0, 0, 0, 48, 1);
        break;
      case "ArrowDown":
        this._navigate(0, 0, 0, -48, 1);
        break;
      default:
        return;
    }
    e.preventDefault();
  }

  _start(e) {
    if (!this.layers.length || e.button !== 0 || this.pointers.size >= 2) return;
    e.preventDefault();
    this.canvas.focus({ preventScroll: true });
    this.canvas.setPointerCapture(e.pointerId);
    this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const { bounds, w } = this._layout();
    if (this.pointers.size === 1) {
      this.startX = e.clientX;
      this.startY = e.clientY;
      this.panel = e.clientX - bounds.left >= w ? 1 : 0;
      this.dragged = false;
    } else {
      this.dragged = true;
    }
  }

  _gesture() {
    const [a, b] = this.pointers.values();
    return b
      ? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, distance: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)) }
      : { x: a.x, y: a.y, distance: 1 };
  }

  _move(e) {
    if (!this.pointers.has(e.pointerId)) return;
    if (!this.dragged && Math.hypot(e.clientX - this.startX, e.clientY - this.startY) < 4) return;
    this.dragged = true;
    this.canvas.style.cursor = "grabbing";
    const before = this._gesture();
    this.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const after = this._gesture();
    const { bounds, w } = this._layout();
    this._navigate(
      before.x - bounds.left - this.panel * w,
      before.y - bounds.top,
      after.x - before.x,
      after.y - before.y,
      after.distance / before.distance,
    );
  }

  _end(e) {
    if (!this.pointers.delete(e.pointerId) || this.pointers.size) return;
    this.canvas.style.cursor = "crosshair";
    if (
      e.type !== "pointerup" ||
      this.dragged ||
      Math.hypot(e.clientX - this.startX, e.clientY - this.startY) >= 4
    )
      return;
    const { bounds } = this._layout();
    this._pick(e.clientX - bounds.left, e.clientY - bounds.top, e.pointerType === "touch" ? 18 : 10);
  }

  _stopGestures() {
    for (const id of this.pointers.keys()) {
      if (this.canvas.hasPointerCapture(id)) this.canvas.releasePointerCapture(id);
    }
    this.pointers.clear();
    this.canvas.style.cursor = "crosshair";
  }
}

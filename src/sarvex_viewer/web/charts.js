// Source values stay unmodified. Only the canvas scales and tick labels are rounded.
const INK = "#1a3042";
const MUTED = "#576e82";
const GRID = "#e1e9ee";
const PALETTE = ["#087e78", "#db6c35", "#4867c8", "#a24b84", "#857021", "#538330"];
const chartStates = new WeakMap();
const finite = Number.isFinite;
const clamp = (x, lo, hi) => Math.max(lo, Math.min(hi, x));
const fmt = new Intl.NumberFormat("uk-UA", { maximumSignificantDigits: 5, useGrouping: false });
const label = (n) =>
  Math.abs(n) >= 1e6 || (n !== 0 && Math.abs(n) < 1e-4) ? n.toExponential(2) : fmt.format(n);
const textWidth = (ctx, text) => ctx.measureText(text).width;
const font = (ctx, size = 11, weight = 500) => {
  ctx.font = `${weight} ${size}px system-ui, "Segoe UI", sans-serif`;
  ctx.textBaseline = "middle";
};

function shorten(ctx, text, width) {
  if (textWidth(ctx, text) <= width) return text;
  let low = 0,
    high = text.length;
  while (low + 1 < high) {
    const middle = Math.floor((low + high) / 2);
    if (textWidth(ctx, text.slice(0, middle) + "…") <= width) low = middle;
    else high = middle;
  }
  return text.slice(0, low) + "…";
}

function print(ctx, text, x, y, color = MUTED, align = "left") {
  ctx.fillStyle = color;
  ctx.textAlign = align;
  ctx.fillText(text, x, y);
}

function stroke(ctx, x1, y1, x2, y2, color = GRID, width = 1) {
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(x2, y2);
  ctx.strokeStyle = color;
  ctx.lineWidth = width;
  ctx.stroke();
}

function dot(ctx, x, y, r, fill, outline = "#ffffff") {
  ctx.beginPath();
  ctx.arc(x, y, r, 0, 2 * Math.PI);
  ctx.fillStyle = fill;
  ctx.fill();
  ctx.strokeStyle = outline;
  ctx.lineWidth = 1.2;
  ctx.stroke();
}

function empty(ctx, width, height, message) {
  font(ctx, 12);
  print(ctx, shorten(ctx, message, width - 12), width / 2, height / 2, MUTED, "center");
  return { items: [], message };
}

// One shared observer. Hiding a tab does not clear the chart for later export.
const resize = new ResizeObserver((entries) => {
  for (const entry of entries) chartStates.get(entry.target)?.paint();
});

export function clearChart(canvas) {
  const old = chartStates.get(canvas);
  if (!old) return;
  old.cancel.abort();
  old.tip.remove();
  cancelAnimationFrame(old.frame);
  resize.unobserve(canvas);
  chartStates.delete(canvas);
  canvas.getContext("2d").clearRect(0, 0, canvas.clientWidth, canvas.clientHeight);
  canvas.removeAttribute("aria-label");
  canvas.removeAttribute("role");
  canvas.removeAttribute("aria-busy");
  canvas.removeAttribute("tabindex");
  canvas.style.cursor = "";
}

function present(canvas, title, render) {
  clearChart(canvas);
  const cancel = new AbortController();
  const tip = document.createElement("div");
  tip.className = "sarvex-chart-tooltip";
  tip.setAttribute("role", "tooltip");
  Object.assign(tip.style, {
    position: "fixed",
    zIndex: "2147483646",
    pointerEvents: "none",
    whiteSpace: "pre-line",
    color: "#fff",
    background: "#172e40",
    borderRadius: "7px",
    padding: "8px 11px",
    font: "12px/1.55 system-ui, sans-serif",
    boxShadow: "0 5px 22px #15293833",
    maxWidth: "min(345px, 88vw)",
    maxHeight: "70vh",
    overflow: "hidden",
    overflowWrap: "anywhere",
  });
  const ctx = canvas.getContext("2d");
  let hit,
    cursor = -1,
    items = [];
  const state = { cancel, tip, paint, frame: 0, exportName: null };
  let lastSize;
  canvas.setAttribute("role", "img");
  canvas.setAttribute("aria-label", title);
  canvas.tabIndex = 0;

  function hide() {
    tip.remove();
    canvas.style.cursor = "";
  }
  function show(item, clientX, clientY) {
    if (!item) {
      hide();
      return;
    }
    const root = canvas.closest("dialog[open]") || document.fullscreenElement || document.body;
    tip.textContent = item.describe();
    if (!tip.isConnected) root.append(tip);
    const { width, height } = tip.getBoundingClientRect();
    const x = clientX + 14 + width > innerWidth ? clientX - 14 - width : clientX + 14;
    tip.style.left = clamp(x, 4, innerWidth - width - 4) + "px";
    tip.style.top = clamp(clientY - height / 2, 4, innerHeight - height - 4) + "px";
    canvas.style.cursor = "crosshair";
  }
  function paint() {
    const w = canvas.clientWidth,
      h = canvas.clientHeight;
    if (!w || !h) {
      hide();
      return;
    }
    const factor = Math.min(window.devicePixelRatio || 1, 2, Math.sqrt(4e6 / (w * h)));
    const size = [w, h, factor].join("/");
    if (lastSize === size) return;
    lastSize = size;
    hide();
    cancelAnimationFrame(state.frame);
    state.frame = 0;
    canvas.width = Math.round(w * factor);
    canvas.height = Math.round(h * factor);
    ctx.setTransform(canvas.width / w, 0, 0, canvas.height / h, 0, 0);
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, w, h);
    font(ctx);
    const result = w < 155 || h < 100 ? empty(ctx, w, h, "Розгорніть графік") : render(ctx, w, h);
    items = result.items;
    hit = result.hit;
    cursor = -1;
    canvas.setAttribute("aria-label", result.message || title);
    // Yield between batches on dense networks. Never export half a graph.
    function advance() {
      const end = performance.now() + 6;
      if (result.batches) {
        while (!result.batches.next().done) {
          if (performance.now() >= end) {
            canvas.setAttribute("aria-busy", "true");
            state.frame = requestAnimationFrame(advance);
            return;
          }
        }
      }
      state.frame = 0;
      canvas.removeAttribute("aria-busy");
      if (state.exportName !== null) {
        downloadChart(canvas, state.exportName);
        state.exportName = null;
      }
    }
    advance();
  }
  const options = { signal: cancel.signal };
  canvas.addEventListener(
    "pointermove",
    (event) => {
      const rect = canvas.getBoundingClientRect();
      const x = ((event.clientX - rect.left) * canvas.clientWidth) / rect.width;
      const y = ((event.clientY - rect.top) * canvas.clientHeight) / rect.height;
      show(hit?.(x, y), event.clientX, event.clientY);
    },
    options,
  );
  canvas.addEventListener("pointerleave", hide, options);
  canvas.addEventListener("pointercancel", hide, options);
  canvas.addEventListener("blur", hide, options);
  canvas.addEventListener(
    "keydown",
    (event) => {
      if (event.key === "Escape") hide();
      if (!items.length || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      if (event.key === "Home") cursor = 0;
      else if (event.key === "End") cursor = items.length - 1;
      else cursor = clamp(cursor + (event.key === "ArrowRight" ? 1 : -1), 0, items.length - 1);
      const current = items[cursor];
      const rect = canvas.getBoundingClientRect();
      canvas.setAttribute("aria-label", title + ". " + current.describe());
      show(
        current,
        rect.left + (current.x * rect.width) / canvas.clientWidth,
        rect.top + (current.y * rect.height) / canvas.clientHeight,
      );
    },
    options,
  );
  chartStates.set(canvas, state);
  resize.observe(canvas);
  paint();
}

function scale(lo, hi, start, end) {
  if (lo === hi) return () => (start + end) / 2;
  return (value) => start + ((value - lo) / (hi - lo)) * (end - start);
}

function bounds(values) {
  let lo = Infinity,
    hi = -Infinity;
  for (const value of values)
    if (finite(value)) {
      lo = Math.min(lo, value);
      hi = Math.max(hi, value);
    }
  return [lo, hi];
}

function axes(ctx, w, h, top, extent, counts = false) {
  const bottom = h - 27;
  let left = 13;
  const right = w - 13;
  let y;
  if (extent) {
    let [lo, hi] = extent;
    const padding = 0.08 * (hi - lo) || Math.max(Math.abs(hi) / 10, 0.01);
    if (!counts) {
      lo -= padding;
      hi += padding;
    } else hi = Math.max(1, hi);
    const steps = clamp(Math.floor((bottom - top) / 30), 2, 6);
    const raw = (hi - lo) / steps;
    const power = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = Math.max(counts ? 1 : 0, [1, 2, 2.5, 5, 10].find((v) => v * power >= raw) * power);
    const ticks = [];
    const first = Math.ceil(lo / step);
    for (let i = 0; i <= steps + 1; i++) {
      const v = (first + i) * step;
      if (v > hi + step * 1e-10) break;
      if (!counts || Number.isInteger(v)) ticks.push(v);
    }
    y = scale(lo, hi, bottom, top);
    for (const v of ticks) left = Math.max(left, textWidth(ctx, label(v)) + 15);
    for (const v of ticks) {
      print(ctx, label(v), left - 8, y(v), MUTED, "right");
      stroke(ctx, left, y(v), right, y(v), v === 0 ? "#abbfcb" : GRID, v === 0 ? 1.3 : 1);
    }
  }
  stroke(ctx, left, bottom, right, bottom, "#cbd8e1");
  return { left, right, top, bottom, y };
}

function horizontal(ctx, frame, values, format, spacing) {
  const { left, right, bottom } = frame;
  const sorted = [...new Set(values)].sort((a, b) => a - b);
  const x = scale(sorted[0], sorted[sorted.length - 1], left, right);
  const count = clamp(Math.floor((right - left) / spacing), 2, 9);
  const indices =
    sorted.length <= count
      ? sorted.map((_, i) => i)
      : Array.from({ length: count }, (_, i) => Math.round((i * (sorted.length - 1)) / (count - 1)));
  let previousEnd = -Infinity;
  for (const i of indices) {
    const value = sorted[i],
      text = format(value),
      width = textWidth(ctx, text);
    const labelX = clamp(x(value) - width / 2, left - 4, right + 4 - width);
    if (labelX <= previousEnd + 6) continue;
    stroke(ctx, x(value), bottom, x(value), bottom + 4, "#b2c3d1");
    print(ctx, text, labelX, bottom + 15);
    previousEnd = labelX + width;
  }
  return x;
}

function timeAxis(ctx, frame, timestamps) {
  const [first, last] = bounds(timestamps);
  const intraday = first !== last && last - first < 86400000;
  return horizontal(
    ctx,
    frame,
    timestamps,
    (t) => {
      const iso = new Date(t).toISOString();
      return intraday ? iso.slice(11, 16) : iso.slice(8, 10) + "." + iso.slice(5, 7) + "." + iso.slice(2, 4);
    },
    65,
  );
}

function titleLine(ctx, w, title) {
  font(ctx, 12, 600);
  print(ctx, shorten(ctx, title, w - 24), 12, 15, INK);
  font(ctx);
}

function nearest(items, x, y, maxDist) {
  let hit,
    shortest = maxDist;
  for (const item of items) {
    const dx = item.x - x,
      dy = item.y - y;
    if (Math.abs(dx) >= shortest || Math.abs(dy) >= shortest) continue;
    const d = Math.hypot(dx, dy);
    if (d < shortest) {
      hit = item;
      shortest = d;
    }
  }
  return hit;
}

function seriesLegend(ctx, w, h, series) {
  const lines = clamp(Math.floor(h / 105), 1, 4);
  const columns = Math.min(series.length, Math.max(1, Math.floor(w / 155)));
  const cell = (w - 18) / columns;
  const limit = lines * columns;
  font(ctx, 11, 600);
  for (let i = 0; i < Math.min(series.length, limit); i++) {
    const s = series[i];
    const x = 12 + cell * (i % columns),
      y = 15 + 18 * Math.floor(i / columns);
    if (i + 1 === limit && series.length > limit) {
      print(ctx, "Ще рядів · " + (series.length - i), x, y);
      break;
    }
    const suffix = s.units ? " · " + s.units : "";
    dot(ctx, x + 4, y, 4.5, PALETTE[i % PALETTE.length]);
    const name = shorten(ctx, s.name, cell - 21 - textWidth(ctx, suffix));
    print(ctx, name + suffix, x + 14, y, INK);
  }
  font(ctx);
  let top = Math.min(Math.ceil(series.length / columns), lines) * 18 + 15;
  const signs = [...new Set(series.map((s) => s.phase_sign || s.los_sign || s.los_positive).filter(Boolean))];
  if (signs.length && h > 145) {
    print(ctx, shorten(ctx, "Знак · " + signs.join(" / "), w - 24), 12, top - 1);
    top += 16;
  }
  return top;
}

export function drawSeries(canvas, series) {
  const rows = (series || []).map((s) => ({
    ...s,
    name: String(s.name || "Часовий ряд"),
    points: (s.dates || [])
      .map((date, i) => ({
        t: Date.parse(date),
        date,
        value: s.values?.[i],
        uncertainty: s.uncertainty?.[i],
        acquisition: s.acquisition_ids?.[i],
      }))
      .sort((a, b) => a.t - b.t),
  }));
  const dates = [],
    values = [];
  for (const s of rows)
    for (const p of s.points) {
      dates.push(p.t);
      if (!finite(p.value)) continue;
      values.push(p.value);
      if (finite(p.uncertainty) && p.uncertainty >= 0) {
        values.push(p.value - p.uncertainty, p.value + p.uncertainty);
      }
    }
  const title =
    "Часовий ряд · " +
    rows.map((s) => [s.name, s.units, s.phase_sign].filter(Boolean).join(", ")).join(" / ");
  present(canvas, title, (ctx, w, h) => {
    if (!values.length) return empty(ctx, w, h, "Немає вимірювань для цієї точки");
    if (!dates.every(finite)) return empty(ctx, w, h, "Некоректні дати часового ряду");
    if (new Set(rows.map((s) => s.units)).size > 1)
      return empty(ctx, w, h, "Для спільної шкали потрібні однакові одиниці");
    const top = seriesLegend(ctx, w, h, rows);
    const frame = axes(ctx, w, h, top, bounds(values));
    const x = timeAxis(ctx, frame, dates);
    const y = frame.y;
    const items = [];
    rows.forEach((s, index) => {
      const color = PALETTE[index % PALETTE.length];
      let last = null;
      for (const p of s.points) {
        if (!finite(p.value)) {
          last = null;
          continue;
        }
        const px = x(p.t),
          py = y(p.value);
        const error = finite(p.uncertainty) && p.uncertainty >= 0;
        if (error) {
          const high = y(p.value + p.uncertainty),
            low = y(p.value - p.uncertainty);
          stroke(ctx, px, high, px, low, color + "88");
          stroke(ctx, px - 3, high, px + 3, high, color + "88");
          stroke(ctx, px - 3, low, px + 3, low, color + "88");
        }
        if (last) stroke(ctx, last.x, last.y, px, py, color, 1.9);
        last = { x: px, y: py };
        items.push({
          x: px,
          y: py,
          t: p.t,
          color,
          describe: () =>
            [
              p.date,
              p.acquisition,
              s.name,
              p.value + (error ? " ± " + p.uncertainty : "") + " " + (s.units || ""),
              s.phase_sign,
              s.los_sign || s.los_positive,
              s.reference_epoch && "Опорна дата · " + s.reference_epoch,
              s.reference_point && "Опора · " + s.reference_point,
            ]
              .filter(Boolean)
              .join("\n"),
        });
      }
    });
    const r = clamp((frame.right - frame.left) / values.length / 3, 1.8, 3.8);
    for (const item of items) dot(ctx, item.x, item.y, r, item.color);
    items.sort((a, b) => a.t - b.t);
    return { items, hit: (px, py) => nearest(items, px, py, 20) };
  });
}

export function drawHistogram(canvas, histogram, units) {
  const { edges = [], counts = [], sampled } = histogram || {};
  const title = ["Гістограма", units, sampled ? "вибірка" : null].filter(Boolean).join(" · ");
  present(canvas, title, (ctx, w, h) => {
    if (!counts.length || edges.length !== counts.length + 1 || !counts.some((n) => n > 0))
      return empty(ctx, w, h, "Немає дійсних відліків для гістограми");
    if (
      edges.some((v, i) => !finite(v) || (i && v <= edges[i - 1])) ||
      counts.some((n) => !finite(n) || n < 0)
    )
      return empty(ctx, w, h, "Некоректна гістограма");
    titleLine(
      ctx,
      w,
      ["Кількість відліків", units ? "вісь X, " + units : null, sampled ? "вибірка" : null]
        .filter(Boolean)
        .join(" · "),
    );
    const frame = axes(ctx, w, h, 32, [0, bounds(counts)[1]], true);
    const x = horizontal(ctx, frame, edges, label, 55);
    const items = counts.map((n, i) => {
      const start = x(edges[i]),
        end = x(edges[i + 1]),
        top = frame.y(n);
      if (n) {
        ctx.fillStyle = "#13877f";
        ctx.fillRect(start, top, end - start - (end - start > 3 ? 1 : 0), frame.bottom - top);
      }
      return {
        x: (start + end) / 2,
        y: top,
        start,
        end,
        describe: () =>
          `[${edges[i]}, ${edges[i + 1]}${i === counts.length - 1 ? "]" : ")"} ${units || ""}\nВідліків · ${n}`,
      };
    });
    return {
      items,
      hit: (px, py) =>
        py >= frame.top && py <= frame.bottom && items.find((b) => b.start <= px && px < b.end),
    };
  });
}

function edgeDescription(edge, start, end, data) {
  const text = [`${start.id} → ${end.id}`, `${start.date} → ${end.date}`];
  if (finite(edge.temporal_days)) text.push(`Часова база · ${edge.temporal_days} діб`);
  if (finite(edge.perpendicular_m)) text.push(`B⊥ · ${edge.perpendicular_m} м`);
  if (finite(edge.closure)) {
    const units = edge.closure_units || data.closure_units || data.units || "";
    text.push(`Нев’язка замикання · ${edge.closure} ${units}`);
  }
  for (const [name, metric] of Object.entries(edge.metrics || {})) {
    if (finite(metric.value)) text.push(name + " · " + metric.value + " " + metric.units);
  }
  return text.join("\n");
}

function distanceToLink(segment, px, py) {
  const { a, b, rise } = segment;
  const dx = b.x - a.x,
    dy = b.y - a.y;
  // On a topology-only arc, X is linear in t. Straight links use orthogonal projection.
  const t = rise && dx ? (px - a.x) / dx : ((px - a.x) * dx + (py - a.y) * dy) / (dx * dx + dy * dy || 1);
  if (t < 0 || t > 1) return Infinity;
  return Math.hypot(px - a.x - dx * t, py - a.y - dy * t + 4 * rise * t * (1 - t));
}

export function drawNetwork(canvas, data) {
  const nodes = data?.nodes || [],
    edges = data?.edges || [];
  const timed = nodes.map((n) => ({ ...n, t: Date.parse(n.date) })).sort((a, b) => a.t - b.t);
  const quantitative = timed.every((n) => finite(n.baseline_m));
  const title = quantitative ? "Перпендикулярна база B⊥, м" : "Зв’язки дат · без шкали B⊥";
  const summary = `${title}     Знімки · ${nodes.length}     Пари · ${edges.length}`;
  present(canvas, summary, (ctx, w, h) => {
    if (!timed.length) return empty(ctx, w, h, "Немає знімків у графі");
    if (timed.some((n) => !finite(n.t))) return empty(ctx, w, h, "Некоректні дати знімків");
    titleLine(ctx, w, summary);
    const frame = axes(ctx, w, h, 36, quantitative ? bounds(timed.map((n) => n.baseline_m)) : null);
    const x = timeAxis(
      ctx,
      frame,
      timed.map((n) => n.t),
    );
    const height = frame.bottom - frame.top;
    const items = timed.map((n) => ({
      node: n,
      x: x(n.t),
      y: quantitative ? frame.y(n.baseline_m) : frame.bottom - 14,
      describe: () =>
        [n.id, n.date, finite(n.baseline_m) ? `B⊥ · ${n.baseline_m} м` : ""].filter(Boolean).join("\n"),
    }));
    const lookup = new Map(items.map((p) => [p.node.id, p]));
    if (
      lookup.size !== nodes.length ||
      edges.some((edge) => !lookup.has(edge.source) || !lookup.has(edge.target))
    ) {
      return empty(ctx, w, h, "Неузгоджені ідентифікатори знімків і пар");
    }
    const links = [];
    function* batches() {
      ctx.strokeStyle = edges.length <= 100 ? "#83a6bc" : "#83a6bc77";
      ctx.lineWidth = edges.length <= 100 ? 1.5 : 1;
      for (const edge of edges) {
        const a = lookup.get(edge.source),
          b = lookup.get(edge.target);
        const span = Math.abs(b.x - a.x) / (frame.right - frame.left);
        const rise = quantitative ? 0 : (height - 15) * Math.sqrt(span);
        const cx = (a.x + b.x) / 2,
          cy = (a.y + b.y) / 2;
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        if (rise) ctx.quadraticCurveTo(cx, cy - rise * 2, b.x, b.y);
        else ctx.lineTo(b.x, b.y);
        ctx.stroke();
        const link = {
          a,
          b,
          rise,
          x: cx,
          y: cy - rise,
          describe: () => edgeDescription(edge, a.node, b.node, data),
        };
        links.push(link);
        all.push(link);
        if (links.length % 200 === 0) yield;
      }
      for (let i = 0; i < items.length; i++) {
        dot(ctx, items[i].x, items[i].y, radius, PALETTE[0]);
        if (i % 512 === 511) yield;
      }
    }
    const all = items.slice();
    const radius = clamp((frame.right - frame.left) / nodes.length / 3, 2.5, 5);
    return {
      items: all,
      batches: batches(),
      hit(px, py) {
        const node = nearest(items, px, py, radius + 4);
        if (node) return node;
        let best = 6,
          hit;
        for (const link of links) {
          const d = distanceToLink(link, px, py);
          if (d < best) {
            best = d;
            hit = link;
          }
        }
        return hit;
      },
    };
  });
}

function saveBlob(blob, filename, extension) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const name = String(filename || "sarvex").replace(/[\\/:*?"<>|\u0000-\u001f]/g, "_");
  link.download = name.toLowerCase().endsWith(extension) ? name : name + extension;
  link.href = url;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 15000);
}

export function downloadChart(canvas, filename) {
  const state = chartStates.get(canvas);
  if (state?.frame) {
    state.exportName = filename || "sarvex";
    return;
  }
  canvas.toBlob((blob) => {
    if (blob) saveBlob(blob, filename, ".png");
  }, "image/png");
}

function csvCell(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return finite(value) ? String(value) : "";
  // Protect textual IDs and labels against spreadsheet formulas. Preserve signed numbers.
  const text = String(value);
  const safe = /^[\s\u0000-\u001f\u200b-\u200f]*[=+@\-＝＋＠－]|^[\t\r\n]/u.test(text) ? "'" + text : text;
  return '"' + safe.replaceAll('"', '""') + '"';
}

export function downloadCSV(rows, filename) {
  const lines = rows.map((row) => row.map(csvCell).join(","));
  saveBlob(
    new Blob(["\ufeff", lines.join("\r\n"), "\r\n"], { type: "text/csv;charset=utf-8" }),
    filename,
    ".csv",
  );
}

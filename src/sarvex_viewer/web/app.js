import { Viewport } from "./viewport.js";
import { drawSeries, drawNetwork, drawHistogram, clearChart, downloadChart, downloadCSV } from "./charts.js";
import { stageButton } from "./stage-button.js";

const base = new URL("../", import.meta.url).pathname.slice(0, -1);
const $ = (id) => document.getElementById(id);
const show = (id, flag = true) => {
  $(id).hidden = !flag;
};
const text = (id, value) => {
  $(id).textContent = value ?? "";
};
const fmt = (n) => (Number.isFinite(n) ? String(+n.toPrecision(7)) : "NoData");
const statusNames = {
  available: "Доступно",
  creating: "Створюється",
  waiting: "Очікує даних",
  error: "Помилка",
};
const classes = {
  candidate: ["Кандидат", "#f5bd42"],
  selected: ["Відібрано", "#29d6b1"],
  rejected: ["Відхилено", "#f16d65"],
  reference: ["Опорна", "#60a5fa"],
};
const metricNames = {
  temporal_coherence: "Часова когерентність",
  los_velocity: "Швидкість LOS",
  velocity_los: "Швидкість LOS",
  residual_height: "Залишкова висота",
  height_uncertainty: "Невизначеність висоти",
  amplitude_stability: "Стабільність амплітуди",
  model_residual: "Залишок моделі",
  aps: "APS",
};
const metricName = (k) => (Object.hasOwn(metricNames, k) ? metricNames[k] : k);
const title = (p) => p.title || p.product_type;
const dateTitle = (p) =>
  (Array.isArray(p.metadata.pair) ? p.metadata.pair.map((f) => f?.date).join(" → ") : null) ||
  p.metadata.date ||
  p.product_id;
const isReady = (p) => p?.availability === "available";
const urlParams = () => new URLSearchParams(location.search);
let job = urlParams().get("job") || "",
  stage = urlParams().get("stage") || "",
  key = urlParams().get("product") || "";
let manifest = null,
  etag = "",
  current = null,
  secondary = null,
  left = null,
  right = null,
  network = null,
  selected = null,
  point = null;
let band = 1,
  compare = "",
  series = [],
  displayed = [],
  metric = "status",
  loadToken = 0,
  pointToken = 0,
  request = null,
  pointRequest = null;
let refreshBusy = false,
  jobGeneration = 0,
  maxPreview = 1200;
const viewport = new Viewport($("map"), pick, (factor) => text("zoom", Math.round(factor * 100) + "%"));
const byId = (id) => manifest?.products.find((p) => p.product_id === id);
const stageProducts = () => manifest?.products.filter((p) => p.stage_id === stage) || [];
const prefix = (p) =>
  base + "/api/jobs/" + encodeURIComponent(p.job_id) + "/products/" + encodeURIComponent(p.product_id);
const selectedStage = () => manifest?.stages.find((s) => s.stage_id === stage);
function el(tag, cls, content) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (content != null) node.textContent = content;
  return node;
}
function rows(id, items) {
  const fields = items
    .filter(([, v]) => v != null && v !== "")
    .map(([k, v]) => {
      const row = el("div", "infoRow");
      row.append(el("span", null, k), el("strong", null, v));
      return row;
    });
  $(id).replaceChildren(...fields);
}
function options(id, items, value) {
  const selector = $(id);
  const before = selector.value;
  selector.replaceChildren(...items.map(([v, label]) => new Option(label, v)));
  selector.value = String(value ?? before);
  if (selector.selectedIndex < 0 && items.length) selector.selectedIndex = 0;
}
function writeURL(push = false) {
  const url = new URL(location.href);
  for (const [k, v] of Object.entries({ job, stage, product: key })) {
    if (v) url.searchParams.set(k, v);
    else url.searchParams.delete(k);
  }
  if (location.href !== url.href) history[push ? "pushState" : "replaceState"]({}, "", url);
}
async function api(url, signal, headers = {}) {
  const r = await fetch(url, { signal, headers, cache: "no-store" });
  if (r.status === 304) return null;
  if (!r.ok) {
    const detail = (await r.json().catch(() => ({}))).detail;
    throw Error(typeof detail === "string" ? detail : "Помилка читання даних (" + r.status + ")");
  }
  return { value: await r.json(), tag: r.headers.get("ETag") };
}
async function productAPI(p, action, params = {}, signal = request?.signal) {
  const q = new URLSearchParams({ rev: p.revision, ...params });
  return (await api(prefix(p) + "/" + action + "?" + q, signal)).value;
}
function tiles() {
  const items = manifest.products;
  text("summary", "Доступно продуктів: " + items.filter(isReady).length + " / " + items.length);
  $("tiles").replaceChildren(
    ...manifest.stages.map((s, i) => {
      const products = items.filter((p) => p.stage_id === s.stage_id);
      const available = products.filter(isReady).length;
      const state =
        ["creating", "error", "waiting", "available"].find((x) =>
          products.some((p) => p.availability === x),
        ) || "waiting";
      const tile = el("article", "tile");
      const head = el("div", "row");
      head.append(
        el("span", "overline", String(i + 1).padStart(2, "0") + " · " + s.family),
        el("span", "status " + state, statusNames[state]),
      );
      const bar = el("div", "track");
      for (const status of Object.keys(statusNames)) {
        const n = products.filter((p) => p.availability === status).length;
        if (!n) continue;
        const part = el("span", status);
        part.style.flexGrow = n;
        bar.append(part);
      }
      tile.append(
        head,
        el("h2", "", s.title),
        bar,
        el(
          "div",
          "subtle",
          products.length
            ? "Доступно " + available + " з " + products.length + " продуктів"
            : "Воркер ще не оголосив продуктів",
        ),
        stageButton({ jobId: job, stageId: s.stage_id, openView: () => openStage(s.stage_id, "", true) }),
      );
      return tile;
    }),
  );
}
function stopLoading() {
  loadToken++;
  pointToken++;
  request?.abort();
  pointRequest?.abort();
}
function overview(push = false) {
  stopLoading();
  stage = key = compare = "";
  current = null;
  secondary = null;
  left = right = network = point = selected = null;
  series = displayed = [];
  viewport.clear();
  clearCharts();
  show("viewer", false);
  show("overview");
  writeURL(push);
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  $("viewer").classList.remove("expanded");
  if (manifest) tiles();
}
function openStage(id, product = "", push = false) {
  stage = id;
  key = product;
  compare = "";
  band = 1;
  metric = "status";
  current = null;
  secondary = null;
  show("overview", false);
  show("viewer");
  updateStage(push);
}
function aligned(a, b) {
  const x = a.geometry,
    y = b.geometry;
  return (
    a.metadata.grid_id === b.metadata.grid_id &&
    x.width === y.width &&
    x.height === y.height &&
    x.crs === y.crs &&
    JSON.stringify(x.transform) === JSON.stringify(y.transform) &&
    x.area_or_point === y.area_or_point
  );
}
function compatible(p, q) {
  return (
    p !== q &&
    p.product_id !== q.product_id &&
    isReady(p) &&
    isReady(q) &&
    p.kind === "raster" &&
    q.kind === "raster" &&
    aligned(p, q) &&
    p.units === q.units &&
    ["phase_sign", "los_positive", "reference_epoch", "reference_point", "vertical_reference"].every(
      (k) => p.metadata[k] === q.metadata[k],
    ) &&
    p.geometry.signal_count === q.geometry.signal_count &&
    JSON.stringify(p.metadata.dates) === JSON.stringify(q.metadata.dates)
  );
}
function updateStage(push = false) {
  const s = selectedStage(),
    list = stageProducts();
  text("stageTitle", s?.title || stage);
  text("family", (s?.family || "SAR") + "  /  " + job);
  const p = list.find((p) => p.product_id === key) || list.find(isReady) || list[0];
  show("filters", !!p);
  $("metaBtn").disabled = !p;
  if (!p) {
    stopLoading();
    current = null;
    message("Очікуємо на публікацію продуктів цього етапу.");
    text("state", statusNames.waiting);
    $("state").className = "status waiting";
    writeURL(push);
    return;
  }
  key = p.product_id;
  const groups = new Map();
  for (const item of list) {
    const known = groups.get(item.product_type);
    if (!known || (!isReady(known) && isReady(item))) groups.set(item.product_type, item);
  }
  options(
    "layer",
    [...groups].map(([name, v]) => [
      name,
      title(v) + (isReady(v) ? "" : " · " + statusNames[v.availability]),
    ]),
    p.product_type,
  );
  const versions = list.filter((q) => q.product_type === p.product_type);
  text("dateLabel", p.metadata.pair ? "Пара знімків" : p.metadata.date ? "Дата" : "Продукт");
  show("dateBox", versions.length > 1 || p.metadata.pair || p.metadata.date);
  const repeated = new Map();
  for (const q of versions) repeated.set(dateTitle(q), (repeated.get(dateTitle(q)) || 0) + 1);
  options(
    "date",
    versions.map((q) => [
      q.product_id,
      dateTitle(q) +
        (repeated.get(dateTitle(q)) > 1 ? " · " + q.product_id : "") +
        (isReady(q) ? "" : " · " + statusNames[q.availability]),
    ]),
    key,
  );
  const n = p.geometry.signal_count || 1;
  show("bandBox", p.kind === "raster" && n > 1);
  if (band > n) band = 1;
  text("bandLabel", p.metadata.dates ? "Дата" : "Канал");
  options(
    "band",
    Array.from({ length: n }, (_, i) => [
      i + 1,
      p.metadata.dates?.[i] || p.metadata.band_names?.[i] || "Канал " + (i + 1),
    ]),
    band,
  );
  const candidates = manifest.products.filter((q) => compatible(p, q));
  if (!candidates.some((q) => q.product_id === compare)) compare = "";
  show("compareBox", candidates.length > 0);
  options(
    "compare",
    [["", "Без порівняння"], ...candidates.map((q) => [q.product_id, title(q) + " · " + dateTitle(q)])],
    compare,
  );
  const second = byId(compare);
  const changed =
    !current ||
    current.product_id !== key ||
    current.revision !== p.revision ||
    current.availability !== p.availability ||
    secondary?.product_id !== second?.product_id ||
    secondary?.revision !== second?.revision;
  const preserve = current && aligned(current, p) && current.metadata.grid_id && current.kind === p.kind;
  current = p;
  secondary = second;
  $("state").className = "status " + p.availability;
  text("state", statusNames[p.availability]);
  writeURL(push);
  if (changed) load(Boolean(preserve));
}
async function refresh() {
  if (refreshBusy) return;
  refreshBusy = true;
  const version = jobGeneration;
  try {
    const { value: catalog } = await api(base + "/api/jobs", AbortSignal.timeout(10000));
    if (version !== jobGeneration) return;
    maxPreview = catalog.max_preview;
    if (!job) job = catalog.jobs[0] || "";
    if (catalog.jobs.join("|") !== Array.from($("job").options, (x) => x.value).join("|")) {
      options(
        "job",
        catalog.jobs.map((j) => [j, j]),
        job,
      );
      if (job && !catalog.jobs.includes(job)) $("job").selectedIndex = -1;
    }
    if (job && !catalog.jobs.includes(job)) throw Error("Завдання ще не зареєстровано. Очікуємо на воркер.");
    show("noJobs", !job);
    if (job) {
      const result = await api(
        base + "/api/jobs/" + encodeURIComponent(job) + "/products",
        AbortSignal.timeout(15000),
        etag ? { "If-None-Match": etag } : {},
      );
      if (version !== jobGeneration) return;
      if (result) {
        manifest = result.value;
        etag = result.tag;
        if (stage) {
          show("overview", false);
          show("viewer");
          updateStage();
        } else overview();
      }
    }
    text("live", "Автооновлення");
    $("live").classList.remove("off");
    show("offline", false);
  } catch (err) {
    if (version === jobGeneration) {
      text("live", "Немає зв’язку");
      $("live").classList.add("off");
      show("offline");
      text("offline", err.message + " Повторюємо запит автоматично.");
    }
  } finally {
    refreshBusy = false;
  }
}
function message(msg) {
  show("results", false);
  show("networkPanel", false);
  text("message", msg);
  show("message");
  text("credit", "");
}
function clearCharts() {
  for (const id of ["hist", "trend", "network"]) clearChart($(id));
}
function legendScale(host, lo, hi, unit, ramp, name) {
  const row = el("div", "scale");
  if (name) row.append(el("b", null, name));
  const line = el("i");
  line.style.background = "linear-gradient(to right," + ramp.join(",") + ")";
  row.append(el("span", null, fmt(lo)), line, el("span", null, fmt(hi) + " " + unit));
  host.append(row);
}
function categories(host, items) {
  const list = el("div", "classes");
  for (const [label, color] of items) {
    const tag = el("span"),
      dot = el("i");
    dot.style.backgroundColor = color;
    tag.append(dot, document.createTextNode(label));
    list.append(tag);
  }
  host.append(list);
}
function paintLegend() {
  const host = $("legend");
  host.replaceChildren();
  if (left.overlay) {
    if (metric === "status") categories(host, Object.values(classes));
    else legendScale(host, ...left.range, left.metricUnit, left.ramp, metricName(metric));
  }
  for (const [i, layer] of [left, right].entries()) {
    if (!layer) continue;
    const d = layer.info;
    if (d.categories)
      categories(
        host,
        d.categories.map((c) => [c.label, c.color]),
      );
    else if (d.vmin != null)
      legendScale(host, d.vmin, d.vmax, d.units, d.ramp, right ? (i ? "B" : "A") : left.overlay ? "Фон" : "");
    if (d.category_count > d.categories?.length)
      host.append(
        el("small", null, "Показано перші " + d.categories.length + " класів з " + d.category_count),
      );
  }
}
function showHistogram() {
  const d = left.info;
  const isMetric = left.overlay && metric !== "status";
  const hist = isMetric ? left.metricHistogram : d.histogram;
  const unit = isMetric ? left.metricUnit : d.units;
  drawHistogram($("hist"), hist, unit);
  text(
    "histNote",
    isMetric
      ? [metricName(metric), hist.counts.reduce((a, b) => a + b, 0) + " PS", unit].join(" · ")
      : [
          right ? "Шар A" : left.overlay ? "Фоновий растр" : null,
          d.histogram.sampled ? "Вибірка прев’ю" : "Повна роздільність",
          d.valid_pixels.toLocaleString("uk") + " дійсних пікселів",
          d.units,
        ]
          .filter(Boolean)
          .join(" · "),
  );
}
function setMetric() {
  const points = left.overlay.points;
  left.metric = metric;
  if (metric !== "status") {
    const values = points.map((p) => p.metrics[metric]).filter((m) => Number.isFinite(m?.value));
    const units = new Set(values.map((m) => m.units));
    if (units.size !== 1) {
      throw Error("Неможливо показати параметр без значень або зі змішаними одиницями.");
    }
    let lo = Infinity,
      hi = -Infinity;
    for (const m of values) {
      lo = Math.min(m.value, lo);
      hi = Math.max(m.value, hi);
    }
    left.range = [lo, hi];
    left.metricUnit = values[0].units;
    const bins = lo === hi ? 1 : Math.min(64, Math.max(2, Math.floor(Math.sqrt(values.length))));
    const counts = Array(bins).fill(0);
    if (lo === hi) {
      const gap = Math.max(0.5, Math.abs(lo) * 1e-8);
      lo -= gap;
      hi += gap;
    }
    for (const { value } of values)
      counts[Math.min(bins - 1, Math.floor(((value - lo) / (hi - lo)) * bins))]++;
    const edges = Array.from({ length: bins + 1 }, (_, i) => lo + ((hi - lo) * i) / bins);
    left.metricHistogram = { edges, counts, sampled: false };
    left.ramp = ["#4265ff", "#24d3d1", "#ffe772", "#ff7e3c", "#f34558"];
  }
}
async function fetchLayer(p, signal) {
  const source = p.kind === "points" ? byId(p.metadata.background_id) : p;
  if (!isReady(source)) throw Error("Потрібен готовий суміщений фоновий растр.");
  const [r, overlay] = await Promise.all([
    productAPI(source, "preview", { size: maxPreview, band: p.kind === "points" ? 1 : band }, signal),
    p.kind === "points" ? productAPI(p, "data", {}, signal) : null,
  ]);
  const image = new Image();
  image.src = "data:image/png;base64," + r.image_base64;
  await image.decode();
  return { image, info: r.info, title: title(p) + " · " + dateTitle(p), overlay };
}
function populateFacts(p) {
  const m = p.metadata,
    d = p.geometry;
  rows("facts", [
    ["Тип", p.product_type],
    ["Одиниці", p.units],
    ["Розмір", d.width ? d.width + " × " + d.height : null],
    ["CRS", d.width ? d.crs || "Без CRS · " + m.grid_id : p.crs],
    ["NoData", d.nodata],
    ["Знак фази", m.phase_sign],
    ["Додатний LOS", m.los_positive],
    ["Опорна точка", m.reference_point],
    ["Опорна епоха", m.reference_epoch],
    ["Висотний відлік", m.vertical_reference],
  ]);
}
function clearPoint() {
  selected = point = null;
  $("pointJson").disabled = true;
  text("pointTitle", "Вибрана точка");
  $("pointDetails").replaceChildren(
    el(
      "div",
      "subtle",
      current?.kind === "points"
        ? "Виберіть маркер PS на карті, щоб переглянути його параметри."
        : "Натисніть на карту, щоб прочитати значення з оригінального растра.",
    ),
  );
  viewport.select(null);
  setSeries([]);
}
async function load(preserve = false) {
  stopLoading();
  const token = loadToken,
    p = current,
    other = secondary;
  request = new AbortController();
  const signal = request.signal;
  const prior = preserve ? selected : null;
  show("metricBox", false);
  clearCharts();
  left = right = network = null;
  if (!preserve) viewport.clear();
  clearPoint();
  if (!isReady(p)) {
    viewport.clear();
    message(
      p.reason ||
        (p.availability === "creating"
          ? "Воркер створює продукт. Перегляд відкриється автоматично."
          : "Воркер ще не опублікував дані."),
    );
    return;
  }
  $("state").className = "status available";
  text("state", statusNames.available);
  message("Завантажуємо результат…");
  try {
    const imageKind = ["points", "raster"].includes(p.kind);
    const payload = imageKind
      ? await Promise.all([fetchLayer(p, signal), other ? fetchLayer(other, signal) : null])
      : await productAPI(p, "data", {}, signal);
    if (token !== loadToken) return;
    show("message", false);
    show("networkPanel", p.kind === "network");
    show("results", p.kind !== "network");
    show("mapPanel", imageKind);
    show("histPanel", imageKind);
    $("results").classList.toggle("lines", !imageKind);
    text(
      "credit",
      Array.from(new Set([p.metadata.provenance, other?.metadata.provenance].filter(Boolean))).join(" · "),
    );
    populateFacts(p);
    if (p.kind === "network") {
      network = payload;
      text("networkTitle", title(p));
      drawNetwork($("network"), network);
      text(
        "netNote",
        network.nodes.length +
          " знімків · " +
          network.edges.length +
          " зв’язків. Наведіть вказівник на вузол чи ребро для деталей.",
      );
      return;
    }
    if (p.kind === "series") {
      point = payload;
      show("trendPanel");
      $("pointJson").disabled = false;
      text("pointTitle", title(p));
      rows("pointDetails", metricRows(point.metrics));
      if (!Object.keys(point.metrics || {}).length)
        text("pointDetails", "Показники для цього продукту не передано.");
      setSeries(point.series);
      return;
    }
    [left, right] = payload;
    if (left.overlay) {
      const keys = new Set();
      for (const pt of left.overlay.points)
        for (const [k, v] of Object.entries(pt.metrics)) if (Number.isFinite(v.value)) keys.add(k);
      if (!keys.has(metric)) metric = "status";
      options("metric", [["status", "Статус PS"], ...Array.from(keys, (k) => [k, metricName(k)])], metric);
      show("metricBox");
      setMetric();
    }
    const d = left.info;
    text("mapName", right ? "Синхронне порівняння" : title(p));
    text(
      "mapNotes",
      [
        "Прев’ю " + d.preview_width + " × " + d.preview_height,
        left.overlay ? left.overlay.points.length + " PS · " + left.overlay.edges.length + " зв’язків" : null,
        "NoData прозоре",
        d.message,
        right ? "A ліворуч, B праворуч. Шкали наведено окремо." : null,
      ]
        .filter(Boolean)
        .join("  ·  "),
    );
    paintLegend();
    viewport.setLayers(left, right, preserve);
    showHistogram();
    show("trendPanel", p.kind === "points" || !!p.metadata.dates);
    if (
      prior &&
      (!left.overlay ||
        left.overlay.points.some(
          (x) => x.id === prior.point_id && x.col === prior.col && x.row === prior.row,
        ))
    ) {
      viewport.select(prior);
      pick(prior);
    }
  } catch (err) {
    if (token !== loadToken || signal.aborted) return;
    $("state").className = "status error";
    text("state", "Помилка");
    message(err.message);
    const retry = el("button", "outline", "Повторити");
    retry.onclick = () => load(false);
    $("message").append(el("p"), retry);
  }
}
function metricRows(metrics = {}) {
  return Object.entries(metrics).map(([k, m]) => [metricName(k), fmt(m.value) + " " + m.units]);
}
function setSeries(values) {
  series = (values || []).map((s) => ({
    ...s,
    reference_epoch: s.reference_epoch ?? current?.metadata.reference_epoch,
    reference_point: s.reference_point ?? current?.metadata.reference_point,
    los_positive: s.los_positive ?? (s.phase_sign ? undefined : current?.metadata.los_positive),
  }));
  displayed = [];
  clearChart($("trend"));
  const choices = series.map((s, i) => [String(i), s.name + " · " + s.units]);
  const byUnit = new Map();
  for (const [i, s] of series.entries()) {
    const k = JSON.stringify([s.units, s.phase_sign, s.los_positive, s.reference_epoch, s.reference_point]);
    const group = byUnit.get(k) || [];
    group.push(i);
    byUnit.set(k, group);
  }
  for (const indices of byUnit.values()) {
    if (indices.length > 1 && indices.length <= 6)
      choices.push([indices.join(","), "Разом · " + indices.map((i) => series[i].name).join(" / ")]);
  }
  options("series", choices, "0");
  show("seriesControls", choices.length > 1);
  show("trendHost", !!series.length);
  $("seriesPng").disabled = $("seriesCsv").disabled = !series.length;
  if (series.length) drawLines();
  else
    text(
      "trendNote",
      selected ? "Для цієї точки часовий ряд не передано." : "Виберіть точку на карті, щоб відкрити її ряд.",
    );
}
function drawLines() {
  displayed = $("series")
    .value.split(",")
    .map((i) => series[Number(i)])
    .filter(Boolean);
  drawSeries($("trend"), displayed);
  const s = displayed[0];
  if (s)
    text(
      "trendNote",
      [
        s.units,
        s.phase_sign,
        s.los_positive,
        s.reference_epoch,
        s.reference_point,
        displayed.some((s) => s.values.some((v) => v == null)) ? "Пропуски не інтерполюються" : null,
      ]
        .filter(Boolean)
        .join(" · "),
    );
}
async function pick(hit) {
  if (!left || !isReady(current)) return;
  selected = hit;
  point = null;
  setSeries([]);
  $("pointJson").disabled = true;
  pointRequest?.abort();
  pointRequest = new AbortController();
  const token = ++pointToken,
    signal = pointRequest.signal;
  text("pointDetails", "Читаємо оригінал…");
  const params = hit.point_id ? { point_id: hit.point_id } : { row: hit.row, col: hit.col, band };
  try {
    const [a, b] = await Promise.all([
      productAPI(current, "point", params, signal),
      secondary ? productAPI(secondary, "point", params, signal) : null,
    ]);
    if (token !== pointToken) return;
    point = { primary: a, comparison: b };
    text("pointTitle", a.id ? "PS · " + a.id : "Вибраний піксель");
    const fields = [["Стовпець, рядок", a.col + ", " + a.row]];
    if (a.id) fields.unshift(["Статус", classes[a.status][0]]);
    else {
      fields.unshift([b ? "A" : "Значення", fmt(a.value) + " " + a.units]);
      if (b) fields.splice(1, 0, ["B", fmt(b.value) + " " + b.units]);
    }
    if (current.geometry.crs) {
      const [u, v, w, q, r, t] = current.geometry.transform;
      const x = u * (a.col + 0.5) + v * (a.row + 0.5) + w,
        y = q * (a.col + 0.5) + r * (a.row + 0.5) + t;
      fields.push(["X, Y", Number(x.toFixed(8)) + ", " + Number(y.toFixed(8))]);
    }
    rows("pointDetails", [...fields, ...metricRows(a.metrics)]);
    $("pointJson").disabled = false;
    const lines = b
      ? [
          ...a.series.map((s) => ({ ...s, name: "A · " + s.name })),
          ...b.series.map((s) => ({ ...s, name: "B · " + s.name })),
        ]
      : a.series;
    setSeries(lines);
  } catch (err) {
    if (token === pointToken && !signal.aborted) text("pointDetails", err.message);
  }
}
function saveJson(value, name) {
  const a = el("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
  a.download = name + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function metadata() {
  return {
    primary: current,
    comparison: secondary || null,
    background: current.kind === "points" ? byId(current.metadata.background_id) : null,
    band,
    metric: current.kind === "points" ? metric : null,
  };
}
$("back").onclick = () => overview(true);
$("job").onchange = () => {
  job = $("job").value;
  jobGeneration++;
  manifest = null;
  etag = "";
  $("tiles").replaceChildren();
  overview(true);
  refresh();
};
$("layer").onchange = () => {
  const list = stageProducts().filter((p) => p.product_type === $("layer").value);
  key = (list.find((p) => isReady(p) && dateTitle(p) === dateTitle(current)) || list.find(isReady) || list[0])
    .product_id;
  band = 1;
  compare = "";
  metric = "status";
  updateStage();
};
$("date").onchange = () => {
  key = $("date").value;
  band = 1;
  compare = "";
  updateStage();
};
$("band").onchange = () => {
  band = Number($("band").value);
  load(true);
};
$("compare").onchange = () => {
  compare = $("compare").value;
  updateStage();
};
$("metric").onchange = () => {
  metric = $("metric").value;
  try {
    setMetric();
    paintLegend();
    showHistogram();
    viewport.setLayers(left, null, true);
  } catch (err) {
    text("mapNotes", err.message);
    metric = "status";
    $("metric").value = metric;
    setMetric();
    paintLegend();
    showHistogram();
    viewport.setLayers(left, null, true);
  }
};
$("minus").onclick = () => viewport.zoomBy(1 / 1.5);
$("plus").onclick = () => viewport.zoomBy(1.5);
$("fit").onclick = () => viewport.fit();
$("series").onchange = drawLines;
$("metaBtn").onclick = () => {
  text("metaText", JSON.stringify(metadata(), null, 2));
  $("meta").showModal();
};
$("closeMeta").onclick = () => $("meta").close();
$("metaSave").onclick = () => saveJson(JSON.parse($("metaText").textContent), key + "-metadata");
$("pointJson").onclick = () => saveJson({ ...metadata(), selection: point }, key + "-point");
$("mapSave").onclick = () => downloadChart($("map"), key + "-preview");
$("seriesPng").onclick = () => downloadChart($("trend"), key + "-series");
$("seriesCsv").onclick = () =>
  downloadCSV(
    [
      [
        "product_id",
        "point_id",
        "col",
        "row",
        "name",
        "date",
        "acquisition_id",
        "value",
        "units",
        "uncertainty",
        "phase_sign",
        "los_positive",
        "reference_point",
        "reference_epoch",
      ],
      ...displayed.flatMap((s) =>
        s.dates.map((date, i) => {
          const p = secondary && s.name.startsWith("B · ") ? secondary : current;
          return [
            p.product_id,
            selected?.point_id,
            selected?.col,
            selected?.row,
            s.name,
            date,
            s.acquisition_ids?.[i],
            s.values[i],
            s.units,
            s.uncertainty?.[i],
            s.phase_sign,
            s.los_positive,
            s.reference_point || p.metadata.reference_point,
            s.reference_epoch || p.metadata.reference_epoch,
          ];
        }),
      ),
    ],
    key + "-series",
  );
$("histPng").onclick = () => downloadChart($("hist"), key + "-histogram");
$("histCsv").onclick = () => {
  const ps = left.overlay && metric !== "status";
  const { edges, counts, sampled } = ps ? left.metricHistogram : left.info.histogram;
  downloadCSV(
    [
      ["product_id", "band", "metric", "lower", "upper", "count", "units", "sampled"],
      ...counts.map((n, i) => [
        left.overlay && !ps ? current.metadata.background_id : key,
        ps ? null : band,
        ps ? metric : null,
        edges[i],
        edges[i + 1],
        n,
        ps ? left.metricUnit : left.info.units,
        sampled,
      ]),
    ],
    key + "-histogram",
  );
};
$("netPng").onclick = () => downloadChart($("network"), key + "-network");
$("netCsv").onclick = () => {
  const nodes = new Map(network.nodes.map((n) => [n.id, n]));
  downloadCSV(
    [
      [
        "source",
        "target",
        "date_a",
        "date_b",
        "temporal_days",
        "perpendicular_m",
        "closure",
        "closure_units",
      ],
      ...network.edges.map((e) => [
        e.source,
        e.target,
        nodes.get(e.source).date,
        nodes.get(e.target).date,
        e.temporal_days,
        e.perpendicular_m,
        e.closure,
        e.closure_units,
      ]),
    ],
    key + "-network",
  );
};
$("netJson").onclick = () => saveJson({ ...metadata(), network }, key + "-network");
$("full").onclick = async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else if ($("viewer").classList.contains("expanded")) $("viewer").classList.remove("expanded");
  else
    try {
      await $("viewer").requestFullscreen();
    } catch {
      $("viewer").classList.add("expanded");
    }
};
addEventListener("keydown", (e) => {
  if (e.key === "Escape") $("viewer").classList.remove("expanded");
});
addEventListener("popstate", () => {
  const q = urlParams();
  jobGeneration++;
  job = q.get("job") || "";
  stage = q.get("stage") || "";
  key = q.get("product") || "";
  stopLoading();
  current = null;
  manifest = null;
  etag = "";
  compare = "";
  band = 1;
  metric = "status";
  $("job").value = job;
  refresh();
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 1400);

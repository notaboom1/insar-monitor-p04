"use strict";
const byId = id => document.getElementById(id);
let discovery = null;
let subsetPlan = null;
let searchGeneration = 0;
function message(text, error = false) { byId("message").textContent = text; byId("message").classList.toggle("error", error); }
function make(tag, text, className) { const el = document.createElement(tag); if (text !== undefined) el.textContent = text; if (className) el.className = className; return el; }
function polygons(value) {
  if (value.type === "Feature") return polygons(value.geometry);
  if (value.type === "FeatureCollection") return value.features.flatMap(polygons);
  if (value.type === "Polygon") return [value.coordinates];
  if (value.type === "MultiPolygon") return value.coordinates;
  throw new Error("AOI має бути Polygon, MultiPolygon або FeatureCollection.");
}
function preview() {
  const rings = polygons(JSON.parse(byId("aoi").value));
  const points = rings.flat(2);
  if (!points.length || points.length > 20000 || points.some(p => p.length !== 2 || !p.every(Number.isFinite))) throw new Error("Некоректні координати AOI.");
  const xs = points.map(p => p[0]), ys = points.map(p => p[1]);
  const left = Math.min(...xs), right = Math.max(...xs), bottom = Math.min(...ys), top = Math.max(...ys);
  const width = right-left, height = top-bottom;
  if (!(width > 0 && height > 0)) throw new Error("AOI має мати ненульову площу.");
  const k = Math.min(640/width, 170/height);
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", rings.flatMap(p => p.map(r => r.map((point, i) => `${i ? "L" : "M"}${30+(point[0]-left)*k},${195-(point[1]-bottom)*k}`).join(" ")+" Z")).join(" "));
  byId("preview").replaceChildren(path);
}
function save(value, name) { const blob = new Blob([JSON.stringify(value, null, 2)], {type:"application/json"}); const url=URL.createObjectURL(blob); const a=make("a"); a.href=url;a.download=name;a.click();setTimeout(() => URL.revokeObjectURL(url), 1000); }
async function post(path, body) {
  const response = await fetch(path, {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  const result=await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail));
  return result;
}
window.sarvexPlaceSearch=query=>post("/v1/geo/search",{query});
byId("use-bbox").addEventListener("click", () => { try {
  const [w,s,e,n] = ["west","south","east","north"].map(id => Number(byId(id).value));
  if (![w,s,e,n].every(Number.isFinite) || w >= e || s >= n) throw new Error("Перевір межі прямокутника.");
  byId("map-points").value="";byId("aoi").value=JSON.stringify({type:"Polygon",coordinates:[[[w,s],[e,s],[e,n],[w,n],[w,s]]]},null,2); preview();window.sarvexMetaMapSetAOI?.(JSON.parse(byId("aoi").value));
} catch(error) {message(error.message,true);} });
byId("preview-button").addEventListener("click", () => {try {preview();}catch(error){message(error.message,true);}});
byId("geojson-file").addEventListener("change", async event => { try {
  const file=event.target.files[0];if(!file)return;if(file.size>1000000)throw new Error("GeoJSON перевищує 1 MB. Спрости AOI.");
  byId("map-points").value="";byId("aoi").value=await file.text();preview();window.sarvexMetaMapSetAOI?.(JSON.parse(byId("aoi").value));
} catch(error){message(error.message,true);} });
byId("aoi").addEventListener("input",()=>{if(byId("aoi").value.trim())byId("map-points").value="";});
function render(result) {
  byId("results").hidden=false;
  window.sarvexMetaMapSetProducts?.(result.products);
  byId("summary").textContent=`Сцен: ${result.products.length}. Статус: ${result.selection_status}. Відсутні напрями: ${result.missing_directions.join(", ") || "немає"}.`;
  const stacks=byId("stacks");stacks.replaceChildren();
  result.stacks.forEach(s => {const el=make("div",undefined,`stack${s.selected ? " selected" : ""}`);
    el.append(make("strong",`${s.selected ? "Обрано: " : "Кандидат: "}${s.direction} / Relative orbit ${s.relative_orbit}`));
    el.append(make("p",`Повних acquisitions: ${s.complete_acquisition_count} із ${s.acquisition_count}. Максимальний проміжок: ${s.max_gap_days === null ? "невідомий" : s.max_gap_days.toFixed(2)+" днів"}.`));
    el.append(make("p",s.selected ? s.selection_reason : s.rejection_reasons.join("; ")));stacks.append(el);});
  const tbody=byId("scenes");tbody.replaceChildren();
  result.products.forEach(p => {const tr=make("tr");
    [p.acquired_at,p.platform,p.direction,p.relative_orbit,`${p.available_polarizations.join(" + ")} → ${p.polarization}`,p.product_type,
     p.target_coverage_fraction === null ? "невідоме" : (p.target_coverage_fraction*100).toFixed(2)+"%",p.availability].forEach(value=>tr.append(make("td",String(value))));
    const cell=make("td"),details=make("details");details.append(make("summary","GeoJSON"),make("pre",JSON.stringify(p.footprint,null,2)));cell.append(details);tr.append(cell);tbody.append(tr);});
  byId("warnings").textContent=JSON.stringify({warnings:result.warnings,rejected:result.rejected,provenance:result.provenance},null,2);
  byId("subset").disabled=!Object.keys(result.selected_stacks).length;
}
byId("search-form").addEventListener("submit", async event => {
  event.preventDefault();const generation=++searchGeneration;discovery=null;subsetPlan=null;byId("results").hidden=true;byId("subset-result").hidden=true;byId("search-button").disabled=true;
  try {let area;const rawPoints=byId("map-points").value.trim();if(rawPoints){const points=rawPoints.split(/\r?\n/).filter(line=>line.trim()).map((line,index)=>{const pair=line.trim().split(/[;,\s]+/).map(Number);if(pair.length!==2||!pair.every(Number.isFinite))throw new Error(`Контрольна точка ${index+1}: потрібні longitude,latitude.`);return pair;});if(!points.length)throw new Error("Додайте принаймні одну контрольну точку.");area={control_points:points,control_point_buffer_m:Number(byId("buffer").value),reference_buffer_m:0};}else{preview();area={aoi:JSON.parse(byId("aoi").value),reference_buffer_m:Number(byId("buffer").value)};}const platforms=[...document.querySelectorAll(".catalogue-platform:checked")].map(item=>item.value),subswaths=[...document.querySelectorAll(".catalogue-subswath:checked")].map(item=>item.value);if(!platforms.length)throw new Error("Оберіть хоча б один супутник Sentinel-1.");if(!subswaths.length)throw new Error("Оберіть хоча б одну підсмугу IW.");window.sarvexMetaMapSetProducts?.([]);message("Виконується запит metadata до ASF. Завантаження SLC не запускається.");
    const query={...area,start:byId("start").value,end:byId("end").value,platforms,subswaths,polarization:byId("polarization").value,orbit_direction:byId("direction").value};if(byId("relative-orbit").value.trim())query.relative_orbit=Number(byId("relative-orbit").value);
    const result=await post("/v1/catalogue/search",query);
    if(generation!==searchGeneration)return;discovery=result;render(discovery);message(`Пошук завершено. ${discovery.selection_status}. Доступність самих файлів не перевірена.`);
  }catch(error){if(generation===searchGeneration)message(`Пошук не виконано: ${error.message}. Підставні сцени не використовуються.`,true);}
  finally{if(generation===searchGeneration)byId("search-button").disabled=false;}
});
byId("subset").addEventListener("click",async()=>{if(!discovery)return;const generation=searchGeneration,source=discovery;byId("subset").disabled=true;try{
  message("Пошук metadata bursts для обраних стеків. SLC-пікселі не завантажуються.");const result=await post("/v1/subsets/prepare",source);if(generation!==searchGeneration||source!==discovery)return;subsetPlan=result;
  byId("subset-result").hidden=false;byId("plan").textContent=JSON.stringify(subsetPlan,null,2);message(`Subset: ${subsetPlan.subset_status}. Це план, не оброблений SLC.`,subsetPlan.subset_status==="BLOCKED");
}catch(error){if(generation===searchGeneration)message(error.message,true);}finally{if(generation===searchGeneration)byId("subset").disabled=false;}});
byId("export").addEventListener("click",()=>{if(discovery)save(discovery,"sentinel1-discovery.json");});
byId("export-plan").addEventListener("click",()=>{if(subsetPlan)save(subsetPlan,"sentinel1-subset-plan.json");});

let activePSRun = null;
let psPollGeneration = 0;
const psStatus = (text, error = false) => { byId("ps-status").textContent = text; byId("ps-status").classList.toggle("error", error); };
async function getJson(path) {
  const response = await fetch(path);
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail));
  return result;
}
function psArtifact(runId, name) { return `/v1/processing/runs/${encodeURIComponent(runId)}/artifacts/${name}`; }
function addDownload(id, href, label) { const link = byId(id); link.href = href; link.textContent = label; }
function renderPSMap(points, sampled, total, runId) {
  const svg = byId("ps-map"); svg.replaceChildren();
  if (!points.length) { byId("ps-map-caption").textContent = "У результаті немає координованих точок."; return; }
  const xs = points.map(p => p.longitude_deg), ys = points.map(p => p.latitude_deg);
  let xmin = Math.min(...xs), xmax = Math.max(...xs), ymin = Math.min(...ys), ymax = Math.max(...ys);
  if (xmax === xmin) { xmin -= .0001; xmax += .0001; }
  if (ymax === ymin) { ymin -= .0001; ymax += .0001; }
  const px = x => 35 + (x - xmin) / (xmax - xmin) * 630;
  const py = y => 385 - (y - ymin) / (ymax - ymin) * 350;
  const velocities = points.map(p => p.velocity_mm_year).filter(v => Number.isFinite(v));
  const absMax = Math.max(1, ...velocities.map(Math.abs));
  for (const point of points) {
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", px(point.longitude_deg)); circle.setAttribute("cy", py(point.latitude_deg));
    circle.setAttribute("r", point.fit_ok ? "3.2" : "2.6");
    if (!point.fit_ok || !Number.isFinite(point.velocity_mm_year)) circle.setAttribute("fill", "#87949c");
    else {
      const amount = Math.round(Math.min(1, Math.abs(point.velocity_mm_year) / absMax) * 210 + 35);
      circle.setAttribute("fill", point.velocity_mm_year < 0 ? `rgb(35,${amount},${amount})` : `rgb(${amount},${amount},230)`);
    }
    circle.setAttribute("class", "ps-point"); circle.setAttribute("tabindex", "0");
    circle.setAttribute("role", "button"); circle.dataset.pointId = point.point_id;
    const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
    title.textContent = `ID ${point.point_id}; LOS ${point.velocity_mm_year === null ? "недоступна" : point.velocity_mm_year.toFixed(2)+" мм/рік"}; компонент ${point.component}; опора ${point.reference_point_id}`;
    circle.append(title);
    const select = () => loadPSSeries(runId, point);
    circle.addEventListener("click", select); circle.addEventListener("keydown", event => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); select(); } });
    svg.append(circle);
  }
  byId("ps-map-caption").textContent = `${points.length} із ${total} точок${sampled ? " (рівномірна вибірка для перегляду)" : ""}. Колір показує LOS швидкість: від'ємна синім, додатна червоним; сірий означає недоступну оцінку.`;
}
function renderPSSeries(payload) {
  const svg = byId("ps-series"); svg.replaceChildren();
  const data = payload.displacement_mm.map((value, i) => ({value, date: payload.dates[i]}));
  const good = data.filter(item => Number.isFinite(item.value));
  if (good.length < 2) { byId("ps-point-info").textContent = `Точка ${payload.point_id}: немає щонайменше двох підтриманих LOS вимірювань.`; return; }
  const values = good.map(item => item.value); let min = Math.min(...values), max = Math.max(...values);
  if (max === min) { min -= 1; max += 1; }
  const px = i => 48 + i / Math.max(1, data.length - 1) * 620;
  const py = value => 250 - (value - min) / (max - min) * 210;
  const axis = document.createElementNS("http://www.w3.org/2000/svg", "path");
  axis.setAttribute("d", `M48 250 H668 M48 35 V250`); axis.setAttribute("class", "chart-axis"); svg.append(axis);
  let segment = [];
  const paths = [];
  const flush = () => { if (segment.length > 1) { const path = document.createElementNS("http://www.w3.org/2000/svg", "path"); path.setAttribute("d", segment.join(" ")); path.setAttribute("class", "series-line"); paths.push(path); } segment = []; };
  data.forEach((item, index) => { if (!Number.isFinite(item.value)) { flush(); return; } segment.push(`${segment.length ? "L" : "M"}${px(index)},${py(item.value)}`); }); flush();
  paths.forEach(path => svg.append(path));
  data.forEach((item, index) => { if (!Number.isFinite(item.value)) return; const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle"); dot.setAttribute("cx", px(index)); dot.setAttribute("cy", py(item.value)); dot.setAttribute("r", "3.5"); dot.setAttribute("class", "series-dot"); svg.append(dot); });
  const start = document.createElementNS("http://www.w3.org/2000/svg", "text"); start.setAttribute("x", "48"); start.setAttribute("y", "280"); start.textContent = data[0].date; svg.append(start);
  const end = document.createElementNS("http://www.w3.org/2000/svg", "text"); end.setAttribute("x", "560"); end.setAttribute("y", "280"); end.textContent = data[data.length - 1].date; svg.append(end);
  byId("ps-point-info").textContent = `Точка ${payload.point_id} · швидкість ${payload.velocity_mm_year === null ? "недоступна" : payload.velocity_mm_year.toFixed(2)+" мм/рік"} LOS · fit ${payload.fit_ok ? "пройшов" : "не пройшов"} · компонент ${payload.component} · опорна точка ${payload.reference_point_id}. Пропуски показано розривами.`;
}
async function loadPSSeries(runId, point) {
  byId("ps-point-info").textContent = `Завантажую часовий ряд точки ${point.point_id}…`;
  try { renderPSSeries(await getJson(`/v1/processing/runs/${encodeURIComponent(runId)}/points/${encodeURIComponent(point.point_id)}/series`)); }
  catch (error) { byId("ps-point-info").textContent = `Часовий ряд не завантажено: ${error.message}`; }
}
async function showPSResults(runId, run) {
  byId("ps-results").hidden = true;
  const result = run.result || {};
  byId("ps-result-summary").textContent = `Обчислення: ${run.status}. Engine ${result.engine || "psinsar"} ${result.engine_version || ""}. Науковий статус: ${result.scientific_status || "NOT_INDEPENDENTLY_VALIDATED"}; quality: ${result.quality_status || "REVIEW_REQUIRED"}.`;
  addDownload("ps-csv", psArtifact(runId, "csv"), "CSV");
  addDownload("ps-geojson", psArtifact(runId, "geojson"), "GeoJSON");
  addDownload("ps-hdf5", psArtifact(runId, "result_h5"), "HDF5");
  addDownload("ps-quality", psArtifact(runId, "quality_json"), "Quality JSON");
  byId("ps-log").href = `/v1/processing/runs/${encodeURIComponent(runId)}/logs`;
  try {
    const [quality, map] = await Promise.all([
      getJson(psArtifact(runId, "quality_json")),
      getJson(`/v1/processing/runs/${encodeURIComponent(runId)}/points?limit=5000`)
    ]);
    byId("ps-quality-json").textContent = JSON.stringify(quality, null, 2);
    renderPSMap(map.points, map.sampled, map.point_count, runId);
    byId("ps-results").hidden = false;
  } catch (error) { psStatus(`Run завершено, але перегляд продуктів не завантажився: ${error.message}`, true); }
}
async function refreshPSHistory() {
  try {
    const history = await getJson("/v1/processing/runs?limit=12");
    const root = byId("ps-run-history"); root.replaceChildren();
    history.runs.forEach(run => {
      const row = make("div", undefined, "history-row");
      const label = make("span", `${run.status} · ${run.run_id.slice(0, 10)} · ${run.updated_at}`);
      const open = make("button", "Відкрити", "small-button"); open.type = "button";
      open.addEventListener("click", async () => { activePSRun = run.run_id; psStatus(`Вибрано запуск ${run.run_id}: ${run.status}`); if (run.status === "COMPLETED") await showPSResults(run.run_id, run); });
      row.append(label, open);
      if (["FAILED", "CANCELLED", "INTERRUPTED"].includes(run.status)) {
        const resume = make("button", "Продовжити", "small-button"); resume.type = "button";
        resume.addEventListener("click", async () => { try { const resumed = await post(`/v1/processing/runs/${encodeURIComponent(run.run_id)}/resume`, {}); activePSRun = resumed.run_id; await watchPSRun(resumed.run_id); } catch (error) { psStatus(error.message, true); } });
        row.append(resume);
      }
      root.append(row);
    });
  } catch (_) { /* The workbench can still start a new run when history is unavailable. */ }
}
async function watchPSRun(runId) {
  const generation = ++psPollGeneration; let eventCursor = 0;
  byId("ps-run").disabled = true; byId("ps-cancel").disabled = false; byId("ps-progress").hidden = false;
  while (generation === psPollGeneration) {
    try {
      const [run, batch] = await Promise.all([
        getJson(`/v1/processing/runs/${encodeURIComponent(runId)}`),
        getJson(`/v1/processing/runs/${encodeURIComponent(runId)}/events?after=${eventCursor}&limit=100`)
      ]);
      for (const event of batch.events) {
        eventCursor = Math.max(eventCursor, event.id);
        if (event.event === "progress") {
          byId("ps-progress").value = Number.isFinite(event.fraction) ? Math.max(0, Math.min(1, event.fraction)) : 0;
          byId("ps-progress-caption").textContent = `Етап ${event.stage || "processing"}: ${Math.round(byId("ps-progress").value * 100)}% цього етапу. Це не глобальний відсоток запуску.`;
        }
      }
      const progress = run.progress;
      psStatus(`${run.status}${progress ? ` · ${progress.stage || ""}` : ""}${run.error ? ` · ${run.error.message}` : ""}`, ["FAILED", "CANCELLED"].includes(run.status));
      if (["COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"].includes(run.status)) {
        byId("ps-cancel").disabled = true; byId("ps-run").disabled = false;
        if (run.status === "COMPLETED") await showPSResults(runId, run);
        await refreshPSHistory(); return;
      }
      await new Promise(resolve => setTimeout(resolve, 650));
    } catch (error) { psStatus(`Не вдалося оновити запуск: ${error.message}`, true); byId("ps-cancel").disabled = true; byId("ps-run").disabled = false; return; }
  }
}
byId("ps-run").addEventListener("click", async () => {
  const stackPath = byId("ps-stack-path").value.trim();
  if (!stackPath) { psStatus("Вкажи шлях до готового psinsar.stack/1.", true); return; }
  byId("ps-run").disabled = true; byId("ps-results").hidden = true;
  psStatus("Створюю збережений PS run і запускаю внутрішній worker…");
  try {
    const run = await post("/v1/processing/runs", {stack_path: stackPath, tiled: byId("ps-tiled").checked,
      config: {unwrap_backend: byId("ps-unwrap").value, selection: {filter_backend: byId("ps-filter").value}},
      tile_config: {}, max_memory_mb: 4096, timeout_seconds: 86400});
    activePSRun = run.run_id; await refreshPSHistory(); await watchPSRun(run.run_id);
  } catch (error) { psStatus(`PS run не створено: ${error.message}`, true); byId("ps-run").disabled = false; byId("ps-cancel").disabled = true; }
});
byId("ps-cancel").addEventListener("click", async () => {
  if (!activePSRun) return;
  byId("ps-cancel").disabled = true;
  try { await post(`/v1/processing/runs/${encodeURIComponent(activePSRun)}/cancel`, {}); psStatus("Надіслав запит скасування; worker перевіряє checkpoint і завершується."); }
  catch (error) { psStatus(`Скасування не прийнято: ${error.message}`, true); }
});
refreshPSHistory();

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
byId("use-bbox").addEventListener("click", () => { try {
  const [w,s,e,n] = ["west","south","east","north"].map(id => Number(byId(id).value));
  if (![w,s,e,n].every(Number.isFinite) || w >= e || s >= n) throw new Error("Перевір межі прямокутника.");
  byId("aoi").value=JSON.stringify({type:"Polygon",coordinates:[[[w,s],[e,s],[e,n],[w,n],[w,s]]]},null,2); preview();
} catch(error) {message(error.message,true);} });
byId("preview-button").addEventListener("click", () => {try {preview();}catch(error){if(generation===searchGeneration)message(error.message,true);}});
byId("geojson-file").addEventListener("change", async event => { try {
  const file=event.target.files[0];if(!file)return;if(file.size>1000000)throw new Error("GeoJSON перевищує 1 MB. Спрости AOI.");
  byId("aoi").value=await file.text();preview();
} catch(error){message(error.message,true);} });
function render(result) {
  byId("results").hidden=false;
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
  try {preview();message("Виконується запит metadata до ASF. Завантаження SLC не запускається.");
    const result=await post("/v1/catalogue/search",{aoi:JSON.parse(byId("aoi").value),start:byId("start").value,end:byId("end").value,
      polarization:byId("polarization").value,orbit_direction:byId("direction").value,reference_buffer_m:Number(byId("buffer").value)});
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

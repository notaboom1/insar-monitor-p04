'use strict';
const $ = id => document.getElementById(id);
function sarvexPolarizationChannel(value){
 const channel=String(value??'').trim().toUpperCase().split('+')[0];
 return ['VV','VH','HH','HV'].includes(channel)?channel:'VV';
}
function sarvexSearchChannel(){
 const slc=$('asf-slc-polarization').value;
 return sarvexPolarizationChannel($('asf-file-type').value==='SLC'&&slc!=='ANY'
   ?slc:$('asf-stack-polarization').value);
}
const state = {jobs:[],projectId:null,projectRunIds:new Set(), viewedJobId:null, viewedProduct:0, viewSnapshot:null, viewGeneration:0, productRequest:0, pixelRequest:0, mapSnapshot:null, map:null, mapTransform:null, selectedObservation:null,selectedPoint:null,chartLayout:null, logJobId:null, logRequest:0, acquisitions:[], browserSelect:null, directory:'', stopped:false, queueFailed:false, asfStackPreview:null, asfBurstPreview:null, asfSearchQueryKey:null, generatedAsfPlan:false, asfRuntime:null, guidance:null, guidanceApplied:{}, psGuidance:null, psGuidanceApplied:{}, safeGuidance:null, safeGuidanceApplied:{}, decisionTouched:new Set(), guidanceInputSignature:null, psGuidanceSignature:null, safeGuidanceSignature:null};
let jobsOnline=null;
const hiddenRunKey='sarvex-hidden-runs-v1';
function hiddenRuns(){
 try{return new Set(JSON.parse(localStorage.getItem(hiddenRunKey)||'[]'));}catch{return new Set();}
}
window.sarvexRunHidden=id=>hiddenRuns().has(id);
window.sarvexRemoveRun=async ({id,batch=false,active=false,children=[]})=>{
 const endpoint=batch?'/api/processing/iw-runs/'+id:'/api/jobs/'+id;
 try{await api(endpoint+'/remove',{});}
 catch(e){
  // Older Desktop servers can cancel jobs but cannot persist a list removal.
  if(!['Not Found','Method Not Allowed','Expected cancel or resume'].includes(e.message))throw e;
  if(active)await api(endpoint+'/cancel',{});
 }
 const hidden=hiddenRuns();hidden.add(id);for(const child of children)hidden.add(child);
 try{localStorage.setItem(hiddenRunKey,JSON.stringify([...hidden]));}catch{}
};
window.sarvexAdmissionCancelAvailable=true;
const GUIDANCE_POLICY_VERSION='sarvex-user-guidance/1.0.0';
const labels = {QUEUED:'У черзі',RUNNING:'Виконується',CANCELLING:'Зупиняється',COMPLETED:'Завершено',FAILED:'Помилка',CANCELLED:'Скасовано',INTERRUPTED:'Перервано'};
const appText=(uk,en)=>window.sarvexT?.(uk,en)??uk;
function formatAsfRuntime(runtime){
 if(runtime?.available)return `${appText('Приватне середовище ASF','ASF private runtime')} ${runtime.upstream_version} · ${runtime.upstream_commit}`;
 if(!runtime||runtime.reason==='The private ASF runtime is missing from this product build'||runtime.reason==='private runtime missing')
  return appText('У цій збірці складання стеків ASF недоступне. Пошук і перегляд знімків працюють.','ASF stack assembly is unavailable in this build. Search and image browsing remain available.');
 const reason=runtime?.reason||'private runtime missing';
 const detail=reason==='The private ASF runtime is missing from this product build'||reason==='private runtime missing'
  ?appText('у цій збірці програми відсутнє приватне середовище ASF','the private ASF runtime is missing from this product build')
  :reason;
 return `${appText('Складання стека ASF недоступне','ASF stack assembly unavailable')} · ${detail}`;
}
window.sarvexAppLanguageChanged=()=>{
 $('engine-state').textContent=state.queueFailed?appText('Чергу зупинено через помилку','Queue stopped due to an error'):appText('Сервер підключено · локальний режим','Local server connected');
 if(state.asfRuntime)$('asf-stack-runtime').textContent=formatAsfRuntime(state.asfRuntime);
 if(state.asfCatalogueSummary)renderAsfCatalogueSummary(state.asfCatalogueSummary,{saved:state.asfCatalogueSaved});
 if(state.guidance)renderSbasGuidance(state.guidance);
 if(state.psGuidance)renderPsGuidance(state.psGuidance);
 if(state.safeGuidance)renderSafeGuidance(state.safeGuidance);
 updateResultRunStatus();
 if(state.map)renderResultTitle(state.map);
 if(state.selectedPoint)renderPoint(state.selectedPoint);
};
function element(tag, text, cls){ const e=document.createElement(tag); if(text!==undefined)e.textContent=window.sarvexT?.(text)??text; if(cls)e.className=cls; return e; }
function message(text,error=false){$('message').textContent=window.sarvexT?.(text)??text;$('message').classList.toggle('error',error);$('message').hidden=!text;}
window.sarvexClearTransientMessage=()=>{if(!$('message').classList.contains('error'))message('');};
async function api(path, body, method){const requestMethod=method||(body===undefined?'GET':'POST');const response=await fetch(path,{method:requestMethod,credentials:'same-origin',headers:body===undefined?{}:{'Content-Type':'application/json','X-Insar-Request':'1'},body:body===undefined?undefined:JSON.stringify(body)});const data=await response.json();if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail??data));return data;}
window.sarvexPlaceSearch=query=>api('/api/geo/search',{query});
function button(text,action,cls='quiet'){const b=element('button',text,cls);b.type='button';b.onclick=()=>Promise.resolve().then(action).catch(e=>message(e.message,true));return b;}
function format(value,digits=2){return typeof value==='number'&&Number.isFinite(value)?value.toFixed(digits):(window.sarvexT?.('немає оцінки','not estimated')??'немає оцінки');}
const guidanceCopy={
 first_epoch_datum:['Перша епоха як часовий відлік','First epoch as the temporal datum','Це лише відносний нуль. Залиште дату, визначену протоколом моніторингу, якщо вона інша.','This is only a relative zero. Keep the monitoring protocol date if it specifies another epoch.'],
 provided_uncertainty:['Використати невизначеність із вхідного продукту','Use uncertainty supplied by the input','Заголовок містить невизначеність. Preflight перевірить її сумісність із вибраною опорною точкою.','The header declares an uncertainty product. Preflight checks it against the selected reference pixel.'],
 same_reference_components:['Врахувати мітки компонентів розгортання','Use unwrap component labels','Backend обмежує пікселі компонентом вибраної reference-точки. Це не підтверджує її фізичну стабільність.','The backend restricts pixels to the selected reference point’s unwrap component. This does not establish physical stability.'],
 unavailable_components_diagnostic:['Діагностичний режим без міток компонентів','Diagnostic run without component labels','Діагностика доступна з validity mask без міток компонентів.','Diagnostics use a validity mask without component labels.']
};
const manualGuidanceCopy={
 STABILITY_NOT_INFERABLE_FROM_HEADER:['Reference-піксель: стабільність не визначається із заголовка. Оберіть її за незалежними даними; preflight перевірить підтримку в усіх парах.','Reference pixel: stability cannot be inferred from the header. Choose it using independent evidence; preflight checks support across retained pairs.'],
 COHERENCE_DISTRIBUTION_NOT_SCANNED:['Поріг когерентності: розподіл пікселів не сканувався, тому значення не пропонується.','Coherence threshold: the pixel distribution was not scanned, so no value is suggested.'],
 COHERENCE_LAYER_ABSENT:['Поріг когерентності недоступний: у вході немає шару когерентності.','Coherence threshold is unavailable because the input has no coherence layer.'],
 INPUT_HAS_NO_UNCERTAINTY_PRODUCT:['Вхід не містить невизначеності. Оберіть residual_iid або none відповідно до мети аналізу; автоматичного вибору немає.','The input has no uncertainty product. Choose residual_iid or none for your analysis goal; no automatic choice is made.'],
 VALIDITY_SUPPORT_NOT_DECLARED:['Немає ні маски валідності, ні компонентів. У режимі Advanced параметр finite_declared можна вказати лише після підтвердження семантики входу.','Neither a validity mask nor components are present. In Advanced mode, use finite_declared only after confirming the input semantics.']
};
function parameterValue(parameter,spec){
 const value=spec?.parameters?.[parameter];
 if(parameter==='reference_epoch')return Math.max(0,$('ref-epoch').selectedIndex-1);
 if(parameter==='ps_execution_mode')return spec?.ps_execution?.mode||'standard';
 if(parameter==='reference_date')return spec?.reference_date;
 if(parameter==='swath'||parameter==='polarization'||parameter==='coregistration')return spec?.pair_config?.[parameter];
 if(parameter==='connections')return spec?.connections;
 if(value===undefined)return null;
 if(typeof value==='string'&&value.length>96)return null;
 return value;
}
function applyGuidanceRecommendation(recommendation){
 if(recommendation.parameter==='reference_epoch')$('ref-epoch').value=String(recommendation.value);
 else if(recommendation.parameter==='uncertainty_mode')$('uncertainty').value=String(recommendation.value);
 else if(recommendation.parameter==='component_policy')$('component-policy').value=String(recommendation.value);
 state.guidanceApplied[recommendation.id]={value:recommendation.value,basis_code:recommendation.basis_code};
 renderSbasGuidance(state.guidance);window.sarvexProjectConfigurationChanged?.();
}
function renderSbasGuidance(guidance){
 const panel=$('sbas-guidance'),items=$('guidance-items');if(!panel||!items)return;
 state.guidance=guidance||null;items.replaceChildren();panel.hidden=!guidance;
 if(!guidance)return;
 $('guidance-scope').textContent=appText('лише заголовок, без сканування пікселів','header only; no pixel scan')+' · '+(guidance.policy_version||GUIDANCE_POLICY_VERSION);
 for(const recommendation of guidance.recommendations||[]){
  const copy=guidanceCopy[recommendation.id];if(!copy)continue;
  const card=document.createElement('article');card.className='guidance-item';
  const heading=document.createElement('strong');heading.textContent=appText(copy[0],copy[1]);
  const description=document.createElement('p');description.textContent=appText(copy[2],copy[3]);
  const value=document.createElement('code');value.textContent=`${recommendation.parameter} = ${JSON.stringify(recommendation.value)}`;
  card.append(heading,description,value);
  if(state.guidanceApplied[recommendation.id]){const applied=document.createElement('span');applied.className='guidance-applied';applied.textContent=appText('Застосовано до форми','Applied to form');card.append(applied);}
  else {const applyButton=document.createElement('button');applyButton.type='button';applyButton.className='quiet';applyButton.textContent=appText('Застосувати підказку','Apply suggestion');applyButton.onclick=()=>applyGuidanceRecommendation(recommendation);card.append(applyButton);}
  items.append(card);
 }
 for(const decision of guidance.manual_decisions||[]){
  const copy=manualGuidanceCopy[decision.reason_code];if(!copy)continue;
  const card=document.createElement('article');card.className='guidance-item guidance-manual';
  const parameter=document.createElement('strong'),description=document.createElement('p');parameter.textContent=decision.parameter;description.textContent=appText(copy[0],copy[1]);card.append(parameter,description);items.append(card);
 }
}
function clearSbasGuidance(){
 state.guidance=null;state.guidanceApplied={};state.decisionTouched.clear();state.guidanceInputSignature=null;
 renderSbasGuidance(null);
}
function applyPsGuidanceRecommendation(recommendation){
 if(recommendation.parameter==='ps_execution_mode')$('ps-mode').value=String(recommendation.value);
 $('ps-tile-fields').hidden=$('ps-mode').value!=='tiled';
 state.psGuidanceApplied[recommendation.id]={value:recommendation.value,basis_code:recommendation.basis_code};
 renderPsGuidance(state.psGuidance);window.sarvexProjectConfigurationChanged?.();
}
function renderPsGuidance(guidance){
 const panel=$('ps-guidance'),items=$('ps-guidance-items');if(!panel||!items)return;
 state.psGuidance=guidance||null;items.replaceChildren();panel.hidden=!guidance;if(!guidance)return;
 $('ps-guidance-scope').textContent=guidance.analysis_scope+' · '+(guidance.policy_version||GUIDANCE_POLICY_VERSION);
 $('ps-input-summary').textContent=guidance.facts.point_count+' '+appText('PS-точок','PS points')+' · '+guidance.facts.epoch_count+' '+appText('епох','epochs')+' · '+appText('оцінка','estimate')+' '+format(guidance.facts.estimated_standard_working_bytes/1024/1024,1)+' MiB · '+appText('бюджет','budget')+' '+format(guidance.facts.standard_budget_bytes/1024/1024,0)+' MiB';
 for(const recommendation of guidance.recommendations||[]){
  const card=document.createElement('article');card.className='guidance-item';
  card.append(element('strong',appText('Ресурсний профіль PS за формою масивів','PS resource profile from array shapes')),
   element('p',appText('Рекомендація стосується лише способу виконання. Вона не визначає фізично стабільну точку.','This recommendation covers execution mode only. It does not identify a physically stable point.')));
  const value=document.createElement('code');value.textContent=recommendation.parameter+' = '+recommendation.value;card.append(value);
  if(state.psGuidanceApplied[recommendation.id])card.append(element('span',appText('Застосовано до форми','Applied to form'),'guidance-applied'));
  else {const applyButton=element('button',appText('Застосувати рекомендацію','Apply recommendation'),'quiet');applyButton.type='button';applyButton.onclick=()=>applyPsGuidanceRecommendation(recommendation);card.append(applyButton);}
  items.append(card);
 }
 for(const decision of guidance.manual_decisions||[]){
  const card=document.createElement('article');card.className='guidance-item guidance-manual';
  card.append(element('strong',decision.parameter),element('p',appText('Із заголовків масивів фізичну стабільність reference-точки визначити неможливо. Оберіть точку за незалежними даними.','Array headers cannot establish a physically stable reference point. Choose the point using independent evidence.')));
  items.append(card);
 }
 for(const limitation of guidance.limitations||[])items.append(element('p',limitation,'hint'));
}
function applySafeGuidanceRecommendation(recommendation,{silent=false}={}){
 if(recommendation.parameter==='swath')$('swath').value=String(recommendation.value);
 else if(recommendation.parameter==='polarization')$('safe-polarization').value=String(recommendation.value);
 else if(recommendation.parameter==='reference_date')$('reference-date').value=String(recommendation.value);
 else if(recommendation.parameter==='coregistration')$('coregistration').value=String(recommendation.value);
 else if(recommendation.parameter==='connections')$('sbas-connections').value=String(recommendation.value);
 state.safeGuidanceApplied[recommendation.id]={value:recommendation.value,basis_code:recommendation.basis_code};
 renderSafeGuidance(state.safeGuidance);if(!silent)window.sarvexProjectConfigurationChanged?.();
}
function renderSafeGuidance(guidance){
 const panel=$('safe-guidance'),items=$('safe-guidance-items');if(!panel||!items)return;
 state.safeGuidance=guidance||null;items.replaceChildren();panel.hidden=!guidance;if(!guidance)return;
 $('safe-guidance-scope').textContent=guidance.analysis_scope+' · '+(guidance.policy_version||GUIDANCE_POLICY_VERSION);
 for(const issue of guidance.blocking_issues||[]){
  items.append(element('p',appText('Недостатньо епох: потрібно ','Insufficient epochs: required ')+issue.required+appText(', у стеку ',', in stack ')+issue.observed+'.','error'));
 }
 for(const recommendation of guidance.recommendations||[]){
  const card=document.createElement('article');card.className='guidance-item';
  const value=document.createElement('code');value.textContent=recommendation.parameter+' = '+JSON.stringify(recommendation.value);
  card.append(element('strong',recommendation.parameter),value,
   element('p',recommendation.basis_code+' · '+JSON.stringify(recommendation.evidence),'hint'));
  if(state.safeGuidanceApplied[recommendation.id])card.append(element('span',appText('Застосовано до форми','Applied to form'),'guidance-applied'));
  else {const applyButton=element('button',appText('Застосувати рекомендацію','Apply recommendation'),'quiet');applyButton.type='button';applyButton.onclick=()=>applySafeGuidanceRecommendation(recommendation);card.append(applyButton);}
  items.append(card);
 }
 const copy={
  DEM_NOT_PRESENT_IN_STACK_REPORT:appText('Оберіть і перевірте DEM з еліпсоїдальною висотою.','Select and verify an ellipsoidal-height DEM.'),
  EXACT_POEORB_NOT_PRESENT_IN_STACK_REPORT:appText('Перевірте точні POEORB для всіх епох або зафіксуйте дозволений орбітальний шлях.','Verify exact POEORB files for every epoch or record the permitted orbit path.'),
  BURST_SUPPORT_REQUIRES_DOWNSTREAM_PREFLIGHT:appText('Склад burst support треба перевірити downstream preflight.','Check burst support in the downstream preflight.'),
  SPATIAL_REFERENCE_NOT_INFERABLE_FROM_STACK_METADATA:appText('Оберіть опорний піксель для кожного burst за незалежним обґрунтуванням.','Choose a reference pixel for each burst using independent evidence.'),
  ESD_PRIOR_REQUIRED_IF_ESD_SELECTED:appText('Якщо обрано ESD, потрібен незалежний prior, прив’язаний до точних acquisition ID.','If ESD is selected, provide an independent prior tied to the exact acquisition IDs.'),
  PS_REFERENCE_NOT_INFERABLE_FROM_STACK_METADATA:appText('Оберіть PS reference ID за незалежними даними.','Choose the PS reference ID using independent evidence.'),
  PS_POINT_WINDOW_AND_STRIDE_REQUIRE_USER_SCOPE:appText('Визначте область та крок відбору PS-точок.','Define the PS point window and sampling stride.')
 };
 for(const decision of guidance.manual_decisions||[]){
  const card=document.createElement('article');card.className='guidance-item guidance-manual';
  card.append(element('strong',decision.parameter),element('p',copy[decision.reason_code]||decision.reason_code));items.append(card);
 }
 items.append(element('p',appText('SAFE структурно перевірено. Перегляньте рекомендації перед запуском.','SAFE structure checked. Review the guidance before starting processing.'),'hint'));
}
function clearPreparedGuidance(){
 state.psGuidance=null;state.psGuidanceApplied={};state.psGuidanceSignature=null;renderPsGuidance(null);
}
function markDecisionTouched(parameter){if(parameter)state.decisionTouched.add(parameter);}
function decisionProvenance(spec){
 const entries=[];
 const mode=window.sarvexGetDisplayMode?.()||'user';
 if($('use-json').checked)return {schema_version:'sarvex-parameter-decisions/2',policy_version:GUIDANCE_POLICY_VERSION,mode,entries:[{parameter:'job_specification',selected_value:null,source:'advanced_json',basis_code:'ADVANCED_JSON_SPEC'}]};
 const parameters=spec?.parameters||{};
 const accepted=(recommendations,appliedState)=>{
  for(const recommendation of recommendations||[]){
   if(!appliedState[recommendation.id])continue;
   const value=parameterValue(recommendation.parameter,spec);
   const appliedValue=recommendation.parameter==='reference_epoch'
    ?Math.max(0,[...$('ref-epoch').options].findIndex(option=>option.value===recommendation.value)-1)
    :appliedState[recommendation.id]?.value;
   const overridden=state.decisionTouched.has(recommendation.parameter)
    &&JSON.stringify(value)!==JSON.stringify(appliedValue);
   entries.push({parameter:recommendation.parameter,selected_value:value??null,
    source:overridden?'manual_override':'accepted_recommendation',
    basis_code:overridden?'USER_CHANGED_RECOMMENDATION':recommendation.basis_code});
  }
 };
 accepted(state.guidance?.recommendations,state.guidanceApplied);
 accepted(state.psGuidance?.recommendations,state.psGuidanceApplied);
 accepted(state.safeGuidance?.recommendations,state.safeGuidanceApplied);
 if(state.psGuidance&&!state.psGuidanceApplied.prepared_ps_resource_profile
    &&state.decisionTouched.has('ps_execution_mode')){
  entries.push({parameter:'ps_execution_mode',selected_value:parameterValue('ps_execution_mode',spec),
   source:'manual_input',basis_code:'USER_INPUT'});
 }
 const existing=new Set(entries.map(item=>item.parameter));
 for(const parameter of new Set(state.decisionTouched.values())){
  if(existing.has(parameter))continue;
  let value=parameters[parameter];
  if(parameter==='reference_pixel')value=parameters.reference_pixel||null;
  else if(parameter==='reference_epoch')value=Math.max(0,$('ref-epoch').selectedIndex-1);
  else if(parameter==='ps_execution_mode')value=spec?.ps_execution?.mode||'standard';
  else if(parameter==='tile_size_m')value=spec?.ps_execution?.tile_config?.tile_size_m;
  else if(parameter==='halo_m')value=spec?.ps_execution?.tile_config?.halo_m;
  else if(parameter==='max_tile_points')value=spec?.ps_execution?.tile_config?.max_tile_points;
  else if(parameter==='max_merge_memory_mb')value=spec?.ps_execution?.tile_config?.max_merge_memory_mb;
  else if(parameter==='esd_residual_tolerance_pixels')value=spec?.pair_config?.esd_residual_tolerance_pixels;
  else if(['swath','polarization','coregistration'].includes(parameter))value=spec?.pair_config?.[parameter];
  else if(parameter==='auto_fetch_precise_orbits')value=$('auto-precise-orbits').checked;
  else if(parameter==='coherence_min'&&$('coherence').value==='')value=null;
  else if(parameter==='reference_point_id')value=parameters.reference_point_id;
  else if(parameter==='reference_date')value=spec?.reference_date;
  else if(parameter==='connections')value=spec?.connections;
  else if(parameter==='timeout_seconds')value=spec?.timeout_seconds;
  else if(parameter==='max_tile_bytes')value=parameters.max_tile_bytes;
  if(typeof value==='number'&&!Number.isFinite(value))value=null;
  if(typeof value==='string'&&value.length>96)value=null;
  entries.push({parameter,selected_value:value??null,source:'manual_input',basis_code:'USER_INPUT'});
 }
 return {schema_version:'sarvex-parameter-decisions/2',policy_version:GUIDANCE_POLICY_VERSION,mode,entries};
}
window.sarvexCollectDecisionProvenance=decisionProvenance;
window.sarvexGetDecisionSnapshot=()=>({schema_version:'sarvex-ui-guidance-state/2',policy_version:GUIDANCE_POLICY_VERSION,guidance:state.guidance,applied:{...state.guidanceApplied},ps_guidance:state.psGuidance,ps_applied:{...state.psGuidanceApplied},safe_guidance:state.safeGuidance,safe_applied:{...state.safeGuidanceApplied},touched:[...state.decisionTouched],input_signature:state.guidanceInputSignature,ps_signature:state.psGuidanceSignature,safe_signature:state.safeGuidanceSignature});
window.sarvexRestoreDecisionSnapshot=snapshot=>{
 if(!snapshot||!['sarvex-ui-guidance-state/1','sarvex-ui-guidance-state/2'].includes(snapshot.schema_version))return;
 if(snapshot.policy_version&&snapshot.policy_version!==GUIDANCE_POLICY_VERSION){
  state.guidance=null;state.guidanceApplied={};state.psGuidance=null;state.psGuidanceApplied={};
  state.safeGuidance=null;state.safeGuidanceApplied={};state.decisionTouched=new Set();
  state.guidanceInputSignature=null;state.psGuidanceSignature=null;state.safeGuidanceSignature=null;
  renderSbasGuidance(null);renderPsGuidance(null);renderSafeGuidance(null);return;
 }
 const currentSignature=JSON.stringify({input:$('input').value.trim(),format:$('format').value});
 const sbasGuidanceMatches=!snapshot.input_signature||snapshot.input_signature===currentSignature;
 const sbasGuidance=sbasGuidanceMatches?snapshot.guidance:null;
 const dates=sbasGuidance?.facts?.dates,epochSelect=$('ref-epoch'),currentEpoch=epochSelect.value;
 if(Array.isArray(dates)&&dates.length<=100000&&dates.every(date=>typeof date==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(date))){
  const placeholder=element('option','Оберіть епоху');placeholder.value='';placeholder.disabled=true;
  epochSelect.replaceChildren(placeholder,...dates.map(date=>{const option=element('option',date);option.value=date;return option;}));
  epochSelect.value=dates.includes(currentEpoch)?currentEpoch:'';
 }
 state.guidanceApplied=sbasGuidanceMatches&&snapshot.applied&&typeof snapshot.applied==='object'?{...snapshot.applied}:{};
 const currentPsSignature=JSON.stringify({input:$('input').value.trim(),kind:'ps'});
 if(snapshot.ps_signature&&snapshot.ps_signature!==currentPsSignature){state.psGuidance=null;state.psGuidanceApplied={};state.psGuidanceSignature=null;renderPsGuidance(null);}
 else {state.psGuidance=snapshot.ps_guidance||null;state.psGuidanceApplied=snapshot.ps_applied&&typeof snapshot.ps_applied==='object'?{...snapshot.ps_applied}:{};state.psGuidanceSignature=snapshot.ps_signature||null;renderPsGuidance(state.psGuidance);}
 const currentSafeSignature=JSON.stringify({method:$('kind').value,acquisitions:state.acquisitions});
 if(snapshot.safe_signature&&snapshot.safe_signature!==currentSafeSignature){state.safeGuidance=null;state.safeGuidanceApplied={};state.safeGuidanceSignature=null;renderSafeGuidance(null);}
 else {state.safeGuidance=snapshot.safe_guidance||null;state.safeGuidanceApplied=snapshot.safe_applied&&typeof snapshot.safe_applied==='object'?{...snapshot.safe_applied}:{};state.safeGuidanceSignature=snapshot.safe_signature||null;renderSafeGuidance(state.safeGuidance);}
 state.decisionTouched=new Set(Array.isArray(snapshot.touched)?snapshot.touched.filter(value=>typeof value==='string'):[]);
 state.guidanceInputSignature=sbasGuidanceMatches&&typeof snapshot.input_signature==='string'?snapshot.input_signature:null;
 renderSbasGuidance(sbasGuidance||null);
};
function exactPointId(value){
 let id;
 if(typeof value==='number'){if(!Number.isSafeInteger(value))throw new Error('PS ID має бути точним десятковим цілим числом.');id=BigInt(value);}
 else if(typeof value==='string'&&/^-?(0|[1-9][0-9]*)$/.test(value))id=BigInt(value);
 else throw new Error('PS ID має бути десятковим цілим числом.');
 if(id<-(1n<<63n)||id>(1n<<63n)-1n)throw new Error('PS ID має бути в межах signed int64.');
 return id.toString();
}
function normalizePointIds(spec){
 const normalize=entry=>{if(entry?.parameters?.reference_point_id!==undefined)entry.parameters.reference_point_id=exactPointId(entry.parameters.reference_point_id);if(Array.isArray(entry?.stable_control_ids))entry.stable_control_ids=entry.stable_control_ids.map(exactPointId);};
 if(spec.kind==='ps'||spec.kind==='scene_ps'){normalize(spec);if(Array.isArray(spec.stable_control_ids))spec.stable_control_ids=spec.stable_control_ids.map(exactPointId);}
 if(spec.kind==='safe_ps')Object.values(spec.bursts||{}).forEach(normalize);
 return spec;
}
function psExecution(){const mode=$('ps-mode').value;if(mode==='standard')return {mode};return {mode,tile_config:{tile_size_m:Number($('tile-size').value),halo_m:Number($('tile-halo').value),max_tile_points:Number($('tile-points').value),max_merge_memory_mb:Number($('merge-memory').value)}};}
function validateEsdResidualTolerance(prior,raw){const value=Number(raw);if(typeof raw!=="string"||!raw.trim()||!Number.isFinite(value)||value<=0)throw new Error("Set a positive ESD residual tolerance in pixels.");if(prior&&(!Array.isArray(prior.pairs)||prior.pairs.length===0||prior.pairs.some(pair=>!Number.isFinite(pair?.half_width_pixels)||value>=pair.half_width_pixels)))throw new Error("ESD residual tolerance must be strictly smaller than every prior half_width_pixels.");return value;}
function buildSpec(){
 const kind=arguments[0]==='safe_coreg'?'safe_coreg':$('kind').value; const spec={schema_version:'insar-native-job/1',kind,timeout_seconds:Number($('timeout').value||60)*60};
 if(kind.startsWith('scene_'))throw new Error('Для зведеного AOI вставте повний scene job JSON і залиште позначку «Використати цей JSON».');
 if(kind==='sbas'){
  spec.input=$('input').value.trim();spec.input_format=$('format').value;
  const epoch=$('ref-epoch').value;
  if(!epoch)throw new Error('Оберіть temporal reference epoch або застосуйте пояснену підказку першої дати.');
  if(!$('uncertainty').value)throw new Error('Оберіть uncertainty_mode; система не вгадує його з відсутніх даних.');
  if(!$('ref-y').value||!$('ref-x').value)throw new Error('Оберіть просторову reference-точку й перевірте її за незалежними даними.');
  if(!$('component-policy').value)throw new Error('Оберіть політику компонентів; її не можна вгадати до перевірки входу.');
  spec.parameters={...JSON.parse($('guided-sbas-parameters').value||'{}'),reference_pixel:[Number($('ref-y').value),Number($('ref-x').value)],reference_epoch:epoch==='0'?0:epoch,uncertainty_mode:$('uncertainty').value,component_policy:$('component-policy').value,mask_policy:$('mask-policy').value,max_tile_bytes:Number($('tile-memory').value)*1024*1024,timeout_seconds:spec.timeout_seconds,correction_files:$('corrections').value.split('\n').map(x=>x.trim()).filter(Boolean)};
  if($('coherence').value!=='')spec.parameters.coherence_min=Number($('coherence').value);
 } else if(kind==='ps') {spec.input=$('input').value.trim();spec.parameters={...JSON.parse($('guided-ps-parameters').value||'{}'),reference_point_id:exactPointId($('ref-point').value)};spec.ps_execution=psExecution();}
 else {if(!$('swath').value||!$('safe-polarization').value||!$('coregistration').value)throw new Error('Оберіть IW, поляризацію та спосіб coregistration явно.');spec.acquisitions=state.acquisitions.map(x=>x.orbit?{safe:x.safe,orbit:x.orbit}:{safe:x.safe});spec.dem=$('dem').value.trim();spec.reference_date=$('reference-date').value.trim();spec.bursts=JSON.parse($('bursts').value||'{}');spec.pair_config={...JSON.parse($('guided-pair-parameters').value||'{}'),swath:$('swath').value,polarization:$('safe-polarization').value,coregistration:$('coregistration').value,selected_bursts:Object.keys(spec.bursts).map(Number).sort((a,b)=>a-b),backend:'auto',unwrap:kind==='safe_sbas',timeout_seconds:spec.timeout_seconds};if(kind==='safe_sbas'&&$('sbas-connections').value.trim())spec.connections=Number($('sbas-connections').value);if($('auto-precise-orbits').checked)spec.auto_fetch_precise_orbits=true;const priorText=$('esd-prior').value.trim();const prior=priorText?JSON.parse(priorText):null;if(prior)spec.pair_config.esd_prior=prior;if(spec.pair_config.coregistration==='esd')spec.pair_config.esd_residual_tolerance_pixels=validateEsdResidualTolerance(prior,$('esd-residual-tolerance').value);const policy=$('qualification-policy').value.trim();if(policy)spec.qualification_policy=policy;if(kind==='safe_ps')spec.ps_execution=psExecution();}
 if(kind.startsWith('safe_') && $('pixel-roi')?.value?.trim())spec.pixel_roi=JSON.parse($('pixel-roi').value);
 if(kind==='safe_coreg')spec.bursts=Object.fromEntries(Object.keys(spec.bursts).map(id=>[id,{}]));
 else if(kind.startsWith('safe_') && $('coreg-stage')?.value?.trim())spec.coreg_source=window.sarvexPreparation.source();
 return spec;
}
function updateKind(){const kind=$('kind').value;const safe=kind.startsWith('safe_'),scene=kind.startsWith('scene_');$('prepared-fields').hidden=safe||scene;$('safe-fields').hidden=!safe;$('scene-fields').hidden=!scene;$('sbas-fields').hidden=kind!=='sbas';$('ps-fields').hidden=kind!=='ps';$('sbas-connections-field').hidden=kind!=='safe_sbas';$('ps-execution-fields').hidden=kind!=='ps'&&kind!=='safe_ps'&&kind!=='scene_ps';$('ps-tile-fields').hidden=$('ps-mode').value!=='tiled';$('use-json').checked=scene;$('specification-details').open=scene;if(kind!=='sbas'&&state.guidance)clearSbasGuidance();if(kind!=='ps'&&state.psGuidance)clearPreparedGuidance();if(state.safeGuidance&&state.safeGuidance.facts?.method!==kind){state.safeGuidance=null;state.safeGuidanceApplied={};state.safeGuidanceSignature=null;renderSafeGuidance(null);}refreshValidationPlan();}
$('kind').onchange=updateKind;$('ps-mode').onchange=()=>{$('ps-tile-fields').hidden=$('ps-mode').value!=='tiled';};
const decisionFields={'ref-y':'reference_pixel','ref-x':'reference_pixel','ref-epoch':'reference_epoch','uncertainty':'uncertainty_mode','component-policy':'component_policy','mask-policy':'mask_policy','coherence':'coherence_min','tile-memory':'max_tile_bytes','timeout':'timeout_seconds','ref-point':'reference_point_id','ps-mode':'ps_execution_mode','tile-size':'tile_size_m','tile-halo':'halo_m','tile-points':'max_tile_points','merge-memory':'max_merge_memory_mb','swath':'swath','safe-polarization':'polarization','coregistration':'coregistration','reference-date':'reference_date','sbas-connections':'connections','esd-residual-tolerance':'esd_residual_tolerance_pixels','auto-precise-orbits':'auto_fetch_precise_orbits'};
for(const [id,parameter] of Object.entries(decisionFields)){const field=$(id);if(field){field.addEventListener('input',()=>markDecisionTouched(parameter));field.addEventListener('change',()=>markDecisionTouched(parameter));}}
$('input').addEventListener('input',()=>{clearSbasGuidance();clearPreparedGuidance();});$('format').addEventListener('change',clearSbasGuidance);
$('generate-json').onclick=()=>{try{$('specification').value=JSON.stringify(buildSpec(),null,2);}catch(e){message(e.message,true);}};
$('reset-form').onclick=()=>{$('job-form').reset();state.acquisitions=[];clearSbasGuidance();clearPreparedGuidance();invalidateSafeGuidance();renderAcquisitions();$('preflight-summary').hidden=true;$('preflight-summary').textContent='';updateKind();refreshValidationPlan(true);message('Форму скинуто. Усі режими й чернетки повернуто до початкового стану.');window.sarvexProjectConfigurationChanged?.();};
async function preflightSpecification(specification){const plan=await api('/api/preflight',{specification});$('preflight-summary').hidden=false;$('preflight-summary').textContent=JSON.stringify({ready:plan.ready,blocking_issues:plan.blocking_issues,warnings:plan.warnings,inventory:plan.inventory,resource_estimate:plan.resource_estimate,qualification_request:plan.qualification_request},null,2);return plan;}
function updateAsfStackPresentation(){
 let plan;try{plan=JSON.parse($('asf-stack-plan').value);}catch{}
 const hasPlan=!state.asfCatalogueSaved&&plan?.subset_status==='PREPARED_METADATA_ONLY'&&Array.isArray(plan.stacks)&&plan.stacks.length>0;
 const ready=hasPlan&&state.asfRuntime?.available===true;
 $('asf-stack-assembly-panel').dataset.ready=String(ready);
 $('asf-open-stack').hidden=!ready;
 $('asf-stack-runtime').hidden=state.asfRuntime?.available===true;
}
function renderAsfCatalogueSummary(summary,{saved=false}={}){
 state.asfCatalogueSummary=summary;
 state.asfCatalogueSaved=saved;
 const count=summary?.product_count??0,stacks=summary?.stacks?.length??0;
 const result=$('asf-stack-search-results');
 result.hidden=false;
 if(saved)result.textContent=appText(`Збережено результатів: ${count} burst-ів. Для вибору й завантаження стека повторіть пошук.`,`Saved results: ${count} bursts. Repeat the search to select and download a stack.`);
 else if(!summary?.catalogue_complete||!summary?.metadata_valid)
  result.textContent=window.sarvexCatalogueProblem?.(summary)||appText('Пошук потребує перевірки.','Search requires review.');
 else if(summary?.plan_status!=='PREPARED_METADATA_ONLY')
  result.textContent=appText(`Знайдено burst-ів: ${count}. План стека заблоковано. Причини доступні в деталях каталогу.`,`Bursts found: ${count}. Stack planning is blocked. See catalogue details for reasons.`);
 else result.textContent=appText(`Знайдено burst-ів: ${count}. Стеків-кандидатів: ${stacks}.`,`Bursts found: ${count}. Candidate stacks: ${stacks}.`);
 $('asf-stack-picker-label').hidden=saved||!stacks;
 $('asf-return-to-search').hidden=!saved;
 $('asf-catalogue-details').hidden=false;
 $('asf-catalogue-json').textContent=JSON.stringify(summary,null,2);
 updateAsfStackPresentation();
}
function clearAsfCatalogueSummary(){
 state.asfCatalogueSummary=null;state.asfCatalogueSaved=false;
 $('asf-stack-search-results').hidden=true;$('asf-catalogue-details').hidden=true;
 $('asf-return-to-search').hidden=true;$('asf-stack-picker-label').hidden=true;
 updateAsfStackPresentation();
}
window.sarvexRenderAsfCatalogueSummary=renderAsfCatalogueSummary;
window.sarvexClearAsfCatalogueSummary=clearAsfCatalogueSummary;
window.sarvexUpdateAsfStackPresentation=updateAsfStackPresentation;
window.sarvexResetAsfSearch=()=>{
 state.asfSearchQueryKey=null;state.generatedAsfPlan=false;state.asfStackPreview=null;state.asfBurstPreview=null;
 $('asf-stack-plan').value='';$('asf-stack-select').replaceChildren();$('asf-stack-select').disabled=true;
 $('asf-stack-index').value='';$('asf-stack-confirm').checked=false;$('asf-stack-preview').hidden=true;
 clearAsfCatalogueSummary();updateAsfStackSubmit();updateAsfBurstOptions();
};
$('asf-open-stack').onclick=()=>{const panel=$('asf-stack-assembly-panel');panel.open=true;panel.scrollIntoView({block:'nearest',behavior:'smooth'});};
$('asf-return-to-search').onclick=()=>{const heading=$('asf-filters-heading');heading.closest('details').open=true;heading.scrollIntoView({block:'nearest',behavior:'smooth'});};
function asfStackPayload(){return {plan:JSON.parse($('asf-stack-plan').value),stack_index:Number($('asf-stack-index').value)};}
let fullSlcSearchVersion=0;
function invalidateFullSlcResults(){
 window.sarvexRefreshFullSlcPairs=null;
 fullSlcSearchVersion++;
 $('asf-full-slc-results').hidden=true;$('asf-full-slc-results').open=false;
 $('asf-full-slc-search-list').replaceChildren();$('asf-full-slc-search-status').textContent='';
  $('asf-full-slc-cart-add').disabled=true;$('asf-full-slc-cart-add').onclick=null;
 if(!$('asf-full-slc-map-reset').hidden)$('asf-full-slc-map-reset').click();
 $('asf-full-slc-search').disabled=false;
}
$('asf-full-slc-search').onclick=async()=>{
 const button=$('asf-full-slc-search'), version=++fullSlcSearchVersion;
 try{
  window.sarvexRequireOrbit?.();
  const query=asfStackSearchQuery(true), signature=asfStackSearchSignature();
  button.disabled=true;$('asf-full-slc-results').hidden=false;$('asf-full-slc-results').open=true;
  $('asf-full-slc-search-list').replaceChildren();
  $('asf-full-slc-cart-add').disabled=true;
  $('asf-full-slc-search-status').textContent=appText('Шукаємо оригінальні IW SLC…','Searching original IW SLC…');
  const data=await api('/api/asf-full-slcs/search',{query});
  if(version!==fullSlcSearchVersion||signature!==asfStackSearchSignature())return;
  const list=$('asf-full-slc-search-list');
  const archives=[...(data.archives||[])].sort((a,b)=>(Date.parse(b.acquired_at)||0)-(Date.parse(a.acquired_at)||0));
  const both=$('asf-stack-direction').value==='BOTH';
  const pairing=new window.sarvexScenePairing.PairSelection(), checks=new Map(), rows=new Map();
  const addSelected=$('asf-full-slc-cart-add');
  const updateAdd=()=>{addSelected.disabled=!pairing.ids.size;};
  addSelected.disabled=true;
  addSelected.onclick=()=>window.sarvexCartAdd?.('SAFE',archives.filter(a=>pairing.ids.has(a.parent_slc_id))
    .map(a=>({...a,id:a.parent_slc_id})));
  const pairStatus=element('p','','fine');
  if(both&&archives.length){
   list.append(pairStatus);
  }
  const syncPairs=()=>{
   for(const [id,check] of checks){check.checked=pairing.ids.has(id);rows.get(id).classList.toggle('paired-selected',check.checked);}
   updateAdd();
  };
  window.sarvexRefreshFullSlcPairs=()=>{
   const match=pairing.reapply(archives,window.sarvexPairOptions());
   pairStatus.textContent=window.sarvexPairMessage(match);syncPairs();
   const first=[...pairing.ids].find(id=>!pairing.automatic.has(id));
   if(first)rows.get(first)?.querySelector('button')?.click();
  };
  for(const archive of archives){
   const dirClass=archive.direction==='ASCENDING'?' direction-ascending':archive.direction==='DESCENDING'?' direction-descending':'';
   const item=element('div',undefined,'full-slc-item'+(both?dirClass:''));
   if(both)item.append(element('span',archive.direction+' · R'+archive.relative_orbit,'direction-badge'));
   item.append(element('strong',appText('Знято · ','Acquired · ')+(window.sarvexFormatSceneDate?.(archive.acquired_at)||archive.acquired_at)),
    element('span',archive.parent_slc_id),
    element('span',archive.platform+' · '+archive.direction+' · R'+archive.relative_orbit));
   item.append(element('span','Frame · '+(Number.isInteger(archive.frame_number)?archive.frame_number:'—')+
    (Number.isInteger(archive.absolute_orbit)?' · '+appText('Абсолютна орбіта ','Absolute orbit ')+archive.absolute_orbit:'')));
   if(archive.processing_date)item.append(element('span',appText('Оброблено · ','Processed · ')+(window.sarvexFormatSceneDate?.(archive.processing_date)||archive.processing_date),'scene-processing'));
   const show=element('button',appText('Показати SAFE на карті','Show SAFE on map'));show.type='button';
   show.onclick=()=>{
    const id=archive.parent_slc_id, opt=window.sarvexPairOptions();
    const mateId=opt.date||opt.spatial?(pairing.links.get(id)||[...pairing.links].find(([,v])=>v===id)?.[0]):null;
    const mate=archives.find(a=>a.parent_slc_id===mateId);
    window.sarvexMapShowFullSlc?.(archive.footprint,id,mate?.footprint,archive.direction,mate?.direction);
   };
   const link=element('a',appText('Відкрити завантаження SAFE в ASF','Open SAFE download at ASF'));
   link.href=archive.url;link.target='_blank';link.rel='noopener noreferrer';
   {
    const id=archive.parent_slc_id, check=document.createElement('input');check.type='checkbox';
    check.setAttribute('aria-label',appText('Позначити SAFE ','Select SAFE ')+id);
    const label=element('label',undefined,'check');
    label.append(check,document.createTextNode(appText(' Позначити SAFE',' Select SAFE')));
    item.prepend(label);checks.set(id,check);rows.set(id,item);
    check.onchange=()=>{
     const match=pairing.toggle(id,check.checked,archives,both?window.sarvexPairOptions():false);
     pairStatus.textContent=window.sarvexPairMessage(match);syncPairs();show.click();
    };
   }
   item.append(show,link);list.append(item);
  }

  $('asf-full-slc-search-status').textContent=appText('Знайдено перевірених посилань: ','Verified links found: ')+(data.archives||[]).length+
   (data.catalogue_complete&&data.metadata_valid?'':appText(' · Каталог неповний або потребує перевірки.',' · Catalogue incomplete or requires review.'))+
   (data.unresolved_count?appText(' · Без перевіреного посилання: ',' · Unresolved: ')+data.unresolved_count:'');
 }catch(e){
  if(version===fullSlcSearchVersion){
   $('asf-full-slc-results').hidden=false;$('asf-full-slc-results').open=true;
   $('asf-full-slc-search-status').textContent=e.message;
  }
 }finally{if(version===fullSlcSearchVersion)button.disabled=false;}
};
window.sarvexFullSlcSelectionChanged=()=>{
 $('asf-full-slc-list').replaceChildren();
 $('asf-full-slc-status').textContent='';
};
$('asf-prepare-full-slcs').onclick=async()=>{
 const button=$('asf-prepare-full-slcs'), ids=window.sarvexMapGetCheckedProducts?.()||[];
 if(!ids.length)return;
 const signature=JSON.stringify(ids);
 button.disabled=true;
 $('asf-full-slc-list').replaceChildren();
 $('asf-full-slc-status').textContent=appText('Перевіряємо метадані оригінальних SLC…','Checking original SLC metadata…');
 try{
  const result=await api('/api/asf-parent-slcs/prepare',{burst_ids:ids});
  if(signature!==JSON.stringify(window.sarvexMapGetCheckedProducts?.()||[]))return;
  const list=$('asf-full-slc-list');
  for(const archive of result.archives||[]){
   const item=element('div',undefined,'full-slc-item');
   const name=element('strong',archive.parent_slc_id);
   const size=Number.isFinite(archive.bytes)?(archive.bytes/2**30).toFixed(2)+' GiB':appText('Розмір невідомий','Size unknown');
   const info=element('span',size+' · '+(archive.polarization||'')+' · '+(archive.burst_ids||[]).length+' burst');
   const link=element('a',appText('Відкрити завантаження SAFE в ASF','Open SAFE download at ASF'));
   link.href=archive.url;link.target='_blank';link.rel='noopener noreferrer';
   item.append(name,info,link);list.append(item);
  }
  $('asf-full-slc-status').textContent=appText(
   'Архіви знайдено. Відкрийте посилання для завантаження через ASF / Earthdata. Доступ залежить від вашого облікового запису.',
   'Archives found. Open each link to download through ASF / Earthdata. Access depends on your account.');
 }catch(e){
  if(signature===JSON.stringify(window.sarvexMapGetCheckedProducts?.()||[]))$('asf-full-slc-status').textContent=e.message;
 }finally{button.disabled=!(window.sarvexMapGetCheckedProducts?.()||[]).length;}
};
function asfBurstSelectionKey(){return JSON.stringify({plan:$('asf-stack-plan').value.trim(),stack:$('asf-stack-index').value,epoch:$('asf-burst-epoch').value,burst:$('asf-burst-index').value});}
function asfBurstPayload(){const plan=JSON.parse($('asf-stack-plan').value);const stackIndex=Number($('asf-stack-index').value),epochIndex=Number($('asf-burst-epoch').value),burstIndex=Number($('asf-burst-index').value);if(!Number.isInteger(stackIndex)||!Number.isInteger(epochIndex)||!Number.isInteger(burstIndex)||stackIndex<0||epochIndex<0||burstIndex<0)throw new Error('Оберіть стек, повну епоху та burst.');return {plan,stack_index:stackIndex,epoch_index:epochIndex,burst_index:burstIndex};}
function clearAsfBurstPreview(){state.asfBurstPreview=null;$('asf-burst-preview').hidden=true;$('asf-burst-confirm').checked=false;updateAsfBurstSubmit();}
function updateAsfBurstOptions(){
 const epochsField=$('asf-burst-epoch'),burstsField=$('asf-burst-index'),oldEpoch=epochsField.value,oldBurst=burstsField.value;
 let plan,stack;
 try{plan=JSON.parse($('asf-stack-plan').value);stack=plan.stacks?.[Number($('asf-stack-index').value)];}catch{}
 const epochs=(stack?.epochs||[]).map((epoch,index)=>({epoch,index})).filter(({epoch})=>epoch.complete_burst_set===true&&!(epoch.missing_full_burst_ids||[]).length);
 const epochOptions=epochs.map(({epoch,index})=>{const option=element('option',`${epoch.acquired_at||epoch.acquisition_id||`${appText('Епоха','Epoch')} ${index}`} · ${epoch.acquisition_id||`#${index}`}`);option.value=String(index);return option;});
 if(!epochOptions.length){const option=element('option',stack?appText('Немає повних епох у цьому стеку','This stack has no complete epochs'):appText('Спершу підготуйте ASF plan','Prepare an ASF plan first'));option.value='';epochOptions.push(option);}
 epochsField.replaceChildren(...epochOptions);epochsField.disabled=!epochs.length;
 if(epochOptions.some(option=>option.value===oldEpoch))epochsField.value=oldEpoch;
 else if(epochOptions.length)epochsField.value=epochOptions[0].value;
 const epoch=epochs.find(({index})=>String(index)===epochsField.value)?.epoch;
 const products=new Map((plan?.burst_products||[]).map(item=>[item.granule_id,item]));
 const burstOptions=(epoch?.granule_ids||[]).map((granuleId,index)=>{const item=products.get(granuleId);const label=item?`${item.full_burst_id} · ${granuleId}`:granuleId;const option=element('option',label);option.value=String(index);return option;});
 if(!burstOptions.length){const option=element('option',epoch?appText('У епохи немає burst для вибору','The epoch has no selectable bursts'):appText('Спершу оберіть повну епоху','Choose a complete epoch first'));option.value='';burstOptions.push(option);}
 burstsField.replaceChildren(...burstOptions);burstsField.disabled=!epoch?.granule_ids?.length;
 if(burstOptions.some(option=>option.value===oldBurst))burstsField.value=oldBurst;
 else if(burstOptions.length)burstsField.value=burstOptions[0].value;
 $('asf-burst-preflight').disabled=!epoch?.granule_ids?.length||state.queueFailed;
 clearAsfBurstPreview();
}
function updateAsfBurstSubmit(){const preview=state.asfBurstPreview;const current=asfBurstSelectionKey();const ready=Boolean(preview&&preview.selection===current&&!state.queueFailed);$('asf-burst-confirm').disabled=!ready;if(!ready)$('asf-burst-confirm').checked=false;$('asf-burst-submit').disabled=!(ready&&$('asf-burst-confirm').checked);}
function asfStackSearchSignature(){return JSON.stringify({fileType:$('asf-file-type').value,frames:window.sarvexSelectedFrames?.()||[],groupId:$('asf-group-id').value.trim().toUpperCase(),slcPolarization:$('asf-slc-polarization').value,aoi:$('asf-stack-aoi').value.trim(),points:$('asf-stack-points').value.trim(),start:$('asf-stack-start').value,end:$('asf-stack-end').value,direction:$('asf-stack-direction').value,polarization:$('asf-stack-polarization').value,max:$('asf-stack-max-products').value,relativeOrbits:window.sarvexSelectedOrbits?.()||null,platforms:[...document.querySelectorAll('.asf-platform:checked')].map(x=>x.value),subswaths:[...document.querySelectorAll('.asf-subswath:checked')].map(x=>x.value)});}
function invalidateAsfSearch(keepSwaths=false){
 window.sarvexInvalidateOrbitChoices?.();invalidateFullSlcResults();
 if(state.asfSearchQueryKey===null&&!state.asfCatalogueSaved&&!state.asfFilteredCache)return;
 if(asfStackSearchSignature()===state.asfSearchQueryKey)return;
 state.asfSearchQueryKey=null;state.asfStackPreview=null;state.asfFilteredCache=Boolean(keepSwaths);
 $('asf-stack-preview').hidden=true;$('asf-stack-confirm').checked=false;
 if(state.generatedAsfPlan){$('asf-stack-plan').value='';state.generatedAsfPlan=false;}
 if(!keepSwaths)window.sarvexMapSetProducts?.([]);
 $('asf-stack-search-results').hidden=false;$('asf-stack-search-results').textContent=appText('Параметри пошуку змінилися. Повторіть пошук.','Search settings changed. Repeat the search.');
 state.asfCatalogueSummary=null;state.asfCatalogueSaved=false;$('asf-stack-picker-label').hidden=true;
 $('asf-return-to-search').hidden=true;$('asf-catalogue-details').hidden=true;updateAsfStackSubmit();updateAsfBurstOptions();
}
window.sarvexInvalidateSearch=invalidateAsfSearch;
function asfStackSearchQuery(fullSlc=false){const aoiText=$('asf-stack-aoi').value.trim(),pointsText=$('asf-stack-points').value.trim();if(Boolean(aoiText)===Boolean(pointsText))throw new Error('Намалюйте AOI або додайте контрольні точки.');const start=$('asf-stack-start').value,end=$('asf-stack-end').value;if(!window.sarvexValidCalendarDate?.(start)||!window.sarvexValidCalendarDate?.(end)||end<start)throw new Error('Вкажіть дійсний період РРРР-ММ-ДД.');const platforms=[...document.querySelectorAll('.asf-platform:checked')].map(x=>x.value),subswaths=[...document.querySelectorAll('.asf-subswath:checked')].map(x=>x.value);if(!platforms.length)throw new Error('Оберіть хоча б один супутник Sentinel-1.');if(!fullSlc&&!subswaths.length)throw new Error('Оберіть хоча б одну підсмугу IW.');if(pointsText)throw new Error('Оберіть прямокутник на карті.');let aoi=JSON.parse(aoiText);if(Array.isArray(aoi)){if(aoi.length!==4||!aoi.every(Number.isFinite))throw new Error('BBOX має бути [west,south,east,north].');const [w,s,e,n]=aoi;aoi={type:'Polygon',coordinates:[[[w,s],[e,s],[e,n],[w,n],[w,s]]]};}if(!window.sarvexMapIsRectangle?.(aoi))throw new Error('Вкажіть один прямокутник без отворів.');window.sarvexMapValidateRectangle?.(aoi);const area={aoi,reference_buffer_m:0};const query={...area,start,end,platforms,subswaths:fullSlc?['IW1','IW2','IW3']:subswaths,polarization:sarvexSearchChannel(),directions:$('asf-stack-direction').value==='BOTH'?['ASCENDING','DESCENDING']:[$('asf-stack-direction').value],max_products:Number($('asf-stack-max-products').value)};const group=$('asf-group-id').value.trim().toUpperCase();if(group&&!/^[A-Z0-9_]{1,100}$/.test(group))throw new Error('Group ID має містити лише літери, цифри та підкреслення.');if(group)query.group_id=group;if(fullSlc){const frames=window.sarvexSelectedFrames?.()||[];if(frames.length)query.frame_numbers=frames;query.slc_polarization=$('asf-slc-polarization').value;if(query.slc_polarization!=='ANY')query.polarization=query.slc_polarization.split('+')[0];}const orbits=window.sarvexSelectedOrbits?.();if(orbits)query.relative_orbits=orbits;return query;}
async function searchAsfStack(){window.sarvexRequireOrbit?.();const query=asfStackSearchQuery(),signature=asfStackSearchSignature();const response=await api('/api/asf-stacks/search',{query});$('asf-search-phase').textContent=appText('Показуємо результати…','Displaying results…');await new Promise(resolve=>setTimeout(resolve,0));if(signature!==asfStackSearchSignature())throw new Error('Параметри пошуку змінилися. Повторіть пошук.');state.asfFilteredCache=false;$('asf-stack-plan').value=response.plan?JSON.stringify(response.plan):'';$('asf-stack-index').value='0';$('asf-stack-confirm').checked=false;state.asfStackPreview=null;state.asfSearchQueryKey=signature;state.generatedAsfPlan=Boolean(response.plan);$('asf-stack-preview').hidden=true;$('asf-stack-search-results').hidden=false;renderAsfCatalogueSummary(response.summary);window.sarvexMapSetProducts?.(response.products);const picker=$('asf-stack-select');picker.replaceChildren();for(const stack of response.summary.stacks||[]){const option=element('option',`${stack.platform} · ${stack.direction} · R${stack.relative_orbit} · ${stack.subswath} · ${stack.polarization} · ${stack.epoch_count} дат`);option.value=stack.stack_index;picker.append(option);}picker.disabled=!picker.options.length;if(response.summary.stacks?.length)picker.value='0';updateAsfBurstOptions();window.sarvexProjectDiscovery?.(query,response);updateAsfStackSubmit();const good=response.summary.catalogue_complete&&response.summary.metadata_valid&&response.summary.plan_status==='PREPARED_METADATA_ONLY';const summary=response.summary;message(good?'ASF повернув повний burst-каталог і metadata-only plan. Завантаження ще не починалось.':!summary.catalogue_complete?'Каталог ASF неповний. Footprints показано, але створення plan і завантаження заблоковані.':!summary.metadata_valid?(window.sarvexCatalogueProblem?.(summary)||'Метадані ASF не пройшли перевірку. Планування заблоковано.'):'Результати ASF показано, але coverage або структура блокують preflight. Дані не завантажувались.',!good);}
function updateAsfStackSubmit(){updateAsfStackPresentation();const preview=state.asfStackPreview;const current=$('asf-stack-plan').value.trim()+'\0'+$('asf-stack-index').value;if(preview&&preview.selection===current&&preview.privateRuntime&&$('asf-stack-confirm').checked&&!state.queueFailed){$('asf-stack-submit').disabled=false;}else $('asf-stack-submit').disabled=true;}
 let asfSearchPending=false;
 $('asf-stack-search').onclick=async()=>{
   if(asfSearchPending)return;
   const button=$('asf-stack-search'),progress=$('asf-search-progress'),started=Date.now();
   asfSearchPending=true;button.disabled=true;button.classList.add('is-loading');button.setAttribute('aria-busy','true');
   progress.hidden=false;
   const tick=()=>{$('asf-search-elapsed').textContent=`${Math.floor((Date.now()-started)/1000)} s`;};
   $('asf-search-phase').textContent=appText('Очікуємо каталог ASF…','Waiting for the ASF catalogue…');tick();
   const timer=setInterval(tick,1000);
   try{
     await searchAsfStack();
     const panel=$('asf-results-panel'),side=panel?.closest('.search-side');
     if(panel&&side){panel.open=true;side.scrollTop+=panel.getBoundingClientRect().top-side.getBoundingClientRect().top;}
   }catch(error){message(error.message,true);}
   finally{clearInterval(timer);progress.hidden=true;button.disabled=false;button.classList.remove('is-loading');button.removeAttribute('aria-busy');asfSearchPending=false;}
 };
$('asf-stack-select').onchange=()=>{$('asf-stack-index').value=$('asf-stack-select').value;state.asfStackPreview=null;$('asf-stack-preview').hidden=true;$('asf-stack-confirm').checked=false;updateAsfStackSubmit();updateAsfBurstOptions();window.sarvexProjectSelectionChanged?.();};
for(const control of document.querySelectorAll('#asf-stack-aoi,#asf-stack-points,#asf-stack-start,#asf-stack-end,#asf-stack-direction,#asf-stack-polarization,#asf-stack-max-products,#asf-stack-relative-orbit,#asf-desc-orbit,.asf-platform,.asf-subswath')){control.addEventListener('input',()=>{invalidateAsfSearch(control.classList.contains('asf-subswath'));window.sarvexProjectSearchDraftChanged?.();});control.addEventListener('change',()=>{invalidateAsfSearch(control.classList.contains('asf-subswath'));window.sarvexProjectSearchDraftChanged?.();});}
$('asf-stack-plan').oninput=()=>{state.asfCatalogueSaved=false;state.asfStackPreview=null;$('asf-stack-preview').hidden=true;updateAsfStackSubmit();updateAsfBurstOptions();};
$('asf-stack-index').oninput=()=>{state.asfStackPreview=null;$('asf-stack-preview').hidden=true;updateAsfStackSubmit();updateAsfBurstOptions();window.sarvexProjectSelectionChanged?.();};
$('asf-stack-confirm').onchange=updateAsfStackSubmit;
$('asf-burst-epoch').onchange=()=>clearAsfBurstPreview();$('asf-burst-index').onchange=()=>clearAsfBurstPreview();$('asf-burst-confirm').onchange=updateAsfBurstSubmit;
$('asf-stack-preflight').onclick=async()=>{try{if(window.sarvexFlushProjectSave&&!await window.sarvexFlushProjectSave())throw new Error('Чернетку проекту не збережено. Перевірте повідомлення перед запуском.');const payload=asfStackPayload();const result=await api('/api/asf-stacks/preflight',payload);const summary={status:result.status,stack_key:result.stack_key,direction:result.direction,relative_orbit:result.relative_orbit,subswath:result.subswath,polarization:result.polarization,epoch_count:result.epoch_count,catalogued_burst_bytes:result.catalogued_burst_bytes,unknown_size_count:result.unknown_size_count,configured_limits:result.configured_limits,private_runtime:result.private_runtime,network_started:result.network_started,epochs:(result.epochs||[]).map(item=>({epoch_index:item.epoch_index,acquisition_id:item.acquisition_id,granule_ids:item.granule_ids,parent_slc_ids:item.parent_slc_ids,catalogued_burst_bytes:item.catalogued_burst_bytes,catalogue_footprint_coverage_only:item.catalogue_footprint_coverage_only}))};$('asf-stack-preview').hidden=false;$('asf-stack-preview').textContent=JSON.stringify(summary,null,2);state.asfStackPreview={selection:$('asf-stack-plan').value.trim()+'\0'+$('asf-stack-index').value,projectRevision:window.sarvexGetProjectRevision?.(),privateRuntime:result.private_runtime?.available===true};updateAsfStackSubmit();message(result.private_runtime?.available?'ASF stack перевірено; мережевий запит ще не починався.':'Вибір перевірено, але приватний ASF runtime відсутній. Завдання не буде поставлено в чергу.',!result.private_runtime?.available);}catch(e){state.asfStackPreview=null;$('asf-stack-preview').hidden=true;updateAsfStackSubmit();message(e.message,true);}};
$('asf-stack-submit').onclick=async()=>{const button=$('asf-stack-submit');button.disabled=true;try{if(!$('asf-stack-confirm').checked)throw new Error('Поставте підтвердження для показаного ASF stack selection.');if(window.sarvexFlushProjectSave&&!await window.sarvexFlushProjectSave())throw new Error('Чернетку проекту не збережено. Перевірте повідомлення перед запуском.');const payload=asfStackPayload();const current=$('asf-stack-plan').value.trim()+'\0'+$('asf-stack-index').value;if(!state.asfStackPreview||state.asfStackPreview.selection!==current||!state.asfStackPreview.privateRuntime)throw new Error('Спершу перевірте поточний plan і наявність приватного runtime.');await api('/api/asf-stacks',{...payload,confirm_download:true,keep_files:$('asf-stack-keep-files').checked,label:$('asf-stack-label').value,project_id:window.sarvexActiveProjectId||undefined,project_revision:state.asfStackPreview.projectRevision});message('Підтверджений ASF стек додано до локальної черги.');$('asf-stack-confirm').checked=false;await refresh();}catch(e){message(e.message,true);}finally{updateAsfStackSubmit();}};
$('asf-burst-preflight').onclick=async()=>{try{if(window.sarvexFlushProjectSave&&!await window.sarvexFlushProjectSave())throw new Error('Чернетку проекту не збережено. Перевірте повідомлення перед запуском.');const payload=asfBurstPayload(),selection=asfBurstSelectionKey();const result=await api('/api/asf-bursts/preflight',payload);if(selection!==asfBurstSelectionKey())throw new Error('Вибір burst змінився під час перевірки. Повторіть preflight.');const summary={status:result.status,granule_id:result.granule_id,source_url:result.source_url,scope:result.scope,catalogued_sample_bytes_hint:result.catalogued_sample_bytes_hint,same_filesystem:result.same_filesystem,disk_checks:result.disk_checks,limits:result.limits,auth_checked:result.auth_checked,network_access_checked:result.network_access_checked,network_started:result.network_started,single_burst_safe:result.single_burst_safe,full_stack_assembly_runtime:result.full_stack_assembly_runtime};$('asf-burst-preview').hidden=false;$('asf-burst-preview').textContent=JSON.stringify(summary,null,2);state.asfBurstPreview={selection,projectRevision:window.sarvexGetProjectRevision?.(),granuleId:result.granule_id};updateAsfBurstSubmit();message(appText(`Перевірено ${result.granule_id}. Мережевий запит ще не починався; підтвердіть лише цей burst.`,`Validated ${result.granule_id}. No network request has started; confirm this burst only.`));}catch(e){clearAsfBurstPreview();message(e.message,true);}};
$('asf-burst-submit').onclick=async()=>{const button=$('asf-burst-submit');button.disabled=true;try{if(!$('asf-burst-confirm').checked)throw new Error('Підтвердьте завантаження вибраного burst.');if(window.sarvexFlushProjectSave&&!await window.sarvexFlushProjectSave())throw new Error('Чернетку проекту не збережено. Перевірте повідомлення перед запуском.');const current=asfBurstSelectionKey();if(!state.asfBurstPreview||state.asfBurstPreview.selection!==current)throw new Error('Спершу повторіть preflight для поточного burst.');const payload=asfBurstPayload();await api('/api/asf-bursts',{...payload,confirm_download:true,label:$('asf-burst-label').value,project_id:window.sarvexActiveProjectId||undefined,project_revision:state.asfBurstPreview.projectRevision});clearAsfBurstPreview();message(appText('Підтверджений один burst SAFE додано до локальної черги. Він не є повною епохою або стеком.','The confirmed single-burst SAFE download was added to the local queue. It is not a complete epoch or stack.'));await refresh();}catch(e){message(e.message,true);}finally{updateAsfBurstSubmit();}};
$('preflight').onclick=async()=>{try{const specification=normalizePointIds($('use-json').checked?JSON.parse($('specification').value):buildSpec());const plan=await preflightSpecification(specification);message(plan.ready?'Передзапускова перевірка пройдена.':`План заблоковано: ${plan.blocking_issues.map(x=>x.code).join(', ')}`,!plan.ready);}catch(e){message(e.message,true);}};
$('job-form').onsubmit=async event=>{event.preventDefault();$('submit').disabled=true;message('');try{if(window.sarvexFlushProjectSave&&!await window.sarvexFlushProjectSave())throw new Error('Чернетку проекту не збережено. Перевірте повідомлення перед запуском.');const projectRevision=window.sarvexGetProjectRevision?.();let specification=normalizePointIds($('use-json').checked?JSON.parse($('specification').value):buildSpec());let decisionRecord=window.sarvexCollectDecisionProvenance?.(specification);const plan=await preflightSpecification(specification);if(!plan.ready){const error=new Error('Передзапускова перевірка заблокувала задачу: '+plan.blocking_issues.map(x=>x.code).join(', '));error.preflight=plan;throw error;};specification=plan.normalized_specification;const protocolId=$('validation-protocol-id').value.trim(),policyText=$('validation-policy-input').value.trim(),planText=$('validation-plan-input').value.trim(),bindRequested=$('preregister-validation').checked;if(bindRequested){if(!protocolId||!policyText||!planText)throw new Error('Для preregistration заповніть Protocol ID, policy та observation plan.');if(specification.validation_protocol)throw new Error('Цей JSON уже має validation protocol; повторне прив’язування заборонене.');const bound=await api('/api/validation-protocol/bind',{specification,protocol_id:protocolId,policy:JSON.parse(policyText),plan:JSON.parse(planText)});specification=bound.normalized_specification;$('specification').value=JSON.stringify(specification,null,2);$('use-json').checked=true;$('preregister-validation').checked=false;decisionRecord={schema_version:'sarvex-parameter-decisions/2',policy_version:GUIDANCE_POLICY_VERSION,mode:'advanced',entries:[{parameter:'job_specification',selected_value:null,source:'advanced_json',basis_code:'PREREGISTERED_JSON_SPEC'}]};$('preflight-summary').textContent=JSON.stringify({ready:true,validation_protocol:bound.validation_protocol,inventory:plan.inventory,resource_estimate:plan.resource_estimate},null,2);}const created=await api('/api/jobs',{specification,label:$('label').value,project_id:window.sarvexActiveProjectId||undefined,project_revision:projectRevision,decision_provenance:decisionRecord});message(specification.validation_protocol?'Candidate із preregistered protocol додано до локальної черги.':'Exploratory candidate додано до черги; для numerical comparison його потрібно запустити з protocol, прив’язаним наперед.');await refresh();return created;}catch(e){message(e.message,true);if(event.sarvexThrow)throw e;}finally{$('submit').disabled=state.queueFailed;}};
$('inspect').onclick=async()=>{try{const input=$('input').value.trim(),format=$('format').value,data=await api('/api/inspect',{input,input_format:format});$('input-summary').textContent=`${data.dates.length} епох · ${data.shape[0]} інтерферограм · ${data.shape[1]} × ${data.shape[2]} пікселів · ${data.time_basis}`;const previous=$('ref-epoch').value,placeholder=element('option','Оберіть епоху');placeholder.value='';placeholder.disabled=true;placeholder.selected=true;$('ref-epoch').replaceChildren(placeholder,...data.dates.map(date=>{const option=element('option',date);option.value=date;return option;}));$('ref-epoch').value=data.dates.includes(previous)?previous:'';state.guidanceInputSignature=JSON.stringify({input,format});state.guidanceApplied={};state.decisionTouched.clear();renderSbasGuidance(data.guidance);message('Заголовок прочитано. Перегляньте джерела підказок і оберіть параметри явно.');window.sarvexProjectConfigurationChanged?.();}catch(e){message(e.message,true);}};
$('inspect-ps').onclick=async()=>{try{const input=$('input').value.trim(),data=await api('/api/inspect',{input,kind:'ps'});state.psGuidanceSignature=JSON.stringify({input,kind:'ps'});state.psGuidanceApplied={};state.decisionTouched.clear();renderPsGuidance(data.guidance);message('Заголовки PS прочитано без сканування фазових значень. Перегляньте ресурсну рекомендацію та виберіть reference ID незалежно.');window.sarvexProjectConfigurationChanged?.();}catch(e){message(e.message,true);}};
let browserProjectMode=false, directoryRequest=0, directoryEdit=0, selectingProject=false;
async function browse(callback,{directory=false,project=false}={}){
 state.browserSelect=callback;browserProjectMode=project;selectingProject=false;
 $('select-directory').hidden=!directory;
 $('select-directory').textContent=project?'Відкрити проект з цієї теки':'Вибрати цю теку';
 $('file-browser-title').textContent=project?'Відкрити проект SARVEX':'Вибрати локальні дані';
 $('file-browser-hint').hidden=!project;
 $('file-browser-hint').textContent=project?'Виберіть теку, у якій є sarvex-project.json. Можна вставити шлях у поле вище.':'';
 $('file-browser-status').hidden=true;
 $('directory').value=state.directory||'';
 $('file-dialog').showModal();
 try { await openDirectory(state.directory,{initial:true}); }
 catch(error){ if(project)await openDirectory('',{initial:true});else throw error; }
}
window.sarvexBrowseDirectory=callback=>browse(callback,{directory:true});
window.sarvexBrowseProject=callback=>browse(callback,{directory:true,project:true});
window.sarvexBrowseFile=callback=>browse(callback);
async function selectProjectFolder(path){
 if(selectingProject)return;
 path=path.trim().replace(/^"(.*)"$/, '$1');
 const status=$('file-browser-status');
 if(!path){status.hidden=false;status.textContent='Вкажіть шлях до теки проекту.';return;}
 selectingProject=true;status.hidden=false;status.textContent='Відкриваємо проект…';
 ++directoryRequest;
 $('select-directory').disabled=true;
 try{
  await state.browserSelect(path);
  $('file-dialog').close();
 }catch(error){
  status.textContent=/not a SARVEX project|not a directory|No such file|cannot find|inaccessible/i.test(error.message)
   ?'У вибраній теці немає sarvex-project.json або шлях недоступний. Виберіть теку проекту.'
   :'Не вдалося відкрити проект: '+error.message;
 }finally{selectingProject=false;$('select-directory').disabled=false;}
}
async function openDirectory(directory){
 const request=++directoryRequest, edit=directoryEdit;
 const data=await api('/api/files?directory='+encodeURIComponent(directory||'')+(browserProjectMode?'&projects_only=true':''));
 if(request!==directoryRequest)return;
 state.directory=data.directory;if(edit===directoryEdit)$('directory').value=data.directory;
 $('parent-directory').disabled=!data.parent||data.parent===data.directory;
 $('parent-directory').title='На батьківську теку';
 $('parent-directory').onclick=()=>{if(data.parent!==data.directory)openDirectory(data.parent).catch(e=>message(e.message,true));};
 const list=$('file-list');list.replaceChildren();
 for(const item of data.entries){
  const row=element('div',undefined,'file');
  if(browserProjectMode){
   const navigate=()=>openDirectory(item.path).catch(e=>message(e.message,true));
   const choose=()=>selectProjectFolder(item.path);
   row.append(button((item.directory?'▸  ':'·  ')+item.name,item.directory?navigate:choose));
   if(item.is_project)row.append(button('Відкрити проект',choose));
  }else{
   const choose=()=>{state.browserSelect(item.path);$('file-dialog').close();};
   row.append(button((item.directory?'▸  ':'·  ')+item.name,item.directory?()=>openDirectory(item.path):choose));
   if(item.directory&&!$('select-directory').hidden)row.append(button('Вибрати',choose));
   else if(!item.directory)row.append(element('span',format(item.bytes/1024/1024,1)+' MB','hint'));
  }
  list.append(row);
 }
 if(data.drives.length){$('drives').hidden=false;$('drives').replaceChildren(...data.drives.map(d=>{const e=element('option',d);e.value=d;return e;}));const drive=data.drives.find(d=>data.directory.toLowerCase().startsWith(d.toLowerCase()));if(drive)$('drives').value=drive;}
}
$('choose-input').onclick=()=>browse(path=>{$('input').value=path;}).catch(e=>message(e.message,true));
$('choose-dem').onclick=()=>browse(path=>{$('dem').value=path;}).catch(e=>message(e.message,true));
$('add-correction').onclick=()=>browse(path=>{$('corrections').value+=($('corrections').value?'\n':'')+path;}).catch(e=>message(e.message,true));
$('directory').oninput=()=>{directoryEdit++;};
$('open-directory').onclick=()=>openDirectory($('directory').value).catch(e=>message(e.message,true));$('directory').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();$('open-directory').click();}};
$('select-directory').onclick=()=>{if(browserProjectMode){selectProjectFolder($('directory').value);return;}state.browserSelect(state.directory);$('file-dialog').close();};$('close-dialog').onclick=()=>$('file-dialog').close();$('drives').onchange=()=>openDirectory($('drives').value).catch(e=>message(e.message,true));
 function renderAcquisitions(){$('acquisitions').replaceChildren();state.acquisitions.forEach((item,index)=>{const row=element('div',undefined,'acquisition');row.append(element('p',item.safe),element('p',item.orbit?'Орбіта: '+item.orbit:'Орбіта з SAFE або окремий EOF'));const actions=element('div',undefined,'acquisition-actions');actions.append(button('Вибрати EOF',()=>browse(path=>{item.orbit=path;invalidateSafeGuidance();renderAcquisitions();})),button('Прибрати',()=>{state.acquisitions.splice(index,1);invalidateSafeGuidance();renderAcquisitions();}));row.append(actions);$('acquisitions').append(row);});}
function invalidateSafeGuidance(){if(!state.safeGuidance)return;state.safeGuidance=null;state.safeGuidanceApplied={};state.safeGuidanceSignature=null;renderSafeGuidance(null);}
window.sarvexGetAcquisitions=()=>state.acquisitions.map(item=>({safe:item.safe,orbit:item.orbit||''}));
window.sarvexSetAcquisitions=items=>{state.acquisitions=Array.isArray(items)?items.map(item=>({safe:item.safe,orbit:item.orbit||''})):[];renderAcquisitions();};
$('add-safe').onclick=()=>browse(path=>{if(!state.acquisitions.some(x=>x.safe===path)){state.acquisitions.push({safe:path});invalidateSafeGuidance();renderAcquisitions();}},{directory:true}).catch(e=>message(e.message,true));
function productOptions(kind){const values=[];for(const job of state.jobs){if(job.state!=='COMPLETED'||!['ps','sbas','safe_ps','safe_sbas','scene_ps','scene_sbas'].includes(job.kind))continue;for(const [index,product] of (job.result?.products||[]).entries()){if(product.kind!==kind)continue;values.push({value:`${job.id}:${index}`,label:`${job.label} · ${job.kind.toUpperCase()} → ${kind.toUpperCase()} #${index} · ${new Date(job.created_utc).toLocaleString('uk-UA')}`});}}return values;}
function planTemplate(kind){return kind==='sbas'?{schema_version:'insar-sbas-observation-plan/1',plan_id:'frozen-sbas-plan',grid_id:'PASTE_GRID_SHA256',pixels:[[0,0],[0,1]],reference_pixel:[0,0],reference_date:'YYYY-MM-DD'}:{schema_version:'insar-observation-plan/1',plan_id:'frozen-ps-plan',point_ids:['100','101'],reference_point_id:'100',reference_date:'YYYY-MM-DD'};}
function validationProductKind(){const kind=$('kind').value;return kind.endsWith('_ps')||kind==='ps'?'ps':'sbas';}
function refreshValidationPlan(force=false){const area=$('validation-plan-input');if(!area)return;const template=JSON.stringify(planTemplate(validationProductKind()),null,2);if(force||!area.value||area.dataset.autofill===area.value){area.value=template;area.dataset.autofill=template;}}
function updateComparisonSelections(){
 const candidate=$('comparison-candidate'),reference=$('comparison-reference');
 const currentCandidate=candidate.value,currentReference=reference.value;
 const all=[...productOptions('ps'),...productOptions('sbas')];
 candidate.replaceChildren(...all.map(item=>{const option=element('option',item.label);option.value=item.value;return option;}));
 if(all.some(item=>item.value===currentCandidate))candidate.value=currentCandidate;
 const [candidateId,candidateIndex]=candidate.value?candidate.value.split(':'):[];
 const candidateJob=state.jobs.find(job=>job.id===candidateId);
 const candidateKind=candidateJob?.result?.products?.[Number(candidateIndex)]?.kind||null;
 const protocol=candidateJob?.validation_protocol||null;
 if(candidateKind==='ps'){
  const independent=element('option','Незалежний PS reference · descriptor JSON');independent.value='independent_ps_reference';reference.replaceChildren(independent);reference.value=independent.value;
  $('comparison-reference-label').textContent='Reference · незалежний PS';$('comparison-ps-reference').hidden=false;$('comparison-sbas-reference').hidden=true;
 }else if(candidateKind==='sbas'){
  const candidates=all.filter(item=>{const [id,index]=item.value.split(':');const job=state.jobs.find(job=>job.id===id);return id!==candidateId&&job?.result?.products?.[Number(index)]?.kind==='sbas';});
  const options=candidates.map(item=>{const option=element('option',item.label);option.value=item.value;return option;});
  const external=element('option','Незалежний SBAS · MintPy descriptor JSON');external.value='external_sbas_reference';options.push(external);reference.replaceChildren(...options);
  if(options.some(item=>item.value===currentReference))reference.value=currentReference;else if(candidates.length)reference.value=candidates[0].value;else reference.value=external.value;
  $('comparison-reference-label').textContent='Reference · native або MintPy';$('comparison-ps-reference').hidden=true;$('comparison-sbas-reference').hidden=reference.value!=='external_sbas_reference';
 }else{
  reference.replaceChildren();$('comparison-reference-label').textContent='Reference';$('comparison-ps-reference').hidden=true;$('comparison-sbas-reference').hidden=true;
 }
 const policy=$('comparison-policy'),plan=$('comparison-plan');
 if(protocol){policy.value=JSON.stringify(protocol.policy,null,2);policy.readOnly=true;plan.value=JSON.stringify(protocol.plan,null,2);plan.readOnly=true;$('comparison-protocol-hint').textContent=`Незмінний protocol ${protocol.protocol_id} · ${protocol.protocol_sha256}`;}
 else{policy.readOnly=false;plan.readOnly=false;$('comparison-protocol-hint').textContent='У candidate немає preregistered protocol. Запустіть новий candidate із зафіксованими policy та plan до старту.';}
 if(candidateKind){const template=JSON.stringify(planTemplate(candidateKind),null,2);if(!protocol&&(!plan.value||plan.dataset.autofill===plan.value)){plan.value=template;plan.dataset.autofill=template;}$('comparison-plan-hint').textContent=candidateKind==='ps'?'Для exploratory перегляду введіть point IDs і дату. Final comparison приймає тільки plan із protocol candidate.':'Для exploratory перегляду введіть grid_id, пікселі та дату. Final comparison приймає тільки plan із protocol candidate.';}
 else $('comparison-plan-hint').textContent='Оберіть завершений PS/SBAS продукт із prepared, SAFE або scene job.';
 const externalSbas=reference.value==='external_sbas_reference';
 const descriptorMissing=candidateKind==='ps'&&!$('comparison-reference-descriptor').value.trim()||externalSbas&&!$('comparison-sbas-reference-descriptor').value.trim();
 $('submit-comparison').disabled=state.queueFailed||!candidate.value||!reference.value||!protocol||descriptorMissing;
}
async function loadAsfStackIntoSafeForm(jobId,options={}){
 const method=options.method;
 const transfer=state.asfStackTransfer=(state.asfStackTransfer||0)+1, projectId=state.projectId;
 if(!['safe_ps','safe_sbas'].includes(method))throw new Error('Спершу явно оберіть SAFE → PS або SAFE → SBAS.');
 const report=await api('/api/asf-stacks/'+jobId+'/report');
 const guidance=await api('/api/asf-stacks/'+jobId+'/guidance?method='+encodeURIComponent(method));
 if(transfer!==state.asfStackTransfer||projectId!==state.projectId)return false;
 if(report.status!=='MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED'||!Array.isArray(report.epochs)||report.epochs.length<2)throw new Error('Задача не містить повного структурно перевіреного багатодатного SAFE стека.');
 if(!['IW1','IW2','IW3'].includes(report.subswath)||!['VV','VH','HH','HV'].includes(report.polarization))throw new Error('ASF stack report has invalid swath/polarization.');
 const epochs=[...report.epochs].sort((a,b)=>a.epoch_index-b.epoch_index);
 if(epochs.some((item,index)=>item.epoch_index!==index||typeof item.acquired_at!=='string'||typeof item.safe_path!=='string'||!item.safe_path.toUpperCase().endsWith('.SAFE')))throw new Error('ASF stack report має неповний або неупорядкований inventory SAFE.');
 state.acquisitions=epochs.map(item=>({safe:item.safe_path,orbit:''}));renderAcquisitions();
 $('project-asf-source').value=jobId;
 $('project-asf-epochs').value=JSON.stringify(epochs.map(item=>({id:item.acquisition_id,date:item.acquired_at.slice(0,10).replaceAll('-','')})));
 $('kind').value=method;updateKind();$('use-json').checked=false;$('specification').value='';
 $('label').value=(state.jobs.find(item=>item.id===jobId)?.label||'ASF стек')+' · '+(method==='safe_sbas'?'SAFE SBAS':'SAFE PS');
 $('reference-date').value='';$('sbas-connections').value='';$('coregistration').value='';
 const burstLists=epochs.map(item=>item.validation?.safe_structure?.annotation?.bursts);
 const indices=burstLists[0]?.map(b=>b.index);
 const validIndices=Array.isArray(indices)&&indices.length>0&&indices.every((v,i)=>v===i)&&
   burstLists.every(list=>Array.isArray(list)&&list.length===indices.length&&list.every((b,i)=>b.index===indices[i]));
 const bursts={};
 if(validIndices)for(const index of indices)bursts[index]=method==='safe_ps'?{parameters:{},points:{window:null,stride:[1,1]}}:{parameters:{}};
 $('bursts').value=JSON.stringify(bursts);
 if($('coreg-stage'))$('coreg-stage').value='';
 if($('pixel-roi'))$('pixel-roi').value='';
 state.safeGuidanceApplied={};state.safeGuidance=guidance;
 for(const recommendation of guidance.recommendations||[])if(recommendation.auto_apply)applySafeGuidanceRecommendation(recommendation,{silent:true});
 state.safeGuidanceSignature=JSON.stringify({method,acquisitions:state.acquisitions});
 renderSafeGuidance(guidance);$('preflight-summary').hidden=true;
 if(options.navigate!==false){$('job-form').scrollIntoView({behavior:'smooth',block:'start'});
 message('Знімки передано у форму без копіювання. Перевірте параметри обробки.');}
 window.sarvexProjectConfigurationChanged?.();
 $('job-form').dispatchEvent?.(new Event('change',{bubbles:true}));
 return true;
}
window.sarvexUseProjectStack=(jobId,method)=>loadAsfStackIntoSafeForm(jobId,{method,navigate:false});
function renderResultRuns(jobs){
 const picker=$('result-run-picker'),select=$('result-run-select');
 const completed=jobs.filter(job=>job.state==='COMPLETED'&&job.result?.products?.length);
 picker.hidden=!completed.length;
 const signature=JSON.stringify(completed.map(job=>[job.id,job.label,job.created_utc]));
 if(select.dataset.signature!==signature){
  select.dataset.signature=signature;
  select.replaceChildren(...completed.map(job=>{const option=element('option',job.label+' · '+new Date(job.created_utc).toLocaleString('uk-UA'));option.value=job.id;return option;}));
 }
 if(completed.some(job=>job.id===state.viewSnapshot?.jobId))select.value=state.viewSnapshot.jobId;
 select.onchange=()=>{const job=completed.find(item=>item.id===select.value);if(job)selectJob(job).catch(e=>message(e.message,true));};
}
const progressExpanded=new Map();
function workflowStepLabel(id,kind){
 const [name,burst]=id.split(':');
 const names={
  prepare:['Підготовка запуску','Prepare job'],orbits:['Підготовка точних орбіт','Prepare precise orbits'],
  safe:['Перевірка SAFE і параметрів','Check SAFE and parameters'],
  reference:['Підготовка опорної сцени','Prepare reference scene'],coreg:['Суміщення знімків','Co-register acquisitions'],
  sar_products:['Формування SAR-продуктів','Build SAR products'],stack_verify:['Перевірка SAR стеку','Verify SAR stack'],
  scene:['Обробка географічної сцени','Process geographic scene'],
  input:['Підготовка вхідних даних','Prepare inputs'],select:['Відбір PS-точок','Select PS points'],
  unwrap:['Розгортання фази','Unwrap phase'],estimate:['Оцінювання зміщень','Estimate displacement'],
  write:['Запис результатів','Write results'],invert:['Інверсія SBAS','SBAS inversion'],
  verify:['Перевірка результату','Verify output'],solve:['Обчислення InSAR','InSAR computation'],
  transfer:['Завантаження й підготовка ASF','Download and prepare ASF'],compare:['Порівняння продуктів','Compare products'],
  publish:['Завершення і збереження звіту','Finalize and save receipt']
 };
 const label=names[name]?appText(...names[name]):name;
 return burst===undefined?label:label+' · burst '+burst;
}
function workflowOperationLabel(stage){
 const names={
  VALIDATING_INPUT:['Перевірка входу','Validate input'],INVERTING:['Інверсія SBAS','SBAS inversion'],
  VERIFYING_OUTPUT:['Перевірка результату','Verify output'],PS_STACK_ADAPTER:['Підготовка PS стеку','Prepare PS stack'],
  selection_start:['Початок відбору PS','Start PS selection'],selection_iteration:['Ітерація відбору PS','PS selection iteration'],
  selection_crossfit:['Перехресна перевірка відбору','Selection cross-fit'],selection_null:['Оцінка нульової моделі','Null model estimation'],
  unwrap_start:['Початок розгортання','Start unwrapping'],unwrap_spacetime_links:['Часові зв’язки фази','Temporal phase links'],
  unwrap_spacetime_integrate:['Інтегрування фази','Phase integration'],estimation_start:['Оцінювання зміщень','Estimate displacement'],
  orbital_ramp:['Орбітальна поправка','Orbital correction'],atmospheric_model:['Атмосферна модель','Atmospheric model'],
  validate:['Перевірка PS стеку','Validate PS stack'],selection:['Відбір PS завершено','PS selection complete'],
  estimation:['Оцінювання завершено','Estimation complete'],compute_complete:['Обчислення завершено','Computation complete'],
  common_reference:['Підготовка опорної сцени','Prepare reference scene'],
  coregister_acquisition:['Суміщення знімків','Co-register acquisitions'],esd:['Оцінювання ESD','Estimate ESD'],
  esd_preflight:['Перевірка ESD','Check ESD'],esd_estimate:['Оцінювання ESD','Estimate ESD'],
  stack_interferogram:['Формування інтерферограм','Build interferograms'],hdf5_export:['Експорт HDF5','Export HDF5'],
  ps_amplitude_dispersion:['Оцінка дисперсії амплітуди','Estimate amplitude dispersion'],
  temporal_closure:['Перевірка часового замикання','Check temporal closure'],safe_stack_verify:['Перевірка SAR стеку','Verify SAR stack'],
  INSPECTING:['Огляд вхідних даних','Inspect input'],FINGERPRINTING:['Перевірка хешів','Hash inputs'],
  IMPORTING:['Імпорт даних','Import data'],
  input_cache:['Підготовка кешу','Prepare cache'],tile_completed:['Завершення плитки','Tile completed'],
  ASF_ASSET_TRANSFER_AND_OFFLINE_SAFE_ASSEMBLY:['Завантаження та складання SAFE','Download and assemble SAFE'],
  ASF_SINGLE_BURST_DOWNLOAD_AND_SAFE_VALIDATION:['Завантаження та перевірка burst','Download and verify burst']
 };
 if(names[stage])return appText(...names[stage]);
 if(stage?.startsWith('tile_')&&stage.includes('/'))return appText('Обробка плитки','Process tile')+' · '+workflowOperationLabel(stage.split('/').slice(1).join('/'));
 return stage?stage.replaceAll('_',' '):'';
}
function renderJobProgress(job){
 const workflow=job.progress?.workflow,complete=job.state==='COMPLETED';
 if(!workflow&&!complete)return null;
 const block=element('section',undefined,'job-progress workflow-progress');
 const overall=complete?100:Math.min(99,Math.floor((workflow?.overall_fraction||0)*100));
 const heading=element('div',undefined,'progress-heading');
 heading.append(element('strong',appText('Загальна готовність','Overall progress')),element('span',overall+'%'));
 const bar=document.createElement('progress');bar.max=100;bar.value=overall;bar.setAttribute('aria-label',appText('Загальна готовність','Overall progress'));
 block.append(heading,bar);
 if(!workflow?.steps?.length)return block;
 if(!complete&&workflow.operation){
  const op=element('div',undefined,'progress-operation');
  const fraction=workflow.operation_fraction;
  const known=typeof fraction==='number'&&Number.isFinite(fraction);
  const caption=element('div',undefined,'progress-heading');
  caption.append(element('span',workflowOperationLabel(workflow.operation)));
  if(known)caption.append(element('span',Math.round(fraction*100)+'%'));
  op.append(caption);
  if(known){const progress=document.createElement('progress');progress.max=100;progress.value=fraction*100;progress.setAttribute('aria-label',appText('Поточна операція','Current operation'));op.append(progress);}
  block.append(op);
 }
 const details=document.createElement('details');details.className='progress-details';
 details.open=progressExpanded.has(job.id)?progressExpanded.get(job.id):!complete;
 const summary=element('summary',appText('Етапи обробки','Processing stages'));
 summary.onclick=()=>progressExpanded.set(job.id,!details.open);
 const list=element('ol',undefined,'progress-steps');
 for(const step of workflow.steps){
  const status=complete?'done':step.state;
  const item=element('li',undefined,'progress-step '+status);
  const fraction=status==='done'?1:step.fraction;
  const known=typeof fraction==='number'&&Number.isFinite(fraction);
  const stopped=status==='active'&&['FAILED','CANCELLED','INTERRUPTED'].includes(job.state);
  const caption=element('div',undefined,'progress-heading');
  caption.append(element('span',workflowStepLabel(step.id,job.kind)));
  caption.append(element('span',known?Math.round(fraction*100)+'%':stopped?appText('Зупинено','Stopped'):status==='active'?appText('Виконується','Running'):appText('Очікує','Pending')));
  item.append(caption);
  if(known||status==='active'){
   const progress=document.createElement('progress');progress.max=100;
   if(known)progress.value=fraction*100;
   if(stopped&&!known)progress.value=0;
   progress.setAttribute('aria-label',workflowStepLabel(step.id,job.kind));item.append(progress);
  }
  list.append(item);
 }
 details.append(summary,list);block.append(details);
 block.append(element('small',appText('Загальна оцінка надає кожному етапу однакову вагу.','Overall progress gives each stage equal weight.'),'progress-note'));
 return block;
}
function renderJobs(){
 const root=$('jobs');
 const jobs=state.jobs.filter(job=>!window.sarvexRunHidden(job.id)&&
  (!state.projectId||job.project_id===state.projectId||state.projectRunIds.has(job.id)));
 $('job-count').textContent=jobs.length;
 renderResultRuns(jobs);
 if(window.sarvexWorkspaceGetStage?.()==='processing'){root.replaceChildren();return;}
 if(!jobs.length){root.replaceChildren(element('div','У цього проекту ще немає запусків.','empty'));return;}
 root.replaceChildren();
 for(const job of jobs){
  const row=element('div',undefined,'job'),top=element('div',undefined,'job-top');
  top.append(element('span',job.label,'job-name'),element('span',labels[job.state]||job.state,'job-state '+job.state));
  row.append(top,element('div',job.kind.toUpperCase()+' · '+new Date(job.created_utc).toLocaleString('uk-UA'),'job-info'));
  if(job.kind==='comparison'&&job.result?.comparison_report){const report=job.result.comparison_report;row.append(element('div',report.profile+' · '+report.decision,'job-info'));}
  if(job.kind==='asf_stack'&&job.result?.asf_stack_report){const report=job.result.asf_stack_report;row.append(element('div','ASF · '+report.epoch_count+' епох · '+report.status,'job-info'));}
  if(job.kind==='asf_burst'&&job.result?.asf_burst_report){const report=job.result.asf_burst_report;row.append(element('div',`ASF · ${report.granule_id} · ${report.scope}`,'job-info'));}
  if(job.decision_provenance?.entries?.length){const details=document.createElement('details'),summary=document.createElement('summary'),pre=document.createElement('pre');details.className='job-decisions';summary.textContent=appText('Походження параметрів','Parameter provenance');pre.textContent=JSON.stringify({sha256:job.decision_provenance_sha256,...job.decision_provenance},null,2);details.append(summary,pre);row.append(details);}
  const workflowProgress=renderJobProgress(job);
  if(workflowProgress)row.append(workflowProgress);
  if(!workflowProgress&&['RUNNING','CANCELLING'].includes(job.state)){
   const p=job.progress||{},block=element('div',undefined,'job-progress');
   const stage=p.stage||'STARTING';
   const names={STARTING:'Підготовка',VALIDATING_INPUT:'Перевірка входу',INVERTING:'Інверсія SBAS',VERIFYING_OUTPUT:'Перевірка результату',PS_STACK_ADAPTER:'Підготовка PS стеку',validate:'Перевірка входу',unwrap:'Розгортання фази',estimation:'Оцінювання',orbital_ramp:'Орбітальна поправка',atmospheric_model:'Атмосферна модель',compute_complete:'Завершення обчислень'};
   const fraction=p.total_pixels>0?p.completed_pixels/p.total_pixels:p.total_points>0?p.completed_points/p.total_points:p.total_epochs>0?p.completed_epochs/p.total_epochs:p.fraction;
   const known=typeof fraction==='number'&&Number.isFinite(fraction);
   const percent=known?Math.round(Math.max(0,Math.min(1,fraction))*100):null;
   const caption=element('div',(names[stage]||stage)+(known?' · '+percent+'%':''),'job-info');
   const bar=document.createElement('progress');bar.max=100;
   if(known)bar.value=percent;
   bar.setAttribute('aria-label',appText('Прогрес поточного етапу','Current stage progress'));
   block.append(caption,bar);row.append(block);
  }
  if(job.error)row.append(element('p',job.error.message||job.error.code,'job-error'));
  const actions=element('div',undefined,'job-actions');actions.append(button('Журнал',()=>selectLog(job.id)));
  if(job.state==='COMPLETED'){if(job.kind==='comparison')actions.append(button('Відкрити звіт',()=>viewComparisonReport(job.id),'secondary'));else if(job.kind==='asf_stack'){actions.append(button('Відкрити ASF звіт',()=>viewAsfStackReport(job.id),'secondary'));actions.append(button('Передати SAFE у PS',()=>loadAsfStackIntoSafeForm(job.id,{method:'safe_ps'}),'secondary'));actions.append(button('Передати SAFE у SBAS',()=>loadAsfStackIntoSafeForm(job.id,{method:'safe_sbas'}),'secondary'));}else if(job.kind==='asf_burst')actions.append(button('Відкрити звіт одного burst',()=>viewAsfBurstReport(job.id),'secondary'));else actions.append(button('Відкрити результат',()=>selectJob(job),'secondary'));}
  if(job.resume_available)actions.append(button('Продовжити',async()=>{await api('/api/jobs/'+job.id+'/resume',{});await refresh();},'secondary'));
  if(['QUEUED','RUNNING'].includes(job.state))actions.append(button(appText('Перервати','Interrupt'),async()=>{await api('/api/jobs/'+job.id+'/cancel',{});await refresh();},'secondary'));
  if(!job.remove_requested)actions.append(button(appText('Видалити запуск','Remove run'),async()=>{
   const question=['QUEUED','RUNNING','CANCELLING'].includes(job.state)
    ?appText('Перервати й прибрати запуск зі списку? Файли та результати залишаться.','Interrupt and remove this run from the list? Files and results will be retained.')
    :appText('Прибрати запуск зі списку? Файли та результати залишаться.','Remove this run from the list? Files and results will be retained.');
   if(!window.confirm(question))return;
   await window.sarvexRemoveRun({id:job.id,active:['QUEUED','RUNNING','CANCELLING'].includes(job.state)});await refresh();
  },'secondary'));
  row.append(actions);root.append(row);
 }
}async function refresh(){if(state.stopped)return;try{const data=await api('/api/jobs');jobsOnline=true;state.jobs=data.jobs;window.sarvexCartJobsUpdated?.(data.jobs);state.queueFailed=data.queue_status?.state==='FAILED';if(state.queueFailed){$('submit').disabled=true;$('engine-state').textContent=window.sarvexT?.('Чергу зупинено через помилку','Queue stopped due to an error')??'Чергу зупинено через помилку';message((data.queue_status.error?.message||'Черга недоступна')+'. Перезапустіть застосунок після усунення причини.',true);}$('asf-burst-preflight').disabled=state.queueFailed||$('asf-burst-epoch').disabled||$('asf-burst-index').disabled;updateComparisonSelections();updateAsfStackSubmit();updateAsfBurstSubmit();renderJobs();if(state.logJobId)await refreshLog();}catch(e){jobsOnline=false;message(e.message,true);}}
window.sarvexRefresh=refresh;
async function viewAsfStackReport(jobId){const report=await api('/api/asf-stacks/'+jobId+'/report');$('comparison-report-title').textContent='ASF stack · '+report.epoch_count+' епох · '+report.status;$('comparison-report').textContent=JSON.stringify(report,null,2);$('comparison-report-title').scrollIntoView({behavior:'smooth',block:'center'});}async function viewAsfBurstReport(jobId){const report=await api('/api/asf-bursts/'+jobId+'/report');$('comparison-report-title').textContent='Один ASF burst · '+report.granule_id+' · '+report.status;$('comparison-report').textContent=JSON.stringify(report,null,2);$('comparison-report-title').scrollIntoView({behavior:'smooth',block:'center'});}async function viewComparisonReport(jobId){const report=await api(`/api/comparisons/${jobId}/report`);$('comparison-report-title').textContent=`Звіт порівняння · ${report.decision}`;$('comparison-report').textContent=JSON.stringify(report,null,2);$('comparison-report-title').scrollIntoView({behavior:'smooth',block:'center'});}
$('comparison-candidate').onchange=updateComparisonSelections;$('comparison-reference').onchange=updateComparisonSelections;
$('comparison-reference-descriptor').oninput=updateComparisonSelections;$('comparison-sbas-reference-descriptor').oninput=updateComparisonSelections;
$('validation-plan-input').oninput=()=>{$('validation-plan-input').dataset.autofill='';};$('refresh-validation-plan').onclick=()=>refreshValidationPlan(true);
$('submit-comparison').onclick=async()=>{const button=$('submit-comparison');button.disabled=true;try{const selected=value=>{const [job_id,index]=value.split(':');return {job_id,product_index:Number(index)};};if(!$('comparison-candidate').value||!$('comparison-reference').value)throw new Error('Оберіть completed candidate та reference.');const referenceValue=$('comparison-reference').value;const reference=referenceValue==='independent_ps_reference'?JSON.parse($('comparison-reference-descriptor').value):referenceValue==='external_sbas_reference'?JSON.parse($('comparison-sbas-reference-descriptor').value):selected(referenceValue);const policy=JSON.parse($('comparison-policy').value),plan=JSON.parse($('comparison-plan').value);await api('/api/comparisons',{candidate:selected($('comparison-candidate').value),reference,policy,plan,project_id:window.sarvexActiveProjectId||undefined});message('Порівняння додано до локальної черги.');await refresh();}catch(e){message(e.message,true);}finally{updateComparisonSelections();}};
async function selectLog(jobId){state.logJobId=jobId;if(window.sarvexWorkspaceGetStage?.()==='results')window.sarvexWorkspaceSetPane?.('log');else window.dispatchEvent(new CustomEvent('sarvex-open-results-pane',{detail:{pane:'log'}}));await refreshLog();}
async function refreshLog(){const jobId=state.logJobId;if(!jobId)return;const request=++state.logRequest;const data=await api(`/api/jobs/${jobId}/log`);if(state.logJobId!==jobId||state.logRequest!==request)return;$('log').textContent=data.text||'Повідомлень у журналі поки немає.';}
function dispatchResultSelection(){
 const snapshot=state.viewSnapshot,selected=state.selectedObservation,point=state.selectedPoint;
 window.dispatchEvent(new CustomEvent('sarvex-result-selection',{detail:{projectId:window.sarvexActiveProjectId||null,jobId:snapshot?.jobId||null,productIndex:snapshot?.productIndex??0,query:selected?.query||null,pointId:point?.point_id??null,row:point?.row??null,column:point?.column??null}}));
}
const dateKey=value=>{const text=String(value??'');return /^\d{8}$/.test(text)?`${text.slice(0,4)}-${text.slice(4,6)}-${text.slice(6,8)}`:text.slice(0,10);};
function updateResultRunStatus(){
 const badge=$('result-status-badge'),run=state.jobs.find(item=>item.id===state.viewSnapshot?.jobId);
 if(!run){badge.hidden=true;return;}
 const stateLabel=({QUEUED:appText('У черзі','Queued'),RUNNING:appText('Виконується','Running'),COMPLETED:appText('Завершено','Completed'),FAILED:appText('Помилка','Failed'),CANCELLED:appText('Скасовано','Cancelled'),INTERRUPTED:appText('Перервано','Interrupted')})[run.state]||run.state;
 badge.textContent=`${appText('Стан запуску','Run state')}: ${stateLabel}`;
 badge.hidden=false;badge.classList.add('amber');badge.classList.remove('green');
}
function clearPointView(){
 state.selectedObservation=null;state.selectedPoint=null;state.chartLayout=null;
 $('export-observation').hidden=true;$('export-observation').disabled=true;
 $('pixel-summary').textContent=appText('Виберіть точку на карті. Значення наведено лише для вибраного продукту.','Select a point on the map. Values are shown only for the selected product.');
 $('selected-point-heading').textContent=appText('Вимірювання','Measurement');$('selected-point-details').replaceChildren();
 if(pointExtras){pointExtras.hidden=true;pointExtras.open=false;pointExtrasList.replaceChildren();}
 $('point-quality-details').replaceChildren();$('point-quality-empty').hidden=false;
 $('chart-empty').hidden=false;
 $('selected-series-count').textContent=appText('Немає вибору','No point selected');$('results-table-empty').hidden=false;
 $('results-series-table-container').hidden=true;$('results-series-table').querySelector('tbody').replaceChildren();
 $('series-period-summary').textContent=appText('Повний доступний період','Full available period');
 const tooltip=$('chart-tooltip');if(tooltip)tooltip.hidden=true;
 drawChart(null);drawMap();dispatchResultSelection();
}
let pointExtras=null,pointExtrasList=null;
function ensurePointExtras(){
 if(pointExtras)return;
 const title=document.createElement('summary');pointExtras=document.createElement('details');pointExtrasList=document.createElement('dl');
 pointExtras.id='point-extra-details';title.id='point-extra-heading';title.textContent=appText('Додаткові показники та референс','Additional metrics and reference');
 pointExtrasList.className='selected-point-details';pointExtras.append(title,pointExtrasList);document.querySelector('.result-point-inspector .point-quality-card').after(pointExtras);
}
function addPointDetail(label,value,extra=false){
 const row=document.createElement('div'),term=document.createElement('dt'),description=document.createElement('dd');
 const english={'Локальна X / Y':'Local X / Y','ID точки':'Point ID','Рядок / стовпець':'Row / column',
  'Довгота / широта':'Longitude / latitude','Код стану продукту':'Product status code','Метод / рушій':'Method / engine',
  'Період спостережень':'Observed period','Епохи зі значеннями':'Epochs with values','Швидкість зміщення LOS':'LOS velocity',
  'Невизначеність швидкості':'Velocity uncertainty','Невизначеність часового ряду':'Time series uncertainty',
  'Компонента':'Component','Додатний знак':'Positive sign','Опорна епоха':'Reference epoch','Опорна область / точка':'Reference area / point',
  'Залишкова висота':'Residual height','Часова когерентність':'Temporal coherence','Когерентність відбору PS':'PS selection coherence',
  'RMS нев’язки LOS':'LOS residual RMS','RMS фазової нев’язки':'Phase residual RMS',
  'Накопичене зміщення LOS за період':'Cumulative LOS displacement over the observed span',
  'Поправка висоти DEM':'DEM height correction','Невизначеність поправки DEM':'DEM correction uncertainty',
  'Компонента мережі':'Network component','Дисперсія амплітуди':'Amplitude dispersion',
  'Стандартне відхилення ряду':'Time series standard deviation','Кількість спостережень':'Observation count'};
 term.textContent=appText(label,english[label]);description.textContent=value;row.append(term,description);(extra==='quality'?$('point-quality-details'):extra?pointExtrasList:$('selected-point-details')).append(row);
}
function metadataValue(value){
 if(value===null||value===undefined||value==='')return appText('Немає даних','No data');
 if(typeof value==='object')return JSON.stringify(value);
 return String(value);
}
function observedSeries(point){
 const dates=Array.isArray(point?.dates)?point.dates:[],values=Array.isArray(point?.displacement_mm)?point.displacement_mm:[];
 const valid=[];
 for(let i=0;i<Math.min(dates.length,values.length);i++){
  if(typeof values[i]==='number'&&Number.isFinite(values[i]))valid.push(i);
 }
 const first=valid[0],last=valid[valid.length-1];
 return {dates,values,valid,first,last,delta:valid.length>1?values[last]-values[first]:null};
}
function renderSeriesView(){
 const point=state.selectedPoint;if(!point)return;
 const {dates,values,valid,first,last,delta}=observedSeries(point);
 const errors=Array.isArray(point.std_mm)?point.std_mm:[];
 const body=$('results-series-table').querySelector('tbody');body.replaceChildren();
 for(let i=0;i<dates.length;i++){
  const row=document.createElement('tr'),date=document.createElement('td'),value=document.createElement('td'),error=document.createElement('td');
  date.textContent=dateKey(dates[i]);
  value.textContent=typeof values[i]==='number'&&Number.isFinite(values[i])?format(values[i],3):appText('Немає даних','No data');
  error.textContent=typeof errors[i]==='number'&&Number.isFinite(errors[i])?format(errors[i],3):appText('Немає даних','No data');
  row.append(date,value,error);body.append(row);
 }
 $('selected-series-count').textContent=valid.length+' / '+dates.length+' '+appText('спостережень','observations');
 $('results-table-empty').hidden=dates.length>0;$('results-series-table-container').hidden=dates.length===0;
 const period=valid.length?dateKey(dates[first])+' — '+dateKey(dates[last]):'—';
 $('series-period-summary').textContent=period;
 drawChart(point);
}
function renderPoint(point){
 ensurePointExtras();
 state.selectedPoint=point;
 $('chart-empty').hidden=true;
 const isPoint=point.point_id!==undefined;
 $('selected-point-heading').textContent=isPoint?'PS '+point.point_id:`${appText('Рядок','Row')} ${point.row}, ${appText('стовпець','column')} ${point.column}`;
 const dates=Array.isArray(point.dates)?point.dates:[],finiteCount=Array.isArray(point.displacement_mm)?point.displacement_mm.filter(value=>typeof value==='number'&&Number.isFinite(value)).length:0;
 $('pixel-summary').textContent=finiteCount?`${appText('Дані доступні','Data available')} · ${finiteCount} ${appText('із','of')} ${dates.length} ${appText('епох мають значення.','epochs have values.')}`:appText('Для вибраної точки немає визначених спостережень.','No observations are defined for the selected point.');
 $('selected-point-details').replaceChildren();
 pointExtrasList.replaceChildren();pointExtras.hidden=false;$('point-quality-details').replaceChildren();$('point-quality-empty').hidden=true;
 if(isPoint){
  const pointIndex=state.map?.point_ids?.findIndex(value=>String(value)===String(point.point_id))??-1;
  const xy=pointIndex>=0?state.map?.xy_m?.[pointIndex]:null;
  addPointDetail('ID точки',String(point.point_id));
  if(Array.isArray(xy))addPointDetail('Локальна X / Y',format(xy[0],2)+' / '+format(xy[1],2)+' m');
 }else{
  addPointDetail('Рядок / стовпець',point.row+' / '+point.column);
  const grid=state.map?.grid_transform;
  if(grid&&state.map?.coordinate_reference==='EPSG:4326'&&[grid.west,grid.north,grid.x_step,grid.y_step].every(Number.isFinite)){
   addPointDetail('Довгота / широта',format(grid.west+(point.column+0.5)*grid.x_step,6)+'° / '+format(grid.north+(point.row+0.5)*grid.y_step,6)+'°');
  }
  if(Number.isInteger(point.status))addPointDetail('Код стану продукту',String(point.status));
 }
 const metadata=state.map?.metadata||{},contract=metadata.geometry_time_contract||{};
 const series=observedSeries(point),unit=appText('мм','mm'),rate=appText('мм/рік','mm/year');
 const measured=(value,units)=>typeof value==='number'&&Number.isFinite(value)?format(value,3)+(units?' '+units:''):null;
 addPointDetail('Швидкість зміщення LOS',metadataValue(measured(point.velocity_mm_year,rate)));
 addPointDetail('Невизначеність швидкості',metadataValue(measured(point.velocity_std_mm_year,rate)));
 addPointDetail('Накопичене зміщення LOS за період',metadataValue(measured(series.delta,unit)));
 if(Array.isArray(point.lonlat_deg)&&point.lonlat_deg.every(Number.isFinite))
  addPointDetail('Довгота / широта',format(point.lonlat_deg[0],6)+'° / '+format(point.lonlat_deg[1],6)+'°');
 const positive=contract.los?.positive||contract.los_geometry?.positive||contract.output_contract?.los_positive||contract.los_positive||metadata.los_positive||metadata.LOS_POSITIVE;
 addPointDetail('Додатний знак',positive==='toward_satellite'||positive==='towards_satellite'?appText('До супутника','Toward satellite'):positive==='away_from_satellite'?appText('Від супутника','Away from satellite'):appText('Немає даних','No data'));
 addPointDetail('Часова когерентність',metadataValue(measured(point.metrics?.temporal_coherence,'')),'quality');
 const mean=series.valid.length?series.valid.reduce((sum,i)=>sum+series.values[i],0)/series.valid.length:null;
 const spread=series.valid.length>1?Math.sqrt(series.valid.reduce((sum,i)=>sum+(series.values[i]-mean)**2,0)/(series.valid.length-1)):null;
 addPointDetail('Стандартне відхилення ряду',metadataValue(measured(spread,unit)),'quality');
 addPointDetail('Кількість спостережень',String(series.valid.length),'quality');
 if(isPoint){
  addPointDetail('Когерентність відбору PS',metadataValue(measured(point.metrics?.selection_coherence,'')),'quality');
  addPointDetail('Поправка висоти DEM',metadataValue(measured(point.metrics?.dem_error_m,'m')),'quality');
  addPointDetail('Невизначеність поправки DEM',metadataValue(measured(point.metrics?.dem_error_std_m,'m')),'quality');
  addPointDetail('RMS фазової нев’язки',metadataValue(measured(point.metrics?.residual_rms_rad,'rad')),'quality');
 }else{
  addPointDetail('RMS нев’язки LOS',metadataValue(measured(point.metrics?.residual_rms_mm,unit)),'quality');
 }
 addPointDetail('Метод / рушій',metadataValue(metadata.method||metadata.engine?.id||metadata.engine),true);
 addPointDetail('Період спостережень',series.valid.length?dateKey(series.dates[series.first])+' — '+dateKey(series.dates[series.last]):appText('Немає даних','No data'),true);
 addPointDetail('Епохи зі значеннями',series.valid.length+' / '+series.dates.length,true);
 addPointDetail('Компонента',metadataValue(contract.los?.component||contract.los?.component_label||metadata.component_label||'LOS'),true);
 const reference=contract.spatial_reference||metadata.reference||{};
 addPointDetail('Опорна епоха',metadataValue(reference.epoch_date||reference.epoch||contract.time?.temporal_reference||metadata.reference_date||metadata.reference_date),true);
 addPointDetail('Опорна область / точка',metadataValue(point.reference_point_id||reference.pixel_row_column||reference.pixel_row_column||reference.pixel||reference.point_id||reference.area),true);
 if(point.component_label!=null)addPointDetail('Компонента мережі',String(point.component_label),true);
 if(isPoint&&point.metrics?.amplitude_dispersion!=null)
  addPointDetail('Дисперсія амплітуди',metadataValue(measured(point.metrics.amplitude_dispersion,'')),true);
  $('export-observation').hidden=false;$('export-observation').disabled=false;
  drawMap();renderSeriesView();
}
async function fetchObservation(query,snapshot=state.viewSnapshot){
 if(!snapshot||snapshot!==state.mapSnapshot)return;
 const request=++state.pixelRequest;clearPointView();$('selected-point-heading').textContent=appText('Завантаження…','Loading…');$('pixel-summary').textContent=appText('Завантаження даних вибраної точки…','Loading data for the selected point…');
 try{
  const point=await api('/api/jobs/'+snapshot.jobId+'/pixel?'+query);
  if(state.viewSnapshot!==snapshot||state.mapSnapshot!==snapshot||state.pixelRequest!==request)return;
  state.selectedObservation={jobId:snapshot.jobId,query:query};renderPoint(point);dispatchResultSelection();
 }catch(error){
  if(state.viewSnapshot!==snapshot||state.mapSnapshot!==snapshot||state.pixelRequest!==request)return;
  $('selected-point-heading').textContent=appText('Дані недоступні','Data unavailable');$('pixel-summary').textContent=`${appText('Помилка отримання даних','Could not load data')}: ${error.message}`;
  $('selected-point-details').replaceChildren();if(pointExtras){pointExtras.hidden=true;pointExtrasList.replaceChildren();}drawChart(null);dispatchResultSelection();
 }
}
async function selectJob(job,productIndex=0){
 const products=job.result.products,index=Math.max(0,Math.min(products.length-1,Number(productIndex)||0)),snapshot={jobId:job.id,productIndex:index,generation:++state.viewGeneration};
 state.viewedJobId=job.id;state.viewedProduct=index;state.viewSnapshot=snapshot;state.pixelRequest++;
 if($('result-run-select'))$('result-run-select').value=job.id;
 updateResultRunStatus();
 state.mapSnapshot=null;state.map=null;state.mapTransform=null;clearPointView();
 $('product-select').hidden=products.length<=1;
 $('product-select').replaceChildren(...products.map((product,i)=>{const option=element('option',product.kind.toUpperCase()+' · '+product.directory);option.value=i;return option;}));
 $('product-select').value=String(index);
 $('viewer-empty').hidden=true;$('viewer-content').hidden=false;$('result-metadata').textContent='Завантаження перевіреного результату…';
 drawMap();await loadProduct(snapshot);dispatchResultSelection();
 if(window.sarvexWorkspaceGetStage?.()!=='results')window.dispatchEvent(new CustomEvent('sarvex-open-results-pane',{detail:{pane:'table'}}));
}
window.sarvexShowJob=async jobId=>{
 const job=state.jobs.find(item=>item.id===jobId);
 if(!job)throw new Error('Запуск проекту ще не завантажений у чергу.');
 if(job.kind==='asf_stack'&&job.result?.asf_stack_report){if(window.sarvexWorkspaceGetStage?.()==='results')window.sarvexWorkspaceSetPane?.('quality');else window.dispatchEvent(new CustomEvent('sarvex-open-results-pane',{detail:{pane:'quality'}}));return viewAsfStackReport(jobId);}
 if(job.kind==='asf_burst'&&job.result?.asf_burst_report){if(window.sarvexWorkspaceGetStage?.()==='results')window.sarvexWorkspaceSetPane?.('quality');else window.dispatchEvent(new CustomEvent('sarvex-open-results-pane',{detail:{pane:'quality'}}));return viewAsfBurstReport(jobId);}
 if(job.kind==='comparison'&&job.result?.comparison_report){if(window.sarvexWorkspaceGetStage?.()==='results')window.sarvexWorkspaceSetPane?.('quality');else window.dispatchEvent(new CustomEvent('sarvex-open-results-pane',{detail:{pane:'quality'}}));return viewComparisonReport(jobId);}
 if(job.state==='COMPLETED'&&job.result?.products?.length)return selectJob(job);
 throw new Error('Вибраний запуск не має готового результату для перегляду.');
};
window.sarvexViewedJobId=()=>state.viewSnapshot?.jobId||null;
window.sarvexCurrentObservationQuery=()=>state.selectedObservation?.query||null;
window.sarvexRestoreResultSelection=async query=>{
 const params=new URLSearchParams(query),index=Number(params.get('product_index')||0);
 if(!state.viewSnapshot)return;
 if(Number(state.viewSnapshot.productIndex)!==index){const job=state.jobs.find(item=>item.id===state.viewSnapshot.jobId);if(!job?.result?.products?.[index])return;await selectJob(job,index);}
 return fetchObservation(params.toString(),state.viewSnapshot);
};
$('product-select').onchange=()=>{
 if(!state.viewSnapshot)return;
 const snapshot={jobId:state.viewSnapshot.jobId,productIndex:Number($('product-select').value),generation:++state.viewGeneration};
 state.viewedJobId=snapshot.jobId;state.viewedProduct=snapshot.productIndex;state.viewSnapshot=snapshot;
 state.pixelRequest++;state.mapSnapshot=null;state.map=null;state.mapTransform=null;clearPointView();
 $('result-metadata').textContent='Завантаження перевіреного результату…';drawMap();
 loadProduct(snapshot).catch(error=>message(error.message,true));
};
async function loadProduct(snapshot=state.viewSnapshot){
 if(!snapshot)return;
 const request=++state.productRequest,data=await api('/api/jobs/'+snapshot.jobId+'/map?product_index='+snapshot.productIndex);
 if(state.viewSnapshot!==snapshot||state.productRequest!==request)return;
 state.map=data;state.mapSnapshot=snapshot;$('viewer-empty').hidden=true;$('viewer-content').hidden=false;
 renderResultTitle(data);
 const visibleMetadata={...(data.metadata&&typeof data.metadata==='object'?data.metadata:{}),application_mode:'alpha_testing'};
 $('result-metadata').textContent=JSON.stringify(visibleMetadata,null,2);clearPointView();drawMap();requestAnimationFrame(()=>window.sarvexAppResize?.());
}
function renderResultTitle(data){
 $('result-title').textContent=data.kind==='raster'?(data.coordinates==='geographic_grid'?appText('Швидкість LOS · географічна сітка','LOS velocity · geographic grid'):appText('Швидкість LOS · радарна сітка','LOS velocity · radar grid')):appText('Швидкість LOS · PS-точки','LOS velocity · PS points');
 $('result-subtitle').textContent=data.kind==='raster'?data.full_shape[0]+' × '+data.full_shape[1]+' · '+(data.coordinate_reference||appText('радарна сітка','radar grid'))+' · '+appText('крок','step')+' '+data.step:data.total_points+' '+appText('точок','points')+' · '+appText('крок','step')+' '+data.step;
}
function color(value,limit){const t=Math.max(-1,Math.min(1,value/limit)),a=t<0?[42,120,154]:[244,245,220],b=t<0?[244,245,220]:[185,78,55],f=t<0?t+1:t;return a.map((value,index)=>Math.round(value+(b[index]-value)*f));}
function drawSelectedMapMarker(ctx,data,geographic=false){
 const point=state.selectedPoint,transform=state.mapTransform;if(!point||!transform)return;
 let x=null,y=null,radius=7;
 if(geographic&&transform.kind==='geographic'&&Number.isInteger(point.row)&&Number.isInteger(point.column)){
  const grid=data.grid_transform,projected=window.sarvexResultMap?.project(grid.west+(point.column+.5)*grid.x_step,grid.north+(point.row+.5)*grid.y_step);
  if(projected){x=projected.x;y=projected.y;}
 }else if(transform.kind==='raster'&&Number.isInteger(point.row)&&Number.isInteger(point.column)){
  const step=data.step||1,col=point.column/step,row=point.row/step;
  if(col>=0&&row>=0&&col<transform.w&&row<transform.h){x=transform.ox+(col+.5)*transform.scale;y=transform.oy+(row+.5)*transform.scale;radius=Math.max(5,Math.min(10,transform.scale*.7));}
 }else if(transform.kind==='points'&&point.point_id!==undefined){
  const index=data.point_ids?.findIndex(value=>String(value)===String(point.point_id));
  if(index>=0&&transform.points[index]){[x,y]=transform.points[index];}
 }
 if(x===null||y===null)return;
 ctx.save();ctx.strokeStyle='#fff';ctx.fillStyle='#101820';ctx.lineWidth=2.4;ctx.beginPath();ctx.arc(x,y,radius,0,Math.PI*2);ctx.fill();ctx.stroke();
 ctx.strokeStyle='#e6b34a';ctx.lineWidth=1.2;ctx.beginPath();ctx.arc(x,y,radius+3,0,Math.PI*2);ctx.stroke();ctx.restore();
}
function drawMap(){
 const canvas=$('map'),ctx=canvas.getContext('2d'),data=state.map,geo=window.sarvexResultMap?.setProduct(data);
 ctx.clearRect(0,0,canvas.width,canvas.height);
 if(!data){state.mapTransform=null;return;}
 const values=data.kind==='raster'?data.values_mm_year.flat():data.values_mm_year;
 const finite=values.filter(value=>typeof value==='number'&&Number.isFinite(value)).map(Math.abs).sort((a,b)=>a-b);
 const limit=finite.length?Math.max(1e-6,finite[Math.min(finite.length-1,Math.floor(finite.length*.98))]):1;
 $('scale-low').textContent=format(-limit);$('scale-high').textContent=format(limit);
 if(data.kind==='raster'&&geo&&data.grid_transform){
  const grid=data.grid_transform,step=data.step||1,rows=data.values_mm_year.length,columns=rows?data.values_mm_year[0].length:0;
  state.mapTransform={kind:'geographic',rows,columns,step};
  if(window.sarvexResultMap?.layerVisible?.()!==false){ctx.globalAlpha=window.sarvexResultMap?.opacity?.()??1;
   for(let row=0;row<rows;row++)for(let column=0;column<columns;column++){
    const value=data.values_mm_year[row][column];if(value===null||!Number.isFinite(value))continue;
    const lon0=grid.west+column*step*grid.x_step,lon1=lon0+step*grid.x_step,lat0=grid.north+row*step*grid.y_step,lat1=lat0+step*grid.y_step;
    const points=[[lon0,lat0],[lon1,lat0],[lon1,lat1],[lon0,lat1]].map(([lon,lat])=>window.sarvexResultMap.project(lon,lat));
    if(points.some(point=>!point))continue;ctx.fillStyle='rgb('+color(value,limit).join(',')+')';ctx.beginPath();ctx.moveTo(points[0].x,points[0].y);
    for(const point of points.slice(1))ctx.lineTo(point.x,point.y);ctx.closePath();ctx.fill();
   }ctx.globalAlpha=1;
    }drawSelectedMapMarker(ctx,data,true);return;
 }
 ctx.fillStyle='#192a26';ctx.fillRect(0,0,canvas.width,canvas.height);
 if(data.kind==='raster'){
  const height=data.values_mm_year.length,width=data.values_mm_year[0].length,scale=Math.min((canvas.width-30)/width,(canvas.height-30)/height);
  const ox=(canvas.width-width*scale)/2,oy=(canvas.height-height*scale)/2,image=ctx.createImageData(width,height);
  for(let row=0;row<height;row++)for(let column=0;column<width;column++){const value=data.values_mm_year[row][column],index=(row*width+column)*4,c=value===null?[25,42,38]:color(value,limit);image.data.set([...c,255],index);}
  const off=document.createElement('canvas');off.width=width;off.height=height;off.getContext('2d').putImageData(image,0,0);ctx.imageSmoothingEnabled=false;ctx.drawImage(off,ox,oy,width*scale,height*scale);
  state.mapTransform={kind:'raster',ox,oy,scale,w:width,h:height};
 }else{
  const xs=data.xy_m.map(point=>point[0]),ys=data.xy_m.map(point=>point[1]),xmin=Math.min(...xs),xmax=Math.max(...xs),ymin=Math.min(...ys),ymax=Math.max(...ys);
  const scale=Math.min((canvas.width-40)/Math.max(1,xmax-xmin),(canvas.height-40)/Math.max(1,ymax-ymin)),points=data.xy_m.map(point=>[20+(point[0]-xmin)*scale,canvas.height-20-(point[1]-ymin)*scale]);
  points.forEach((point,index)=>{if(data.values_mm_year[index]===null)return;ctx.fillStyle='rgb('+color(data.values_mm_year[index],limit).join(',')+')';ctx.beginPath();ctx.arc(point[0],point[1],2.5,0,Math.PI*2);ctx.fill();});
  state.mapTransform={kind:'points',points};
  }
  drawSelectedMapMarker(ctx,data,false);
}
window.sarvexSetProjectContext=(projectId,runIds=[])=>{state.projectId=projectId||null;state.projectRunIds=new Set(Array.isArray(runIds)?runIds:[]);renderJobs();};
window.sarvexAppRedrawMap=drawMap;
let exportGroupKey='',exportGroup=new Map();
function currentExportGroup(){
 const snapshot=state.viewSnapshot,key=snapshot?snapshot.jobId+':'+snapshot.productIndex:'';
 if(key!==exportGroupKey){exportGroupKey=key;exportGroup=new Map();}
 return exportGroup;
}
window.sarvexExportContext=()=>{
 const snapshot=state.viewSnapshot,data=state.map;if(!snapshot||!data||snapshot!==state.mapSnapshot)return null;
 return {jobId:snapshot.jobId,productIndex:snapshot.productIndex,projectId:window.sarvexActiveProjectId,
  total:data.kind==='raster'?data.full_shape[0]*data.full_shape[1]:data.total_points,
  points:[...currentExportGroup().values()]};
};
window.sarvexClearExportGroup=()=>{currentExportGroup().clear();};
$('map').onclick=async event=>{
 try{
  const snapshot=state.viewSnapshot,data=state.map,transform=state.mapTransform;
  if(!snapshot||snapshot!==state.mapSnapshot||!data||!transform)return;
  const rect=$('map').getBoundingClientRect(),x=(event.clientX-rect.left)*$('map').width/rect.width,y=(event.clientY-rect.top)*$('map').height/rect.height;
  let query='product_index='+snapshot.productIndex;
  if(transform.kind==='geographic'){const cell=window.sarvexResultMap?.hitTest(x,y);if(!cell)return;query+='&row='+cell.row+'&column='+cell.column;}
  else if(transform.kind==='raster'){const column=Math.floor((x-transform.ox)/transform.scale),row=Math.floor((y-transform.oy)/transform.scale);if(column<0||row<0||column>=transform.w||row>=transform.h)return;query+='&row='+(row*data.step)+'&column='+(column*data.step);}
  else{let nearest=-1,best=400;transform.points.forEach((point,i)=>{const distance=(point[0]-x)**2+(point[1]-y)**2;if(distance<best){best=distance;nearest=i;}});if(nearest<0)return;query+='&point_index='+data.point_indices[nearest];}
  if(event.shiftKey){
   const params=new URLSearchParams(query),group=currentExportGroup();
   const point=params.has('row')?{row:Number(params.get('row')),column:Number(params.get('column'))}:
    {point_id:String(data.point_ids[data.point_indices.indexOf(Number(params.get('point_index')))])};
   const key=JSON.stringify(point);
   if(group.has(key))group.delete(key);else if(group.size<10000)group.set(key,point);
   message(appText('Точок у групі','Points in group')+': '+group.size);
  }
  await fetchObservation(query,snapshot);
 }catch(error){message(error.message,true);}
};
function drawChart(point){
  const canvas=$('chart'),ctx=canvas.getContext('2d');ctx.clearRect(0,0,canvas.width,canvas.height);state.chartLayout=null;
 if(!point)return;
  const data=point.displacement_mm.map((value,i)=>({date:String(point.dates[i]??''),x:Date.parse(dateKey(point.dates[i])+'T00:00:00Z'),y:value,s:point.std_mm?point.std_mm[i]:null}));
 const finite=data.filter(item=>typeof item.y==='number'&&Number.isFinite(item.y));
 if(!finite.length){ctx.fillStyle='#829086';ctx.font='12px Segoe UI';ctx.fillText(appText('У цій точці немає визначеного часового ряду.','No time series is defined at this point.'),16,Math.min(100,canvas.height/2));return;}
 const left=54,right=canvas.width-12,top=24,bottom=canvas.height-30,minX=Math.min(...data.map(item=>item.x)),maxX=Math.max(...data.map(item=>item.x));
 let minY=Math.min(0,...finite.map(item=>item.y-(item.s??0))),maxY=Math.max(0,...finite.map(item=>item.y+(item.s??0)));
 const margin=Math.max(.01,(maxY-minY)*.12);minY-=margin;maxY+=margin;
 const px=x=>left+(x-minX)/Math.max(1,maxX-minX)*(right-left),py=y=>bottom-(y-minY)/(maxY-minY)*(bottom-top);
 ctx.font='10px Segoe UI';ctx.lineWidth=1;
 for(let i=0;i<=4;i++){const value=minY+(maxY-minY)*i/4;ctx.strokeStyle='#44535b';ctx.beginPath();ctx.moveTo(left,py(value));ctx.lineTo(right,py(value));ctx.stroke();ctx.fillStyle='#aab5bc';ctx.fillText(value.toFixed(2),2,py(value)+3);}
 ctx.fillText(appText('LOS, мм','LOS, mm'),3,11);
 for(const i of [...new Set(canvas.width<240?[0,data.length-1]:[0,Math.floor(data.length/2),data.length-1])]){ctx.fillStyle='#aab5bc';ctx.fillText(dateKey(point.dates[i]),Math.min(right-52,Math.max(left-8,px(data[i].x)-24)),canvas.height-7);}
 ctx.strokeStyle='#55c89a';ctx.lineWidth=1.6;ctx.beginPath();let drawing=false;
 for(const item of data){if(typeof item.y!=='number'||!Number.isFinite(item.y)){drawing=false;continue;}if(drawing)ctx.lineTo(px(item.x),py(item.y));else ctx.moveTo(px(item.x),py(item.y));drawing=true;}ctx.stroke();
 const plotted=[];
 for(const item of finite){if(typeof item.s==='number'&&Number.isFinite(item.s)&&item.s>0){ctx.strokeStyle='#8b9c96';ctx.beginPath();ctx.moveTo(px(item.x),py(item.y-item.s));ctx.lineTo(px(item.x),py(item.y+item.s));ctx.stroke();}ctx.fillStyle='#55c89a';ctx.beginPath();ctx.arc(px(item.x),py(item.y),2.6,0,Math.PI*2);ctx.fill();plotted.push({...item,cx:px(item.x),cy:py(item.y)});}
 state.chartLayout={points:plotted};
}
$('chart').addEventListener('pointermove',event=>{
 const layout=state.chartLayout,tooltip=$('chart-tooltip');if(!layout?.points?.length||!tooltip)return;
 const rect=$('chart').getBoundingClientRect(),x=(event.clientX-rect.left)*$('chart').width/rect.width,y=(event.clientY-rect.top)*$('chart').height/rect.height;
 let nearest=null,distance=Infinity;for(const point of layout.points){const candidate=Math.abs(point.cx-x)+Math.abs(point.cy-y);if(candidate<distance){distance=candidate;nearest=point;}}
 if(!nearest||distance>40){tooltip.hidden=true;return;}
 tooltip.textContent=String(nearest.date||'').slice(0,10)+' · '+format(nearest.y,3)+' '+appText('мм','mm')+(typeof nearest.s==='number'&&Number.isFinite(nearest.s)?' · σ '+format(nearest.s,3)+' '+appText('мм','mm'):'');
 tooltip.hidden=false;tooltip.style.left=Math.max(2,Math.min(rect.width-210,event.clientX-rect.left+9))+'px';tooltip.style.top=Math.max(2,event.clientY-rect.top-28)+'px';
});
$('chart').addEventListener('pointerleave',()=>{const tooltip=$('chart-tooltip');if(tooltip)tooltip.hidden=true;});
window.sarvexAppResize=()=>{
 for(const canvas of [$('map'),$('chart')]){if(!canvas||canvas.clientWidth<1||canvas.clientHeight<1)continue;const width=Math.max(1,Math.round(canvas.clientWidth)),height=Math.max(1,Math.round(canvas.clientHeight));if(canvas.width!==width||canvas.height!==height){canvas.width=width;canvas.height=height;}}
 window.sarvexResultMap?.resize?.();drawMap();drawChart(state.selectedPoint);
};
window.sarvexAppResizeObserver=new ResizeObserver(()=>window.sarvexAppResize?.());
for(const target of [$('result-map'),$('chart-holder')])if(target)window.sarvexAppResizeObserver.observe(target);
 function observationDownload(formatName){
  const selection=state.selectedObservation;if(!selection||state.viewSnapshot?.jobId!==selection.jobId)return false;
  const extension=formatName==='xlsx'?'xlsx':'csv',anchor=document.createElement('a');
  anchor.href='/api/jobs/'+encodeURIComponent(selection.jobId)+'/observations.'+extension+'?'+selection.query;
  anchor.download=`sarvex-observation-${selection.jobId}.${extension}`;document.body.append(anchor);anchor.click();anchor.remove();return true;
 }
 $('export-observation').onclick=()=>observationDownload('csv');
 window.sarvexExportObservationXlsx=()=>observationDownload('xlsx');
 const htmlEscape=value=>String(value??'').replace(/[&<>"']/g,character=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[character]));
 window.sarvexCreateObservationReport=async()=>{
  const selection=state.selectedObservation;if(!selection||state.viewSnapshot?.jobId!==selection.jobId)return false;
  const button=$('workspace-report-action');if(button)button.disabled=true;
  try{
   const bundle=await api('/api/jobs/'+encodeURIComponent(selection.jobId)+'/observations.bundle.json?'+selection.query);
   if(state.selectedObservation!==selection||state.viewSnapshot?.jobId!==selection.jobId)return false;
   const valid=(bundle.epochs||[]).filter(item=>item.valid&&typeof item.displacement_mm==='number'&&Number.isFinite(item.displacement_mm));
   const delta=valid.length>1?valid[valid.length-1].displacement_mm-valid[0].displacement_mm:null;
   const location=bundle.spatial?.point_id!==undefined?`PS ${bundle.spatial.point_id}`:`${bundle.spatial?.row??'—'}, ${bundle.spatial?.column??'—'}`;
    const metadata=JSON.stringify({bundle_sha256:bundle.bundle_sha256,product:bundle.product,selection:bundle.selection,
     processing:bundle.processing,spatial_reference:bundle.spatial_reference,measurement:bundle.measurement,
      geometry_time_contract:bundle.geometry_time_contract,metadata:bundle.metadata,artifacts:bundle.artifacts,
     application_mode:'alpha_testing'},null,2);
   const reportEnglish=document.documentElement.dataset.language==='en';const reportWords=reportEnglish?{date:'Date',acquisition:'Acquisition time UTC',displacement:'LOS displacement, mm',uncertainty:'Uncertainty, mm',validity:'Validity',valid:'Valid',noData:'No data'}:{date:'Дата',acquisition:'Час отримання UTC',displacement:'Зміщення LOS, мм',uncertainty:'Невизначеність, мм',validity:'Валідність',valid:'Дійсне',noData:'Немає даних'};const rows=(bundle.epochs||[]).map(item=>`<tr><td>${htmlEscape(item.date_label)}</td><td>${htmlEscape(item.acquisition_time_utc||'')}</td><td>${item.valid&&item.displacement_mm!==null?htmlEscape(item.displacement_mm):''}</td><td>${item.valid&&item.standard_deviation_mm!==null?htmlEscape(item.standard_deviation_mm):''}</td><td>${htmlEscape(item.valid?reportWords.valid:reportWords.noData)}</td></tr>`).join('');
   const english=document.documentElement.dataset.language==='en';
   const words=english?{title:'SARVEX observation report',project:'Project',run:'Run',layer:'Layer',point:'Point / pixel',period:'Observation period',change:'Observed LOS change',velocity:'LOS velocity',reference:'Reference',status:'Mode',alpha:'Alpha testing mode',series:'Time series',details:'Processing details and provenance'}:
     {title:'Звіт спостереження SARVEX',project:'Проект',run:'Запуск',layer:'Шар',point:'Точка / піксель',period:'Період спостережень',change:'Фактична зміна LOS',velocity:'Швидкість LOS',reference:'Референсування',status:'Режим',alpha:'Альфа-тестування',series:'Часовий ряд',details:'Деталі обробки та походження'};
   const period=(bundle.time?.date_labels||[]),body=`<!doctype html><html lang="${english?'en':'uk'}"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${htmlEscape(words.title)}</title><style>body{font:15px Segoe UI,Arial,sans-serif;max-width:1100px;margin:32px auto;padding:0 20px;color:#18232c}h1,h2{color:#1b614e}table{border-collapse:collapse;width:100%;font-size:13px}th,td{border:1px solid #b8c5cc;padding:6px;text-align:left}th{background:#e9f0f0}code,pre{overflow-wrap:anywhere;white-space:pre-wrap}dl{display:grid;grid-template-columns:220px 1fr;gap:8px}dt{font-weight:700}dd{margin:0} .status{padding:10px;background:#fff2d0;border:1px solid #d2a854}</style><h1>${htmlEscape(words.title)}</h1><p>${htmlEscape(words.project)}: ${htmlEscape(window.sarvexActiveProjectName||window.sarvexActiveProjectId||'—')}</p><dl><dt>${htmlEscape(words.run)}</dt><dd>${htmlEscape(bundle.product?.job_id)}</dd><dt>${htmlEscape(words.layer)}</dt><dd>${htmlEscape(bundle.product?.kind)} · ${htmlEscape(bundle.product?.directory)} · ${htmlEscape(bundle.product?.product_index)}</dd><dt>${htmlEscape(words.point)}</dt><dd>${htmlEscape(location)}</dd><dt>${htmlEscape(words.period)}</dt><dd>${htmlEscape(period[0]||'—')} — ${htmlEscape(period[period.length-1]||'—')}</dd><dt>${htmlEscape(words.change)}</dt><dd>${delta===null?htmlEscape(reportWords.noData):`${htmlEscape(delta)} мм`}</dd><dt>${htmlEscape(words.velocity)}</dt><dd>${bundle.measurement?.velocity_mm_year==null?htmlEscape(reportWords.noData):`${htmlEscape(bundle.measurement.velocity_mm_year)} мм/рік`}</dd><dt>${htmlEscape(words.reference)}</dt><dd>${htmlEscape(JSON.stringify(bundle.spatial_reference??null))}</dd></dl><p class="status">${htmlEscape(words.status)}: ${htmlEscape(words.alpha)}</p><h2>${htmlEscape(words.series)}</h2><table><thead><tr><th>${htmlEscape(reportWords.date)}</th><th>${htmlEscape(reportWords.acquisition)}</th><th>${htmlEscape(reportWords.displacement)}</th><th>${htmlEscape(reportWords.uncertainty)}</th><th>${htmlEscape(reportWords.validity)}</th></tr></thead><tbody>${rows}</tbody></table><details open><summary>${htmlEscape(words.details)}</summary><pre>${htmlEscape(metadata)}</pre></details></html>`;
   const url=URL.createObjectURL(new Blob([body],{type:'text/html;charset=utf-8'})),anchor=document.createElement('a');
   anchor.href=url;anchor.download=`sarvex-observation-${selection.jobId}-${String(location).replace(/[^A-Za-z0-9_-]+/g,'_')}.html`;
   document.body.append(anchor);anchor.click();anchor.remove();setTimeout(()=>URL.revokeObjectURL(url),10000);
   message(english?'HTML observation report created.':'Створено HTML-звіт вибраного спостереження.');return true;
  }catch(error){message(error.message,true);return false;}
  finally{if(button)button.disabled=!state.selectedObservation;}
 };
$('shutdown').onclick=async()=>{try{await api('/api/shutdown',{});state.stopped=true;$('engine-state').textContent=window.sarvexT?.('Застосунок завершено','Application closed')??'Застосунок завершено';message('Роботу завершено. Цю вкладку можна закрити.');}catch(e){message(e.message,true);}};
let desktopRetryTimer=0;
function scheduleDesktopRetry(error){
 if(state.stopped)return;
 if(error instanceof TypeError){
   message(appText('Локальний сервер SARVEX не відповідає. Відкрийте SARVEX через запускний скрипт і користуйтеся новою вкладкою.',
     'The local SARVEX server is not responding. Start SARVEX using its launcher and use the new tab.'),true);
   clearTimeout(desktopRetryTimer);desktopRetryTimer=setTimeout(startDesktop,10000);
 }else message(error.message,true);
}
updateAsfBurstOptions();
async function startDesktop(){try{const info=await api('/api/desktop-status');if(desktopRetryTimer){clearTimeout(desktopRetryTimer);desktopRetryTimer=0;message('');}$('engine-state').textContent=window.sarvexT?.('Сервер підключено · локальний режим','Local server connected')??'Сервер підключено · локальний режим';$('storage-path').textContent=info.jobs_directory;state.asfRuntime=info.asf_stack_assembly?.runtime;updateAsfStackPresentation();if(info.examples?.length){const example=info.examples[0];$('load-example').hidden=false;$('load-example').onclick=()=>{clearSbasGuidance();$('kind').value='sbas';updateKind();$('use-json').checked=false;$('preregister-validation').checked=false;$('specification').value='';$('validation-protocol-id').value='';$('input').value=example.input;$('format').value=example.input_format;$('ref-y').value=example.reference_pixel[0];$('ref-x').value=example.reference_pixel[1];$('uncertainty').value=example.uncertainty_mode;$('coherence').value=example.coherence_min;$('label').value=example.label;$('component-policy').value='same_reference';$('mask-policy').value='auto';$('corrections').value='';const option=element('option',example.reference_epoch);option.value=example.reference_epoch;$('ref-epoch').replaceChildren(option);message('Обрано фактичний фрагмент Fernandina, 36 епох і 102 IFG. Натисніть «Додати до черги», щоб обчислити результат.');window.sarvexProjectConfigurationChanged?.();};}await refresh();window.sarvexAppLanguageChanged?.();}catch(e){$('engine-state').textContent=window.sarvexT?.('Помилка запуску','Startup error')??'Помилка запуску';message(e.message,true);scheduleDesktopRetry(e);}}
window.sarvexProcessing = {
 isOnline:()=>jobsOnline,
 parameterKey:key=>decisionFields[key],
 getJobs:()=>state.projectId?state.jobs.filter(job=>job.project_id===state.projectId||state.projectRunIds.has(job.id)):state.jobs,
 fieldOrigin:key=>{
  const parameter=decisionFields[key];
  if(parameter&&state.decisionTouched.has(parameter))return appText('Задано користувачем','User input');
  const groups=[state.guidanceApplied,state.psGuidanceApplied,state.safeGuidanceApplied];
  if(groups.some(group=>Object.keys(group||{}).some(id=>id===parameter)))return appText('Застосовано підказку','Applied guidance');
  return appText('Значення форми','Form value');
 },
 getDraftPlan:()=>{
  let kind=$('kind').value, spec=null;
  if($('use-json').checked)try{spec=JSON.parse($('specification').value);}catch{}
  if(spec?.kind)kind=spec.kind;
  let bursts=[];
  if(kind.startsWith('safe_'))try{bursts=Object.keys(spec?.bursts||JSON.parse($('bursts').value||'{}')).map(Number).filter(Number.isSafeInteger);}catch{}
  return {kind,tiled:spec?.ps_execution?.mode==='tiled'||(!spec&&$('ps-mode').value==='tiled'),
   auto_orbits:spec?spec.auto_fetch_precise_orbits===true:$('auto-precise-orbits').checked,bursts};
 },
 preflight:async()=>{const spec=normalizePointIds($('use-json').checked?JSON.parse($('specification').value):buildSpec());return preflightSpecification(spec);},
 submit:()=> $('job-form').onsubmit({preventDefault(){},sarvexThrow:true}),
 cancel:async id=>{await api('/api/jobs/'+id+'/cancel',{});await refresh();},
 resume:async id=>{await api('/api/jobs/'+id+'/resume',{});await refresh();},
 showResult:job=>selectJob(job),
 showReport:async job=>{
  window.dispatchEvent(new CustomEvent('sarvex-open-results-pane',{detail:{pane:'quality'}}));
  if(job.kind==='asf_stack')return viewAsfStackReport(job.id);
  if(job.kind==='asf_burst')return viewAsfBurstReport(job.id);
  if(job.kind==='comparison')return viewComparisonReport(job.id);
 },
 log:id=>selectLog(id),
 refresh
};
startDesktop();setInterval(async()=>{await refresh();window.dispatchEvent(new Event('sarvex-jobs-updated'));},1500);

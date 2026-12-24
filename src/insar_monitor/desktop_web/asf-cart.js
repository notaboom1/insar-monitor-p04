'use strict';
(() => {
  const el=id=>document.getElementById(id);
  const tr=(uk,en)=>window.sarvexT?.(uk,en)??uk;
  const dialog=el('asf-cart-dialog'), status=el('asf-cart-status');
  const identity=e=>e.kind+':'+e.id;
  const key=()=>window.sarvexActiveProjectId||'session';
  let entries=[], selected=new Set(), jobs=new Map(), pendingActions=new Set(), prepared=null, busy=false, generation=0, scope='';
  const tell=s=>{status.textContent=s;};
  const snapshot=()=>JSON.parse(JSON.stringify({entries,selected:[...selected]}));
  const save=()=>{
    if(scope!=='session'&&window.sarvexSaveProjectCart){
      const project=scope;
      return window.sarvexSaveProjectCart(project,snapshot()).then(ok=>{
        if(!ok&&scope===project)tell(tr('Кошик не збережено. Перевірте повідомлення проекту.','Cart was not saved. Check the project notice.'));
        return ok;
      }).catch(()=>{if(scope===project)tell(tr('Не вдалося зберегти кошик.','Could not save the cart.'));return false;});
    }
    try{sessionStorage.setItem('sarvex-asf-cart:'+scope,JSON.stringify(entries));}catch{}
    return Promise.resolve(true);
  };
  const meta=e=>({direction:e.direction,platform:e.platform,relative_orbit:e.relative_orbit,
    subswath:e.subswath,polarization:e.polarization||(e.polarizations||[]).join("+"),full_burst_id:e.full_burst_id,
    date:e.date||e.acquired_at,bytes:e.bytes??e.size_bytes});
  const stateOf=e=>jobs.get(e.job_id)?.state||e.job_state||'';
  const available=e=>!e.job_id;
  const downloadable=e=>available(e)||stateOf(e)==='COMPLETED';
  const selectedEntries=()=>entries.filter(e=>downloadable(e)&&selected.has(identity(e)));
  const retryable=()=>[...new Set(entries.filter(e=>e.job_id&&stateOf(e)==='FAILED'&&jobs.get(e.job_id)?.resume_available).map(e=>e.job_id))];
  function formatBytes(bytes){
    if(!Number.isFinite(bytes)||bytes<0)return '—';
    const unit=bytes>=2**30?'GiB':bytes>=2**20?'MiB':'KiB';
    const divisor=unit==='GiB'?2**30:unit==='MiB'?2**20:2**10;
    return new Intl.NumberFormat(document.documentElement.lang||'uk',{maximumFractionDigits:2}).format(bytes/divisor)+' '+unit;
  }
  function totalSize(list){
    let bytes=0,unknown=0;const seen=new Set();
    for(const e of list){
      const target=e.resolved||e.meta||{},kind=e.kind==='PARENT_SAFE'?'SAFE':e.kind;
      // A burst's size cannot estimate its parent SAFE before resolution.
      const id=e.resolved?.id||(e.kind==='PARENT_SAFE'?null:e.id);
      const key=id?kind+':'+id:identity(e);
      if(seen.has(key))continue;seen.add(key);
      if((e.kind!=='PARENT_SAFE'||e.resolved)&&Number.isSafeInteger(target.bytes)&&target.bytes>0)bytes+=target.bytes;
      else unknown++;
    }
    return {bytes,unknown};
  }
  function sizeLabel(list){
    const {bytes,unknown}=totalSize(list);
    return (bytes?formatBytes(bytes):unknown?'—':formatBytes(0))+
      (unknown?' · '+tr('невідомий розмір','unknown size')+': '+unknown:'');
  }
  function reset(){
    generation++;
    if(prepared?.token)post('/api/asf-cart/discard',{token:prepared.token}).catch(()=>{});
    prepared=null;
    el('asf-cart-confirmation').hidden=true;el('asf-cart-preview-panel').hidden=true;
    el('asf-cart-preview').replaceChildren();tell('');
  }
  function element(tag,cls,text){
    const node=document.createElement(tag);if(cls)node.className=cls;
    if(text!==undefined)node.textContent=text;return node;
  }
  function button(text,fn,cls='quiet'){
    const b=element('button',cls,text);b.type='button';b.disabled=busy;b.onclick=fn;return b;
  }
  function directionClass(m){return m.direction==='ASCENDING'?'direction-ascending':m.direction==='DESCENDING'?'direction-descending':'';}
  function description(m){
    const date=m.date&&(window.sarvexFormatSceneDate?.(m.date)||m.date);
    return [m.platform,m.direction,m.relative_orbit!=null?'R'+String(m.relative_orbit).padStart(3,'0'):null,
      m.subswath,m.polarization,m.full_burst_id,date,Number.isFinite(m.bytes)?(m.bytes/2**30).toFixed(2)+' GiB':null]
      .filter(Boolean).join(' · ');
  }
  function iconButton(kind,label,fn){
    const b=button('',fn,'secondary asf-icon-button');
    b.title=label;b.setAttribute('aria-label',label);
    const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
    svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');
    const path=document.createElementNS(ns,'path');
    const paths={pause:'M8 5h3v14H8z M14 5h3v14h-3z',play:'M7 4l14 8-14 8z',
      download:'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',
      trash:'M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6m4-6v6'};
    path.setAttribute('d',paths[kind]);
    if(kind==='download'||kind==='trash')b.classList.add('asf-icon-outline');
    if(kind==='trash')b.classList.add('asf-icon-danger');
    svg.append(path);b.append(svg);return b;
  }
  function updateProgress(box,entry){
    const job=jobs.get(entry.job_id), state=stateOf(entry), p=job?.progress||{};
    const paused=Boolean(job?.pause_requested||entry.pause_requested);
    const names={QUEUED:tr('У черзі','Queued'),RUNNING:tr('Завантажується','Downloading'),
      CANCELLING:paused?tr('Призупиняється','Pausing'):tr('Зупиняється','Stopping'),
      COMPLETED:tr('Завершено','Completed'),FAILED:tr('Помилка','Failed'),
      CANCELLED:paused?tr('На паузі','Paused'):tr('Скасовано','Cancelled'),INTERRUPTED:tr('Перервано','Interrupted')};
    const bar=box.querySelector('.asf-progress-track'), fill=bar.firstElementChild, label=box.querySelector('.asf-progress-label');
    const done=p.completed_bytes,total=p.total_bytes;
    let percent=state==='COMPLETED'?100:Number.isFinite(done)&&Number.isFinite(total)&&total>0?
      Math.min(100,Math.max(0,100*done/total)):null;
    bar.classList.toggle('indeterminate',percent===null&&state==='RUNNING');
    bar.setAttribute('aria-label',names[state]||state);
    if(percent===null){bar.removeAttribute('aria-valuenow');fill.style.width='0%';}
    else{bar.setAttribute('aria-valuenow',String(percent));fill.style.width=percent+'%';}
    let message=names[state]||state;
    if(state==='COMPLETED')message+=' · 100%';
    else if(percent!==null)message+=' · '+percent.toFixed(1)+'% · '+(done/2**20).toFixed(1)+' / '+(total/2**20).toFixed(1)+' MiB';
    else if(state==='RUNNING')message=p.stage==='ASF_TRANSFER_BYTES'?message:tr('Очікування ASF…','Waiting for ASF…');
    const error=state==='FAILED'?job?.error?.message:null;
    if(error)message+=' · '+String(error).replace(/https?:\/\/\S+/gi,'[URL]').slice(0,240);
    label.textContent=message;
  }
  function progressView(entry){
    const box=element('div','asf-cart-progress'), bar=element('div','asf-progress-track');
    bar.setAttribute('role','progressbar');bar.setAttribute('aria-valuemin','0');bar.setAttribute('aria-valuemax','100');
    bar.append(element('div','asf-progress-fill'));box.append(bar,element('span','fine asf-progress-label'));
    updateProgress(box,entry);return box;
  }
  async function jobAction(e,action){
    const id=e.job_id, previous=jobs.get(id), changing=action==='pause'||action==='resume';
    if(changing){
      if(pendingActions.has(id))return;
      pendingActions.add(id);
      const stopping=action==='resume'&&previous?.state==='CANCELLING';
      jobs.set(id,{...(previous||{}),id,state:action==='pause'||stopping?'CANCELLING':'QUEUED',
        pause_requested:action==='pause'||stopping,resume_after_pause:stopping});
      render();
    }
    try{
      const result=await post('/api/jobs/'+encodeURIComponent(id)+'/'+action,{});
      if(action==='open-folder')tell((result.location==='cache'?tr('Тимчасові файли','Temporary files'):tr('Папка результатів','Results folder'))+': '+result.path);
      else {
        jobs.set(id,result);pendingActions.delete(id);render();
        await window.sarvexRefresh?.();
      }
    }catch(error){
      if(changing){previous?jobs.set(id,previous):jobs.delete(id);pendingActions.delete(id);render();}
      tell(error.message||tr('Не вдалося виконати дію.','Action failed.'));
    }
  }
  async function discardJob(id){
    if(pendingActions.has(id))return;
    pendingActions.add(id);
    try{
      const job=await post('/api/jobs/'+encodeURIComponent(id)+'/discard-asf',{});
      jobs.set(id,job);
      if(job.state==='COMPLETED'||job.discard_state==='DONE'){
        entries=entries.filter(e=>e.job_id!==id);save();
      }
      render();
      if(job.discard_note)tell(job.discard_note);
    }catch(error){tell(error.message||tr('Не вдалося видалити завантаження.','Could not remove download.'));}
    finally{pendingActions.delete(id);}
  }
  function row(e){
    const m=e.resolved||e.meta||{}, id=e.resolved?.id||e.id;
    const state=stateOf(e);
    const line=element('div','asf-cart-row '+directionClass(m)+(e.job_id?' state-'+state.toLowerCase():''));line.dataset.key=identity(e);
    const check=element('input');check.type='checkbox';check.checked=selected.has(identity(e));
    check.disabled=busy||!downloadable(e);check.setAttribute('aria-label',tr('Вибрати ','Select ')+id);
    check.onchange=()=>{check.checked?selected.add(identity(e)):selected.delete(identity(e));reset();save();render();};
    const body=element('div','asf-cart-file');
    const kind=e.kind==='BURST'?tr('Бурст','Burst'):tr('Повний SAFE','Full SAFE');
    const badge=element('span','asf-cart-badge', [kind,m.direction,m.relative_orbit!=null?'R'+String(m.relative_orbit).padStart(3,'0'):null]
      .filter(Boolean).join(' · '));
    const name=element('strong','asf-cart-name',id);
    body.append(badge,name,element('span','asf-cart-parameters',description(m)));
    if(state==='COMPLETED'){
      const missing=jobs.get(e.job_id)?.download_present===false;
      body.append(element('span','asf-complete-badge'+(missing?' missing':''),missing?
        tr('Файл відсутній · можна завантажити знову','File missing · download again'):
        tr('✓  Завантажено','✓  Downloaded')));
      if(missing)line.classList.add('state-missing');
    }
    if(e.job_id&&state!=='COMPLETED'){
      body.append(progressView(e));
      const path=jobs.get(e.job_id)?.output_directory;
      if(path)body.append(element('span','asf-cart-path fine',path));
    }
    const actions=element('div','asf-cart-row-actions');
    if(!e.job_id&&['BURST','PARENT_SAFE'].includes(e.kind)){
      const type=element('select','asf-cart-type');type.setAttribute('aria-label',tr('Тип завантаження','Download type'));
      for(const [value,label] of [['BURST',tr('Бурст','Burst')],['PARENT_SAFE',tr('Повний SAFE','Full SAFE')]]){
        const opt=element('option',null,label);opt.value=value;type.append(opt);
      }
      type.value=e.kind;type.disabled=busy;
      type.onchange=()=>{
        const old=identity(e),was=selected.delete(old),next=type.value+':'+e.id;
        if(entries.some(x=>x!==e&&identity(x)===next)){entries=entries.filter(x=>x!==e);}
        else{e.kind=type.value;delete e.resolved;if(was)selected.add(next);}
        reset();save();render();
      };actions.append(type);
    }
    const discarding=jobs.get(e.job_id)?.discard_state==='PENDING';
    if(e.job_id&&!discarding&&['QUEUED','RUNNING'].includes(state))
      actions.append(iconButton('pause',tr('Пауза','Pause'),()=>jobAction(e,'pause')));
    if(e.job_id&&!discarding&&state==='CANCELLING'&&(jobs.get(e.job_id)?.pause_requested||e.pause_requested)){
      const requested=Boolean(jobs.get(e.job_id)?.resume_after_pause);
      const waiting=iconButton('play',requested?tr('Очікуємо продовження','Resume requested'):
        tr('Продовжити після паузи','Resume after pause'),()=>jobAction(e,'resume'));
      waiting.disabled=requested||pendingActions.has(e.job_id);actions.append(waiting);
    }
    if(e.job_id&&!discarding&&['CANCELLED','INTERRUPTED','FAILED'].includes(state)&&jobs.get(e.job_id)?.resume_available)
      actions.append(iconButton('play',state==='FAILED'?tr('Повторити','Retry'):tr('Продовжити','Resume'),()=>jobAction(e,'resume')));
    if(available(e))actions.append(iconButton('download',tr('Завантажити','Download'),()=>prepare([e])));
    if(state==='COMPLETED'&&!discarding)
      actions.append(iconButton('download',tr('Завантажити повторно','Download again'),()=>prepare([e])));
    const remove=iconButton('trash',e.job_id?tr('Видалити незавершене або прибрати готове','Delete unfinished or remove completed'):tr('Прибрати','Remove'),()=>{
      if(e.job_id){discardJob(e.job_id);return;}
      entries=entries.filter(x=>x!==e);selected.delete(identity(e));reset();save();render();
    });
    remove.disabled=busy||discarding;actions.append(remove);
    if(discarding)body.append(element('span','fine',tr('Видаляємо незавершені файли…','Removing unfinished files…')));
    const discardNote=jobs.get(e.job_id)?.discard_state==='FAILED'&&jobs.get(e.job_id)?.discard_note;
    if(discardNote)body.append(element('span','fine',discardNote));
    const left=element('div','asf-cart-file-tools');
    if(e.job_id){
      if(downloadable(e))left.append(check);
      left.append(button(tr('У папці','Folder'),()=>jobAction(e,'open-folder'),'secondary'));
    }else left.append(check);
    line.append(left,body,actions);return line;
  }
  function render(){
    el('asf-cart-count').textContent=String(entries.length);
    el('asf-cart-open').setAttribute('aria-label',tr('Кошик завантаження','Download cart')+' · '+entries.length);
    el('asf-cart-summary').textContent=tr('Файлів','Files')+': '+entries.length+' · '+tr('Вибрано','Selected')+': '+selectedEntries().length;
    el('asf-cart-size').textContent=tr('Обсяг кошика','Cart size')+': '+sizeLabel(entries)+' · '+
      tr('Вибрані','Selected')+': '+sizeLabel(selectedEntries());
    const list=el('asf-cart-list');
    list.replaceChildren(...(entries.length?entries.map(row):[element('p','fine',tr('Кошик порожній. Позначте знімки в каталозі й додайте їх.','The cart is empty. Select scenes in the catalogue.'))]));
    const pending=entries.filter(downloadable);
    el('asf-cart-select-all').disabled=busy||!pending.length;
    el('asf-cart-select-all').textContent=selectedEntries().length===pending.length&&pending.length?
      tr('Зняти позначки','Deselect all'):tr('Позначити всі','Select all');
    el('asf-cart-clear').disabled=busy||!entries.length;
    const retry=el('asf-cart-retry');retry.hidden=!retryable().length;retry.disabled=busy;
    el('asf-cart-download').disabled=busy||!!prepared||!selectedEntries().length;
    el('asf-cart-submit').disabled=busy||!prepared;
    el('asf-cart-back').disabled=busy;
  }
  function open(){if(!dialog.open)dialog.showModal();render();}
  function load(){
    scope=key();entries=[];selected=new Set();busy=false;reset();
    let saved=scope==='session'?undefined:window.sarvexGetProjectCart?.(), legacy=false;
    try{
      if(saved===undefined){
        const old=JSON.parse(sessionStorage.getItem('sarvex-asf-cart:'+scope)||'[]');
        saved={entries:old,selected:null};legacy=scope!=='session'&&old.length>0;
      }
      if(Array.isArray(saved?.entries))entries=saved.entries.filter(e=>e&&['BURST','SAFE','PARENT_SAFE'].includes(e.kind)&&typeof e.id==='string').slice(0,200);
    }catch{}
    const availableIds=entries.filter(downloadable).map(identity);
    selected=new Set(Array.isArray(saved?.selected)?saved.selected.filter(id=>availableIds.includes(id)):availableIds);
    if(legacy){const project=scope;setTimeout(()=>{if(scope===project)save();},0);}
    render();
  }
  window.sarvexCartAdd=(kind,items)=>{
    if(busy||!['BURST','SAFE','PARENT_SAFE'].includes(kind))return;
    const next=new Map(entries.map(e=>[identity(e),e]));
    for(const item of items||[]){
      const id=item.id||item.granule_id;if(typeof id!=='string'||!id)continue;
      const entry={kind,id,meta:meta(item)},k=identity(entry);
      if(!next.has(k))next.set(k,entry);
    }
    open();
    if(next.size>200){tell(tr('Кошик вміщує до 200 записів. Зменште вибір.','The cart holds up to 200 entries. Reduce the selection.'));return;}
    entries=[...next.values()];selected=new Set(entries.filter(available).map(identity));busy=false;reset();save();render();render();
  };
  el('asf-cart-add').onclick=()=>window.sarvexCartAdd('BURST',window.sarvexMapGetCheckedProductDetails?.()||[]);
  el('asf-cart-open').onclick=open;el('asf-cart-close').onclick=()=>dialog.close();
  dialog.addEventListener('click',e=>{if(e.target===dialog){
    const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close();
  }});
  el('asf-cart-select-all').onclick=()=>{
    selected=selectedEntries().length===entries.filter(downloadable).length?new Set():new Set(entries.filter(downloadable).map(identity));
    reset();save();render();
  };
  el('asf-cart-clear').onclick=async()=>{
    if(entries.some(e=>e.job_id)&&!window.confirm(tr('Очистити кошик? Незавершені завантаження буде видалено, готові файли залишаться.','Clear the cart? Unfinished downloads will be deleted and completed files preserved.')))return;
    const ids=[...new Set(entries.map(e=>e.job_id).filter(Boolean))];
    entries=entries.filter(e=>e.job_id);selected.clear();reset();save();render();
    for(const id of ids)await discardJob(id);
  };
  el('asf-cart-retry').onclick=async()=>{
    if(busy)return;
    const ids=retryable(),project=scope;if(!ids.length)return;
    busy=true;render();let count=0;const errors=[];
    for(const id of ids){
      try{const job=await post('/api/jobs/'+encodeURIComponent(id)+'/resume',{});jobs.set(id,job);count++;}
      catch(error){errors.push(error.message);}
    }
    if(scope===project){
      window.sarvexCartJobsUpdated?.([...jobs.values()]);busy=false;render();
      tell(tr('Повторно додано до черги','Requeued')+': '+count+(errors.length?' · '+errors.join('; '):''));
    }
    await window.sarvexRefresh?.();
  };
  async function post(path,body){
    const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Insar-Request':'1'},body:JSON.stringify(body)});
    const data=await response.json();
    if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:tr('Запит ASF не виконано.','ASF request failed.'));
    return data;
  }
  async function prepare(list){
    list=list.filter(downloadable);
    if(busy||!list.length)return;
    reset();selected=new Set(list.map(identity));save();const version=generation;busy=true;render();
    tell(tr('Перевіряємо метадані ASF і місце на диску…','Checking ASF metadata and disk space…'));
    try{
      const result=await post('/api/asf-cart/prepare',{entries:list.map(({kind,id})=>({kind,id}))});
      if(version!==generation)return;
      prepared=result;
      for(const item of result.items){
        for(const source of item.sources||[]){
          const entry=entries.find(e=>identity(e)===identity(source));
          if(entry)entry.resolved={...meta(item),id:item.id};
        }
      }
      save();el('asf-cart-preview').replaceChildren(...result.items.map(item=>element('p','asf-cart-name',item.id+' · '+description(item))));
      el('asf-cart-preview-panel').hidden=false;el('asf-cart-confirmation').hidden=false;
      const size=(result.estimated_archive_bytes/2**30).toFixed(2)+' GiB';
      const unknown=result.unknown_sizes||0;
      el('asf-cart-confirm-summary').textContent=tr('Готово до завантаження','Ready to download')+': '+result.items.length+
        ' · '+(unknown?tr('орієнтовна верхня межа ','estimated upper bound '):'~')+size+
        (unknown?' · '+tr('невідомих розмірів','unknown sizes')+': '+unknown:'');
      el('asf-cart-confirm-path').textContent=tr('Папка завдань','Job folder')+': '+(result.output_root||'—')+
        tr(' · результати у підпапці завдання / output',' · results in each job’s output subfolder');
      const disk=result.disk||{};
      el('asf-cart-confirm-disk').textContent=tr('Додатково на диску','Additional disk space')+': '+
        formatBytes(disk.required_additional_bytes)+' · '+tr('вільно','free')+': '+formatBytes(disk.free_bytes)+
        ' · '+tr('резерв','reserve')+': '+formatBytes(disk.reserve_free_bytes);
      tell(tr('Метадані ASF і місце на диску перевірено. Підтвердьте завантаження.','ASF metadata and disk space checked. Confirm the download.'));
    }catch(error){if(version===generation)tell(error.message);}
    finally{if(version===generation){busy=false;render();}}
  }
  el('asf-cart-download').onclick=()=>prepare(selectedEntries());
  el('asf-cart-back').onclick=()=>{reset();render();};
  el('asf-cart-submit').onclick=async()=>{
    if(busy||!prepared)return;
    const result=prepared,version=generation,project=window.sarvexActiveProjectId||undefined;
    busy=true;render();tell(tr('Додаємо до черги…','Adding to queue…'));
    try{
      if(window.sarvexFlushProjectSave&&!await window.sarvexFlushProjectSave())throw new Error(tr('Спершу збережіть проект.','Save the project first.'));
      const response=await post('/api/asf-cart/submit',{token:result.token,confirm_download:true,project_id:project});
      if(version!==generation)return;
      // Keep each cart entry in place even when several bursts share one SAFE job.
      const replacements=new Map();
      for(const q of response.queued){
        const resolved=result.items.find(i=>i.kind===q.kind&&i.id===q.id);
        const update={job_id:q.job_id,job_state:'QUEUED',resolved:{...meta(resolved||{}),id:q.id}};
        for(const source of resolved?.sources||[{kind:q.kind,id:q.id}])replacements.set(identity(source),update);
      }
      entries=entries.map(entry=>({...entry,...(replacements.get(identity(entry))||{})}));
      selected=new Set(entries.filter(available).map(identity));busy=false;reset();save();render();
      tell(tr('Додано до черги','Queued')+': '+response.queued.length+
        (response.failed.length?' · '+tr('Помилки','Failures')+': '+response.failed.map(x=>x.id+' '+x.error).join('; '):'')+
        (response.project_warnings?.length?' · '+tr('Деякі завдання не прив’язано до проекту.','Some jobs were not linked to the project.'):''));
      window.sarvexRefresh?.();
    }catch(error){if(version===generation){busy=false;reset();render();tell(error.message+' '+tr('Перевірте чергу перед повторенням.','Check the queue before retrying.'));}}
    finally{if(version===generation){busy=false;render();}}
  };
  window.sarvexCartJobsUpdated=items=>{
    const incoming=new Map((items||[]).map(j=>[j.id,j]));
    for(const id of pendingActions)if(jobs.has(id))incoming.set(id,jobs.get(id));
    const availabilityChanged=entries.some(e=>e.job_id&&Boolean(jobs.get(e.job_id)?.resume_available)!==Boolean(incoming.get(e.job_id)?.resume_available));
    const presenceChanged=entries.some(e=>e.job_id&&jobs.get(e.job_id)?.download_present!==incoming.get(e.job_id)?.download_present);
    const discardChanged=entries.some(e=>e.job_id&&jobs.get(e.job_id)?.discard_state!==incoming.get(e.job_id)?.discard_state);
    jobs=incoming;
    let changed=false;
    const removed=entries.filter(e=>e.job_id&&incoming.get(e.job_id)?.discard_state==='DONE');
    if(removed.length){
      const note=removed.map(e=>incoming.get(e.job_id)?.discard_note).find(Boolean);
      entries=entries.filter(e=>!removed.includes(e));changed=true;
      if(note)tell(note);
    }
    for(const e of entries){
      const job=jobs.get(e.job_id),state=job?.state,paused=Boolean(job?.pause_requested);
      if(state&&(state!==e.job_state||paused!==Boolean(e.pause_requested))){
        e.job_state=state;e.pause_requested=paused;changed=true;
      }
    }
    if(changed||availabilityChanged||discardChanged||presenceChanged){if(changed)save();if(dialog.open)render();}
    else if(dialog.open)for(const line of el('asf-cart-list').querySelectorAll('[data-key]')){
      const e=entries.find(x=>identity(x)===line.dataset.key);
      if(e?.job_id){const box=line.querySelector('.asf-cart-progress');if(box)updateProgress(box,e);}
    }
  };
  // F5 toggles optional technical controls on the territory screen.
  let technicalVisible=false, technicalNotice, technicalTimer;
  document.addEventListener('keydown',event=>{
    const area=el('asf-stack-panel');
    if(event.key!=='F5'||event.ctrlKey||event.shiftKey||event.altKey||event.metaKey||
        !area?.getClientRects().length||document.querySelector('dialog[open]'))return;
    event.preventDefault();
    if(event.repeat)return;
    technicalVisible=!technicalVisible;
    const controls=[...document.querySelectorAll('[data-sarvex-technical]')];
    if(!technicalVisible&&controls.some(node=>node.contains(document.activeElement)))
      el('map-place-query')?.focus({preventScroll:true});
    for(const node of controls){
      node.hidden=!technicalVisible;
      if(!technicalVisible&&node.tagName==='DETAILS')node.open=false;
    }
    if(!technicalNotice){
      technicalNotice=element('div','sarvex-technical-notice');
      technicalNotice.setAttribute('role','status');document.body.append(technicalNotice);
    }
    technicalNotice.textContent=technicalVisible?tr('Технічні параметри показано','Technical settings shown'):
      tr('Технічні параметри приховано','Technical settings hidden');
    technicalNotice.hidden=false;
    clearTimeout(technicalTimer);technicalTimer=setTimeout(()=>{technicalNotice.hidden=true;},2000);
  });
  document.addEventListener('sarvex-project-context-changed',load);load();
})();

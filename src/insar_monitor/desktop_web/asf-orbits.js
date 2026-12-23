/* Discover selectable orbits after the preceding search filters are complete. */
(() => {
  const picker=$('asf-stack-relative-orbit'), descending=$('asf-desc-orbit'), status=$('asf-orbits-status'), dates=$('asf-date-bounds-status');
  const tr=(uk,en)=>window.sarvexT?.(uk,en)??uk;
  const issueLabels={
    INVALID_POLARIZATION:['поляризація','polarization'],INVALID_TIME:['час','time'],
    INVALID_FOOTPRINT:['геометрія','footprint'],MISSING_BURST_ID:['відсутній burst ID','missing burst ID'],
    BURST_ID_MISMATCH:['невідповідність burst ID','burst ID mismatch'],INVALID_ORBIT:['орбіта','orbit'],
    UNKNOWN_PLATFORM:['супутник','platform'],INVALID_DOWNLOAD_URL:['URL продукту','product URL'],
    SCENE_VALIDATION_FAILED:['перевірка продукту','product validation'],OTHER_INVALID_METADATA:['інші метадані','other metadata']
  };
  window.sarvexCatalogueProblem=result=>{
    const lines=[];
    if(!result.catalogue_complete)lines.push(tr('Каталог неповний через ліміти пошуку. Зменште період або територію.','The catalogue is incomplete. Reduce the date range or area.'));
    if(!result.metadata_valid){
      lines.push(tr('Частина метаданих ASF не пройшла перевірку. Планування заблоковано.','Some ASF metadata failed validation. Planning is blocked.'));
      const issues=Object.entries(result.metadata_issues||{}).map(([code,count])=>tr(...(issueLabels[code]||[code,code]))+' · '+count);
      if(issues.length)lines.push(issues.join(', '));
    }
    lines.push(tr('Прийнято продуктів','Accepted products')+': '+(result.product_count??0));
    return lines.join('\n');
  };
  let boundsKey=null, orbitKey=null, boundsVersion=0, orbitVersion=0, timer=null, preferred=null, baseError='', retryTimer=null;
  let choices={ASCENDING:[],DESCENDING:[]}, primaryDirection='ASCENDING';
  const widget=(select)=>select===picker?'asf-orbit':'asf-desc-orbit';
  const selectionSnapshot=()=>Object.fromEntries(Object.entries(choices).map(([d,ns])=>[d,[...ns]]));
  function updateWidget(select,direction){
    const id=widget(select), values=choices[direction];
    select.value=values.length?String(values[0]):'';
    const summary=$(id+'-summary');
    const labels=values.map(n=>'R'+String(n).padStart(3,'0'));
    summary.textContent=labels.length?labels.join(', '):tr('Оберіть орбіти','Select orbits');
    summary.title=labels.length?labels.join(', '):tr('Можна вибрати кілька орбіт','Multiple orbits can be selected');
  }
  function closePopover(id){
    const panel=$(id+'-popover'), trigger=$(id+'-summary');
    if(panel.matches(':popover-open'))panel.hidePopover();
    trigger.setAttribute('aria-expanded','false');
  }
  function positionPopover(id){
    const panel=$(id+'-popover'), trigger=$(id+'-summary'), r=trigger.getBoundingClientRect();
    const width=Math.min(Math.max(r.width,180),window.innerWidth-16);
    panel.style.width=width+'px';panel.style.maxHeight=Math.min(240,window.innerHeight-16)+'px';
    panel.style.left=Math.max(8,Math.min(r.left,window.innerWidth-width-8))+'px';
    const h=panel.getBoundingClientRect().height;
    panel.style.top=Math.max(8,Math.min(r.bottom+4+h<=window.innerHeight-8?r.bottom+4:r.top-h-4,window.innerHeight-h-8))+'px';
  }
  for(const id of ['asf-orbit','asf-desc-orbit']){
    const trigger=$(id+'-summary'), panel=$(id+'-popover');
    let timer=null, keyboard=false;
    const cancel=()=>{clearTimeout(timer);timer=null;};
    const later=event=>{
      if(event.pointerType==='touch'||keyboard)return;
      cancel();timer=setTimeout(()=>closePopover(id),250);
    };
    trigger.addEventListener('click',event=>{
      cancel();keyboard=event.detail===0;
      if(panel.matches(':popover-open'))closePopover(id);
      else{panel.showPopover();positionPopover(id);}
    });
    for(const el of [trigger,panel]){
      el.addEventListener('pointerenter',cancel);
      el.addEventListener('pointerleave',later);
      el.addEventListener('pointerdown',()=>{keyboard=false;cancel();});
      el.addEventListener('keydown',event=>{
        keyboard=true;cancel();
        if(event.key==='Escape'){closePopover(id);trigger.focus();}
      });
    }
    panel.addEventListener('toggle',()=>{
      trigger.setAttribute('aria-expanded',String(panel.matches(':popover-open')));
      if(!panel.matches(':popover-open'))cancel();
    });
    panel.addEventListener('focusout',event=>{
      if(keyboard&&event.relatedTarget&&!panel.contains(event.relatedTarget)&&event.relatedTarget!==trigger)closePopover(id);
    });
    window.addEventListener('resize',()=>{if(panel.matches(':popover-open'))positionPopover(id);});
    document.addEventListener('scroll',event=>{
      if(event.target===panel||!panel.matches(':popover-open'))return;
      const r=trigger.getBoundingClientRect();
      if(r.bottom<0||r.top>window.innerHeight)closePopover(id);
      else positionPopover(id);
    },true);
  }
  function notifySelection(select){
    window.sarvexRefreshFrames?.();
    select.dispatchEvent(new Event('change',{bubbles:true}));
  }
  const serverOffline=()=>tr('Локальний сервер не відповідає. Запустіть SARVEX і відкрийте його у новій вкладці.',
    'The local server is not responding. Start SARVEX and open its new tab.');
  function retryConnection(){
    if(retryTimer!==null)return;
    retryTimer=setTimeout(()=>{
      retryTimer=null;boundsKey=null;orbitKey=null;schedule();
    },8000);
  }
  function base() {
    baseError='';
    const raw=$('asf-stack-aoi').value.trim();
    if(!raw||$('asf-stack-points').value.trim())return null;
    let aoi;
    try {
      aoi=JSON.parse(raw);
      if(Array.isArray(aoi)&&aoi.length===4&&aoi.every(Number.isFinite)){
        const [w,s,e,n]=aoi;aoi={type:'Polygon',coordinates:[[[w,s],[e,s],[e,n],[w,n],[w,s]]]};
      }
      if(!window.sarvexMapIsRectangle?.(aoi))return null;
      window.sarvexMapValidateRectangle?.(aoi);
    }catch(error){
      baseError=error instanceof SyntaxError?tr('Перевірте координати прямокутника.','Check the rectangle coordinates.'):error.message;
      return null;
    }
    const platforms=[...document.querySelectorAll('.asf-platform:checked')].map(x=>x.value);
    const group=$('asf-group-id').value.trim().toUpperCase();
    if(!platforms.length||(group&&!/^[A-Z0-9_]{1,100}$/.test(group)))return null;
    const direction=$('asf-stack-direction').value;
    return {aoi,reference_buffer_m:0,platforms,directions:direction==='BOTH'?['ASCENDING','DESCENDING']:[direction],
      ...(group?{group_id:group}:{})};
  }
  const setupHint=()=>baseError||tr('Спочатку задайте область, обидві дати та фільтри каталогу.',
    'Set the area, both dates and catalogue filters first.');
  function clearPicker(label=tr('Спочатку налаштуйте пошук','Set up the search first')){
    if(preferred===null&&Object.values(choices).some(v=>v.length))preferred=selectionSnapshot();
    choices={ASCENDING:[],DESCENDING:[]};
    window.sarvexSetAvailableFrames?.(null);
    for(const select of [picker,descending]){
      select.replaceChildren(new Option(label,''));select.disabled=true;
      const id=widget(select);
      $(id+'-options').replaceChildren();
      $(id+'-summary').textContent=label;
      closePopover(id);
      $(id+'-summary').disabled=true;
    }
  }
  function syncLabels(){
    const both=$('asf-stack-direction').value==='BOTH';
    $('asf-desc-orbit-field').hidden=!both;
    $('asf-pair-option').hidden=!both;
    $('map-direction-legend').hidden=false;
    $('map-single-legend').hidden=true;
    $('asf-direction-filters').hidden=!(both&&document.querySelector('.product-row'));
    $('asf-orbit-label').textContent=both?tr('Висхідна орбіта','Ascending orbit'):tr('Відносна орбіта','Relative orbit');
  }
  function fillPicker(select,orbits,wanted,direction){
    const id=widget(select), options=$(id+'-options');
    select.replaceChildren(new Option(tr('Оберіть орбіти','Select orbits'),''));
    options.replaceChildren();
    const available=new Set(orbits.map(o=>Number(o.relative_orbit)));
    const requested=Array.isArray(wanted)?wanted:[wanted];
    choices[direction]=[...new Set(requested.map(Number).filter(n=>available.has(n)))];
    if(!choices[direction].length&&orbits.length===1)choices[direction]=[Number(orbits[0].relative_orbit)];
    for(const orbit of orbits){
      const n=Number(orbit.relative_orbit);
      select.add(new Option('R'+String(n).padStart(3,'0'),String(n)));
      const label=document.createElement('label'), check=document.createElement('input');
      label.className='orbit-option';check.type='checkbox';check.value=String(n);
      check.checked=choices[direction].includes(n);
      const text=document.createElement('span');text.textContent='R'+String(n).padStart(3,'0');
      label.append(check,text);options.append(label);
      check.onchange=()=>{
        const values=[...options.querySelectorAll('input:checked')].map(el=>Number(el.value));
        choices[direction]=values;updateWidget(select,direction);notifySelection(select);
      };
    }
    if(orbits.length){
      const clear=document.createElement('button');clear.type='button';clear.className='quiet orbit-clear';
      clear.textContent=tr('Очистити','Clear');
      clear.onclick=()=>{
        for(const check of options.querySelectorAll('input'))check.checked=false;
        choices[direction]=[];updateWidget(select,direction);notifySelection(select);
      };
      options.append(clear);
    }else options.textContent=tr('Орбіт не знайдено','No orbits found');
    select.disabled=!orbits.length;
    $(id+'-summary').disabled=!orbits.length;
    updateWidget(select,direction);
    if(!orbits.length)$(id+'-summary').textContent=tr('Орбіт не знайдено','No orbits found');
  }
  function orbitQuery(common){
    const start=$('asf-stack-start').value,end=$('asf-stack-end').value,type=$('asf-file-type').value;
    const swaths=[...document.querySelectorAll('.asf-subswath:checked')].map(x=>x.value);
    if(!common||!(type==='SLC'||swaths.length)||!window.sarvexValidCalendarDate?.(start)||
       !window.sarvexValidCalendarDate?.(end)||end<start)return null;
    return {...common,start,end,polarization:sarvexSearchChannel(),
      ...(type==='SLC'?{slc_polarization:$('asf-slc-polarization').value}:{subswaths:swaths})};
  }
  async function refresh(){
    syncLabels();
    const common=base(), nextBounds=common?JSON.stringify(common):null;
    if(nextBounds!==boundsKey){
      boundsKey=nextBounds;const version=++boundsVersion;
      window.sarvexSetCalendarBounds?.(null);
      if(common){
        dates.textContent=tr('Перевіряємо крайні дати burst в ASF…','Checking first and last burst dates in ASF…');
        api('/api/asf-availability',{phase:'bounds',product_type:'BURST',
          query:{...common,start:'2014-01-01',end:new Date().toISOString().slice(0,10)}})
          .then(data=>{
            if(version!==boundsVersion)return;
            window.sarvexSetCalendarBounds?.(data);
            if(data.first_date&&data.last_date){
              dates.textContent=tr(`Доступні дати burst в ASF: ${data.first_date} – ${data.last_date}.`,
                `ASF bursts: ${data.first_date} – ${data.last_date}.`);
            }else dates.textContent=tr('Burst для цієї області не знайдено.','No bursts found for this area.');
          }).catch(error=>{
            if(version===boundsVersion){
              dates.textContent=error instanceof TypeError?serverOffline():error.message;
              if(error instanceof TypeError)retryConnection();
            }
          });
      }else{dates.textContent='';status.textContent=tr('Оберіть прямокутник на карті.','Select a rectangle on the map.');}
    }
    const type=$('asf-file-type').value;
    const query=orbitQuery(common);
    const nextOrbit=query?JSON.stringify([type,query]):null;
    if(!query){status.textContent=setupHint();return;}
    if(nextOrbit===orbitKey)return;
    orbitKey=nextOrbit;const version=++orbitVersion;clearPicker(tr('Перевіряємо орбіти…','Checking orbits…'));
    status.textContent=tr('Автоматично перевіряємо орбіти ASF…','Automatically checking ASF orbits…');
    try{
      const result=await api('/api/asf-availability',{phase:'orbits',product_type:type,query});
      if(version!==orbitVersion)return;
      const orbits=result.orbits||[],count=orbits.length,both=common.directions.length===2;
      primaryDirection=both?'ASCENDING':common.directions[0];
      const wanted=direction=>preferred&&typeof preferred==='object'?preferred[direction]:preferred;
      fillPicker(picker,orbits.filter(o=>o.directions.includes(primaryDirection)),wanted(primaryDirection),primaryDirection);
      if(both)fillPicker(descending,orbits.filter(o=>o.directions.includes('DESCENDING')),wanted('DESCENDING'),'DESCENDING');
      preferred=null;
      window.sarvexSetAvailableFrames?.(result.frames||[],result.catalogue_complete);
      if(picker.value||descending.value)window.sarvexProjectSearchDraftChanged?.();
      status.textContent=tr(`Доступних орбіт: ${count}.`,`Available orbits: ${count}.`)+
        (result.catalogue_complete?'':tr(' Список може бути неповним.',' The list may be incomplete.'));
      if(!count&&result.catalogue_complete&&type==='SLC'&&query.slc_polarization!=='ANY')
        status.textContent+=tr(' SAFE фільтрується за точним набором поляризацій. Спробуйте «Будь-який».',
          ' SAFE uses the exact polarization set. Try “Any”.');
    }catch(error){
      if(version===orbitVersion){
        clearPicker(tr('Не вдалося перевірити','Could not check'));
        status.textContent=error instanceof TypeError?serverOffline():error.message;
        if(error instanceof TypeError)retryConnection();
      }
    }
  }
  function schedule(){
    // Invalidate in-flight responses immediately when form values change.
    const common=base(), b=common?JSON.stringify(common):null;
    if(b!==boundsKey){++boundsVersion;boundsKey=null;dates.textContent='';}
    const q=orbitQuery(common),type=$('asf-file-type').value;
    if((q?JSON.stringify([type,q]):null)!==orbitKey){
      ++orbitVersion;orbitKey=null;clearPicker();status.textContent=q?tr('Очікуємо перевірку орбіт…','Waiting to check orbits…'):setupHint();
    }
    clearTimeout(timer);timer=setTimeout(refresh,900);
  }
  window.sarvexInvalidateOrbitChoices=schedule;
  window.sarvexRestoreOrbit=value=>{
    preferred=value&&typeof value==='object'?value:/^\d+$/.test(String(value??''))?Number(value):null;
    choices={ASCENDING:[],DESCENDING:[]};
    ++orbitVersion;orbitKey=null;clearPicker();schedule();
  };
  window.sarvexOrbitDraft=()=>{
    const direction=$('asf-stack-direction').value;
    const dirs=direction==='BOTH'?['ASCENDING','DESCENDING']:
      ['ASCENDING','DESCENDING'].includes(direction)?[direction]:[];
    return Object.fromEntries(dirs.map(d=>[d,[...choices[d]]]));
  };
  window.sarvexSelectedOrbits=()=>{
    const selected=window.sarvexOrbitDraft();
    return Object.keys(selected).length&&Object.values(selected).every(ns=>ns.length)?selected:null;
  };
  window.sarvexRequireOrbit=()=>{
    const query=orbitQuery(base()), key=query?JSON.stringify([$('asf-file-type').value,query]):null;
    if(!key||key!==orbitKey||!window.sarvexSelectedOrbits())
      throw new Error(tr('Налаштуйте пошук і оберіть хоча б одну орбіту для кожного напрямку.',
        'Configure the search and select at least one orbit per direction.'));
  };
  for(const el of [picker,descending])el.addEventListener('change',()=>window.sarvexProjectSearchDraftChanged?.());
  for(const el of document.querySelectorAll('#asf-stack-aoi,#asf-stack-start,#asf-stack-end,#asf-stack-direction,#asf-stack-polarization,#asf-file-type,#asf-group-id,#asf-slc-polarization,.asf-platform,.asf-subswath')){
    el.addEventListener('input',schedule);el.addEventListener('change',schedule);
  }
  schedule();
})();

/* Optional ESA frame filter, derived from the current orbit availability response. */
(() => {
  const $=id=>document.getElementById(id);
  const tr=(uk,en)=>window.sarvexT?.(uk,en)??uk;
  const field=$('asf-frame-field'), trigger=$('asf-frame-summary');
  const panel=$('asf-frame-popover'), options=$('asf-frame-options'), help=$('asf-frame-help');
  let records=null, complete=false, wanted=[], notice='';
  const valid=n=>Number.isInteger(n)&&n>=0&&n<=7200;
  const format=n=>String(n);
  const unique=ns=>[...new Set(ns.filter(valid))].sort((a,b)=>a-b);
  function available(){
    const selected=window.sarvexOrbitDraft?.()||{};
    return unique((records||[]).filter(r=>selected[r.direction]?.includes(r.relative_orbit))
      .flatMap(r=>r.frame_numbers||[]));
  }
  function close(){if(panel.matches(':popover-open'))panel.hidePopover();trigger.setAttribute('aria-expanded','false');}
  function position(){
    const r=trigger.getBoundingClientRect(), width=Math.min(Math.max(r.width,180),window.innerWidth-16);
    panel.style.width=width+'px';panel.style.maxHeight=Math.min(240,window.innerHeight-16)+'px';
    panel.style.left=Math.max(8,Math.min(r.left,window.innerWidth-width-8))+'px';
    const h=panel.getBoundingClientRect().height;
    panel.style.top=Math.max(8,Math.min(r.bottom+4+h<=window.innerHeight-8?r.bottom+4:r.top-h-4,window.innerHeight-h-8))+'px';
  }
  function changed(){
    notice='';render();
    window.sarvexInvalidateSearch?.();
    window.sarvexProjectSearchDraftChanged?.();
  }
  function render(){
    const full=$('asf-file-type').value==='SLC';
    field.hidden=!full;
    const frames=available(), selected=window.sarvexOrbitDraft?.()||{};
    const hasOrbit=Object.values(selected).some(ns=>ns.length);
    options.replaceChildren();
    trigger.disabled=!full||!records||!hasOrbit||(!frames.length&&!wanted.length);
    if(trigger.disabled)close();
    trigger.textContent=wanted.length?wanted.map(format).join(', '):tr('Усі доступні','All available');
    trigger.title=trigger.textContent;
    const hints=[];
    if(!records||!hasOrbit)hints.push(tr('Оберіть відносну орбіту.','Select a relative orbit.'));
    else if(!frames.length)hints.push(tr('Номери Frame у метаданих не знайдено.','No frame numbers found in metadata.'));
    else hints.push(tr('Доступних Frame: ','Available frames: ')+frames.length+'.');
    if(records&&!complete)hints.push(tr('Список може бути неповним.','The list may be incomplete.'));
    if(notice)hints.push(notice);
    help.textContent=hints.join(' ');
    if(!records||!hasOrbit)return;
    // Keep previously selected values visible when a capped response omits them.
    for(const n of unique([...frames,...wanted])){
      const label=document.createElement('label'), check=document.createElement('input'), text=document.createElement('span');
      label.className='orbit-option';check.type='checkbox';check.value=String(n);check.checked=wanted.includes(n);
      text.textContent=format(n)+(frames.includes(n)?'':tr(' · поза списком',' · outside list'));
      label.append(check,text);options.append(label);
      check.onchange=()=>{
        wanted=check.checked?unique([...wanted,n]):wanted.filter(x=>x!==n);
        changed();
        options.querySelector('input[value="'+n+'"]')?.focus();
      };
    }
    const all=document.createElement('button');all.type='button';all.className='quiet orbit-clear';
    all.textContent=tr('Усі без обмеження','All without restriction');
    all.onclick=()=>{wanted=[];changed();close();};options.append(all);
  }
  window.sarvexSelectedFrames=()=>field.hidden?[]:[...wanted];
  window.sarvexFrameDraft=()=>[...wanted];
  window.sarvexRefreshFrames=()=>{
    if(records&&complete){
      const frames=available();
      const selected=window.sarvexOrbitDraft?.()||{};
      if(Object.values(selected).some(ns=>ns.length)&&wanted.some(n=>!frames.includes(n))){
        wanted=wanted.filter(n=>frames.includes(n));
        notice=tr('Недоступні для вибраних орбіт номери знято.','Frames unavailable for the selected orbits were cleared.');
      }
    }
    render();
  };
  window.sarvexSetAvailableFrames=(rows,isComplete=false)=>{
    records=rows;complete=isComplete===true;window.sarvexRefreshFrames();
  };
  window.sarvexRestoreFrames=values=>{wanted=unique(Array.isArray(values)?values:[]);notice='';render();};
  trigger.addEventListener('click',()=>{
    if(panel.matches(':popover-open'))close();
    else{panel.showPopover();position();}
  });
  let leaveTimer=null, keyboard=false;
  const cancel=()=>{clearTimeout(leaveTimer);leaveTimer=null;};
  for(const el of [trigger,panel]){
    el.addEventListener('pointerenter',cancel);
    el.addEventListener('pointerleave',event=>{
      if(event.pointerType==='touch'||keyboard)return;
      cancel();leaveTimer=setTimeout(close,250);
    });
    el.addEventListener('pointerdown',()=>{keyboard=false;cancel();});
    el.addEventListener('keydown',event=>{
      keyboard=true;cancel();
      if(event.key==='Escape'){close();trigger.focus();}
    });
  }
  panel.addEventListener('toggle',()=>trigger.setAttribute('aria-expanded',String(panel.matches(':popover-open'))));
  window.addEventListener('resize',()=>{if(panel.matches(':popover-open'))position();});
  document.addEventListener('scroll',event=>{
    if(event.target===panel||!panel.matches(':popover-open'))return;
    const r=trigger.getBoundingClientRect();
    if(r.bottom<0||r.top>window.innerHeight)close();else position();
  },true);
  $('asf-file-type').addEventListener('change',render);
  render();
})();

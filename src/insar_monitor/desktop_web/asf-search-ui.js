'use strict';
(() => {
  const $=id=>document.getElementById(id);
  const dialog=$('asf-calendar-dialog'), grid=$('asf-calendar-grid');
  const tr=(uk,en)=>document.documentElement.lang==='en'?en:uk;
  const locale=()=>document.documentElement.lang==='en'?'en-GB':'uk-UA';
  const pad=n=>String(n).padStart(2,'0');
  const iso=(y,m,d)=>String(y).padStart(4,'0')+'-'+pad(m+1)+'-'+pad(d);
  function parseDate(value) {
    const match=/^(\d{4})-(\d{2})-(\d{2})$/.exec(value||'');
    if(!match)return null;
    const y=Number(match[1]),m=Number(match[2])-1,d=Number(match[3]);
    if(y<1000||m<0||m>11||d<1||d>31)return null;
    const date=new Date(Date.UTC(y,m,d));
    return date.getUTCFullYear()===y&&date.getUTCMonth()===m&&date.getUTCDate()===d?{y,m,d}:null;
  }
  const todayIso=()=>new Date().toISOString().slice(0,10);
  const earliest='2014-01-01';
  let bounds=null, noDates=false;
  window.sarvexValidCalendarDate=value=>Boolean(parseDate(value)&&value>=earliest&&value<=todayIso());
  window.sarvexFormatSceneDate=value=>{
    if(!value)return '';
    const date=new Date(value);
    if(!Number.isFinite(date.getTime()))return '';
    return new Intl.DateTimeFormat(locale(),{year:'numeric',month:'short',day:'numeric',
      hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23',timeZone:'UTC'}).format(date)+' UTC';
  };
  let target=null, y=0,m=0,d=1,view='years',pageStart=2000, selected='';
  const monthName=month=>new Intl.DateTimeFormat(locale(),{month:'long',timeZone:'UTC'}).format(new Date(Date.UTC(2000,month,1)));
  const makeButton=(text,action,active=false)=>{
    const b=document.createElement('button');b.type='button';b.textContent=text;
    if(active)b.classList.add('calendar-selected');
    b.addEventListener('click',action);return b;
  };
  const pageFor=year=>2003+Math.max(0,Math.floor((year-2003)/24))*24;
  const minDate=()=>bounds?.first_date||earliest;
  const maxDate=()=>bounds?.last_date||todayIso();
  const overlaps=(first,last)=>!noDates&&last>=minDate()&&first<=maxDate();
  window.sarvexSetCalendarBounds=value=>{
    noDates=Boolean(value&&value.first_date===null&&value.last_date===null);
    bounds=value&&parseDate(value.first_date)&&parseDate(value.last_date)&&value.first_date<=value.last_date?value:null;
    if(dialog.open)render();
  };
  function render(focusGrid=false) {
    grid.replaceChildren();grid.dataset.view=view;
    const title=$('asf-calendar-title'),prev=$('asf-calendar-prev'),next=$('asf-calendar-next');
    title.textContent=view==='years'?pageStart+' – '+(pageStart+23):view==='months'?String(y):monthName(m)+' '+y;
    title.disabled=view==='years';
    $('asf-calendar-step').textContent=view==='years'?tr('Оберіть рік','Choose a year'):
      view==='months'?tr('Оберіть місяць','Choose a month'):tr('Оберіть день','Choose a day');
    prev.setAttribute('aria-label',tr('Назад','Previous'));next.setAttribute('aria-label',tr('Вперед','Next'));
    $('asf-calendar-close').textContent=tr('Скасувати','Cancel');
    const minYear=Number(minDate().slice(0,4)),maxYear=Number(maxDate().slice(0,4));
    prev.disabled=view==='years'?pageStart<=2003:view==='months'?y<=minYear:iso(y,m,1)<=minDate();
    next.disabled=view==='years'?pageStart+23>=maxYear:view==='months'?y>=maxYear:
      iso(y,m,new Date(Date.UTC(y,m+1,0)).getUTCDate())>=maxDate();
    if(view==='years'){
      for(let year=pageStart;year<=pageStart+23;year++){
        const b=makeButton(String(year),()=>{y=year;view='months';render(true);},year===y);
        b.disabled=!overlaps(iso(year,0,1),iso(year,11,31));grid.append(b);
      }
    }else if(view==='months'){
      for(let month=0;month<12;month++){
        const b=makeButton(monthName(month),()=>{m=month;view='days';render(true);},month===m);
        b.disabled=!overlaps(iso(y,month,1),iso(y,month,new Date(Date.UTC(y,month+1,0)).getUTCDate()));grid.append(b);
      }
    }else{
      const weekdays=new Intl.DateTimeFormat(locale(),{weekday:'short',timeZone:'UTC'});
      for(let i=0;i<7;i++){const s=document.createElement('span');s.className='calendar-weekday';
        s.textContent=weekdays.format(new Date(Date.UTC(2024,0,1+i)));grid.append(s);}
      const offset=(new Date(Date.UTC(y,m,1)).getUTCDay()+6)%7;
      for(let i=0;i<offset;i++){const s=document.createElement('span');s.setAttribute('aria-hidden','true');grid.append(s);}
      const days=new Date(Date.UTC(y,m+1,0)).getUTCDate();
      for(let day=1;day<=days;day++){
        const b=makeButton(String(day),()=>{
        target.value=iso(y,m,day);target.setCustomValidity('');
        target.dispatchEvent(new Event('input',{bubbles:true}));target.dispatchEvent(new Event('change',{bubbles:true}));
        dialog.close();
        },iso(y,m,day)===selected);
        b.disabled=!overlaps(iso(y,m,day),iso(y,m,day));grid.append(b);
      }
    }
    if(focusGrid)(grid.querySelector('.calendar-selected:not(:disabled)')||grid.querySelector('button:not(:disabled)'))?.focus();
  }
  function move(delta) {
    if(view==='years')pageStart=Math.max(2003,pageStart+delta*24);
    else if(view==='months')y=Math.max(2014,Math.min(Number(todayIso().slice(0,4)),y+delta));
    else{const date=new Date(Date.UTC(y,m+delta,1));const year=date.getUTCFullYear();
      if(year>=1000&&year<=9999){y=year;m=date.getUTCMonth();}}
    render();
  }
  $('asf-calendar-prev').onclick=()=>move(-1);$('asf-calendar-next').onclick=()=>move(1);
  $('asf-calendar-title').onclick=()=>{
    if(view==='days')view='months';else if(view==='months'){view='years';pageStart=pageFor(y);}
    render(true);
  };
  $('asf-calendar-close').onclick=()=>dialog.close();
  let opener=null;
  dialog.addEventListener('close',()=>{opener?.focus();target=null;});
  for(const button of document.querySelectorAll('.asf-calendar-open')){
    button.setAttribute('aria-haspopup','dialog');button.setAttribute('aria-controls','asf-calendar-dialog');
    button.addEventListener('click',()=>{
      opener=button;target=$(button.dataset.dateTarget);selected=target.value;
      const initial=selected||todayIso();
      const clamped=initial<minDate()?minDate():initial>maxDate()?maxDate():initial;
      const date=parseDate(clamped)||parseDate(maxDate());
      ({y,m,d}=date);pageStart=pageFor(y);view='years';render();dialog.showModal();
      (grid.querySelector('.calendar-selected:not(:disabled)')||grid.querySelector('button:not(:disabled)'))?.focus();
    });
    const input=$(button.dataset.dateTarget);
    input.addEventListener('input',()=>input.setCustomValidity(
      !input.value||window.sarvexValidCalendarDate(input.value)?'':tr('Введіть дату від 2014 року до сьогодні.','Enter a date from 2014 through today.')));
  }
  function syncType(){
    const channel=$('asf-stack-polarization'),slc=$('asf-slc-polarization');
    if(!['VV','VH','HH','HV'].includes(channel.value))channel.value=sarvexPolarizationChannel(channel.value);
    if(!['ANY','VV','VH','HH','HV','VV+VH','HH+HV'].includes(slc.value))slc.value='ANY';
    const full=$('asf-file-type').value==='SLC';
    $('asf-frame-field').hidden=!full;
    $('asf-burst-pol-field').hidden=full;$('asf-slc-pol-field').hidden=!full;
    $('asf-stack-search').hidden=full;$('asf-full-slc-search').hidden=!full;
    for(const el of document.querySelectorAll('.asf-subswath'))el.closest('.filter-group').hidden=full;
  }
  window.sarvexSearchUiSync=syncType;
  $('asf-file-type').addEventListener('change',()=>{
    syncType();window.sarvexRestoreOrbit?.(null);
    window.sarvexInvalidateSearch?.();window.sarvexProjectSearchDraftChanged?.();
  });
  for(const id of ['asf-group-id','asf-slc-polarization']){
    const el=$(id);
    for(const event of ['input','change'])el.addEventListener(event,()=>{
      window.sarvexInvalidateSearch?.();window.sarvexProjectSearchDraftChanged?.();
    });
  }
  $('asf-group-id').addEventListener('blur',()=>{$('asf-group-id').value=$('asf-group-id').value.trim().toUpperCase();});
  syncType();
})();

'use strict';
(() => {
  const SVG='http://www.w3.org/2000/svg', views=new Map(), responses=new Map();
  const tr=(a,b)=>window.sarvexT?.(a,b)??a;
  const node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;return e;};
  const svg=(tag,attrs={})=>{const e=document.createElementNS(SVG,tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);return e;};
  const btn=(text,fn)=>{const b=node('button','secondary',text);b.type='button';b.onclick=fn;return b;};
  const dateLabel=d=>d?.length===8?d.slice(0,4)+'-'+d.slice(4,6)+'-'+d.slice(6):d;
  function project([lon,lat],z){const n=256*2**z,s=Math.sin(Math.max(-85.0511,Math.min(85.0511,lat))*Math.PI/180);
    return [(lon+180)/360*n,(.5-Math.log((1+s)/(1-s))/(4*Math.PI))*n];}
  function unproject([x,y],z){const n=256*2**z;return [x/n*360-180,180/Math.PI*Math.atan(Math.sinh(Math.PI*(1-2*y/n)))];}
  const bounds=(a,b)=>[Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])];
  const inBox=(p,b)=>p[0]>=b[0]&&p[0]<=b[2]&&p[1]>=b[1]&&p[1]<=b[3];
  function inside(p,ring){let hit=false;for(let i=0,j=ring.length-1;i<ring.length;j=i++){
    const a=ring[i],b=ring[j];if((a[1]>p[1])!==(b[1]>p[1])&&p[0]<(b[0]-a[0])*(p[1]-a[1])/(b[1]-a[1])+a[0])hit=!hit;
  }return hit;}
  function crosses(a,b,c,d){
    const cross=(p,q,r)=>(q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0]);
    const overlap=(a,b,c,d)=>Math.max(Math.min(a,b),Math.min(c,d))<=Math.min(Math.max(a,b),Math.max(c,d));
    return overlap(a[0],b[0],c[0],d[0])&&overlap(a[1],b[1],c[1],d[1])&&
      cross(a,b,c)*cross(a,b,d)<=0&&cross(c,d,a)*cross(c,d,b)<=0;
  }
  function intersects(ring,b){
    const corners=[[b[0],b[1]],[b[2],b[1]],[b[2],b[3]],[b[0],b[3]]];
    if(ring.some(p=>inBox(p,b))||corners.some(p=>inside(p,ring)))return true;
    return ring.some((p,i)=>corners.some((c,j)=>crosses(p,ring[(i+1)%ring.length],c,corners[(j+1)%4])));
  }
  function request(options,date){
    const {stackId:id,paths,swath,polarization}=options;
    const key=JSON.stringify([id,paths,swath,polarization,date||'']);
    const url=paths?'/api/local-safe/footprints':'/api/asf-stacks/'+encodeURIComponent(id)+'/footprints'+
      (date?'?date='+encodeURIComponent(date):'');
    const init=paths?{method:'POST',headers:{'Content-Type':'application/json','X-Insar-Request':'1'},
      body:JSON.stringify({paths,swath,polarization,date:date||null})}:{};
    if(!responses.has(key))responses.set(key,fetch(url,init).then(async r=>{
        const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:tr('Не вдалося прочитати SAFE.','Could not read SAFE.'));
        return data;
      }).catch(e=>{responses.delete(key);throw e;}));
    return responses.get(key);
  }
  function mount(host,options){
    const {stackId,reference,swath,polarization,onReference,onSelection,selected,scope}=options;
    const outer=node('div','processing-area-editor');host.append(outer);
    const status=node('p','fine');status.setAttribute('role','status');
    const row=node('label','processing-field');row.append(node('span',null,tr('Майстерзнімок','Master image')));
    const select=node('select');select.setAttribute('aria-label',tr('Майстерзнімок','Master image'));row.append(select);outer.append(row,status);
    const body=node('div');outer.append(body);
    const key=scope+':'+stackId+':'+reference;
    const view=views.get(key)||{center:null,zoom:8,box:null,mode:'pan'};views.set(key,view);
    let data,dates,selectedSet=new Set(selected.map(Number)),map,tiles,colorTiles,canvas,observer,drag=null;
    const clipId='area-clip-'+Math.random().toString(36).slice(2);
    const tileCache=new Map();
    const fail=e=>{if(outer.isConnected)status.textContent=e.message||String(e);};
    const option=(value,label)=>{const o=node('option',null,label);o.value=value;return o;};
    select.append(option('',tr('Оберіть дату','Choose a date')));
    select.onchange=()=>onReference(select.value);
    request(options).then(meta=>{
      if(!outer.isConnected)return;
      dates=meta.dates;
      for(const d of meta.dates)select.append(option(d,dateLabel(d)));
      select.value=reference||'';
      if(!reference){status.textContent=tr('Оберіть майстерзнімок для перегляду його burst.','Choose a master image to view its bursts.');return;}
      if(!meta.dates.includes(reference)){status.textContent=tr('Оберіть майстерзнімок із поточного набору.','Select a master from the current set.');return;}
      return request(options,reference).then(result=>{
        if(!outer.isConnected)return;
        if(result.swath!==swath||result.polarization!==polarization)throw Error(tr('Параметри IW або поляризація не відповідають SAFE.','IW or polarization differs from the SAFE.'));
        data=result.bursts;build();
      });
    }).catch(fail);
    function build(){
      status.textContent=tr('Контури приблизні за сіткою SAFE. Пунктир позначає доступні burst, блакитний колір — обрані. Вибір діє на цілі burst.','Outlines use the SAFE grid. Dashed lines show available bursts, cyan shows selected bursts. Selection applies to whole bursts.');
      const tools=node('div','processing-area-tools');
      const pan=btn(tr('Рух карти','Pan'),()=>mode('pan')), draw=btn(tr('Прямокутник','Rectangle'),()=>mode('draw'));
      const zoom=(d)=>{view.zoom=Math.max(2,Math.min(14,view.zoom+d));paint();};
      tools.append(pan,draw,btn('−',()=>zoom(-1)),btn('+',()=>zoom(1)),btn(tr('Усі контури','Fit all'),()=>{fit();paint();}));
      map=node('div','processing-area-map');map.tabIndex=0;map.setAttribute('aria-label',tr('Карта вибору burst','Burst selection map'));
      tiles=node('div','processing-area-tiles');colorTiles=node('div','processing-area-color-tiles');
      colorTiles.style.clipPath='url(#'+clipId+')';
      canvas=svg('svg',{'aria-hidden':'true'});map.append(tiles,colorTiles,canvas);
      const credit=node('small','processing-area-credit','EOxCloudless · Sentinel-2 2025');map.append(credit);
      const actions=node('div','processing-area-tools');
      const apply=btn(tr('Обрати burst в області','Select bursts in area'),()=>{
        if(!view.box)return;
        change(data.filter(b=>intersects(b.ring,view.box)).map(b=>b.index));
      });
      const all=btn(tr('Обрати всі','Select all'),()=>change(data.map(b=>b.index)));
      const clear=btn(tr('Очистити область','Clear area'),()=>{view.box=null;paint();updateList();});
      actions.append(apply,all,clear);
      const list=node('div','processing-area-list');
      function updateList(){
        apply.disabled=!view.box;clear.disabled=!view.box;
        list.replaceChildren();
        for(const b of data){
          const lab=node('label','processing-area-choice'),check=node('input');check.type='checkbox';check.checked=selectedSet.has(b.index);
          check.onchange=()=>{const next=new Set(selectedSet);check.checked?next.add(b.index):next.delete(b.index);change([...next]);};
          lab.append(check,node('span',null,'Burst '+b.index));list.append(lab);
        }
      }
      function change(indices){selectedSet=new Set(indices);updateList();paint();onSelection([...selectedSet].sort((a,b)=>a-b),dates);}
      function mode(m){view.mode=m;pan.setAttribute('aria-pressed',String(m==='pan'));draw.setAttribute('aria-pressed',String(m==='draw'));map.dataset.mode=m;}
      body.append(tools,map,actions,list);mode(view.mode);updateList();
      const pos=e=>{const r=map.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top];};
      const geo=p=>{const c=project(view.center,view.zoom);return unproject([c[0]+p[0]-map.clientWidth/2,c[1]+p[1]-map.clientHeight/2],view.zoom);};
      map.onpointerdown=e=>{
        if(e.button!==0||!view.center)return;const p=pos(e);
        drag={p,center:project(view.center,view.zoom),start:geo(p),oldBox:view.box};
        map.setPointerCapture(e.pointerId);e.preventDefault();
      };
      map.onpointermove=e=>{
        if(!drag)return;const p=pos(e);
        if(view.mode==='draw')view.box=bounds(drag.start,geo(p));
        else view.center=unproject([drag.center[0]+drag.p[0]-p[0],drag.center[1]+drag.p[1]-p[1]],view.zoom);
        paint();
      };
      map.onpointerup=e=>{if(!drag)return;const p=pos(e);
        if(view.mode==='draw'&&Math.hypot(p[0]-drag.p[0],p[1]-drag.p[1])<3)view.box=drag.oldBox;
        drag=null;updateList();paint();};
      map.onpointercancel=()=>{if(drag&&view.mode==='draw')view.box=drag.oldBox;drag=null;paint();};
      if(!view.center)fit();
      observer=new ResizeObserver(()=>{if(!outer.isConnected){observer.disconnect();return;}if(!view.center)fit();paint();});
      observer.observe(map);requestAnimationFrame(()=>{if(outer.isConnected){if(!view.center)fit();paint();}});
    }
    function fit(){
      const points=data.flatMap(b=>b.ring);if(!points.length||!map||!map.clientWidth||!map.clientHeight)return;
      const p=points.map(v=>project(v,0)),xs=p.map(v=>v[0]),ys=p.map(v=>v[1]);
      const x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys);
      view.center=unproject([(x0+x1)/2,(y0+y1)/2],0);
      const w=Math.max(100,map.clientWidth-36),h=Math.max(100,map.clientHeight-36);
      view.zoom=Math.max(2,Math.min(14,Math.floor(Math.log2(Math.min(w/Math.max(x1-x0,1e-6),h/Math.max(y1-y0,1e-6))))));
    }
    function paint(){
      if(!map||!view.center)return;
      const w=map.clientWidth,h=map.clientHeight;if(!w||!h)return;
      const c=project(view.center,view.zoom),left=c[0]-w/2,top=c[1]-h/2,z=view.zoom,n=2**z;
      const screen=p=>{const q=project(p,z);return [q[0]-left,q[1]-top];};
      const tileKey=[z,Math.floor(left),Math.floor(top),w,h].join(':');
      if(tiles.dataset.key!==tileKey){
        const tileList=[],keep=new Set();
        for(let y=Math.max(0,Math.floor(top/256));y<=Math.min(n-1,Math.floor((top+h)/256));y++)
          for(let x=Math.floor(left/256);x<=Math.floor((left+w)/256);x++){
            const xx=((x%n)+n)%n,k=[z,x,y].join(':');keep.add(k);
            let img=tileCache.get(k);
            if(!img){img=node('img');img.alt='';img.draggable=false;
              img.src='/api/basemap/tile/2025/'+z+'/'+y+'/'+xx;tileCache.set(k,img);}
            img.style.left=(x*256-left)+'px';img.style.top=(y*256-top)+'px';tileList.push(img);
          }
        for(const k of tileCache.keys())if(!keep.has(k))tileCache.delete(k);
        tiles.dataset.key=tileKey;tiles.replaceChildren(...tileList);
        colorTiles.replaceChildren(...tileList.map(img=>img.cloneNode(true)));
      }
      canvas.setAttribute('viewBox','0 0 '+w+' '+h);canvas.replaceChildren();
      const points=ring=>ring.map(p=>screen(p).join(',')).join(' ');
      const maskId='area-mask-'+Math.random().toString(36).slice(2);
      const defs=svg('defs'),mask=svg('mask',{id:maskId,maskUnits:'userSpaceOnUse',x:0,y:0,width:w,height:h});
      const clip=svg('clipPath',{id:clipId,clipPathUnits:'userSpaceOnUse'});
      mask.append(svg('rect',{width:w,height:h,fill:'white'}));
      for(const b of data)if(selectedSet.has(b.index)){
        mask.append(svg('polygon',{points:points(b.ring),fill:'black'}));
        clip.append(svg('polygon',{points:points(b.ring)}));
      }
      defs.append(mask,clip);canvas.append(defs,svg('rect',{width:w,height:h,fill:'#09121b',opacity:'.64',mask:'url(#'+maskId+')'}));
      for(const b of data)if(!selectedSet.has(b.index))canvas.append(svg('polygon',{points:points(b.ring),fill:'none',stroke:'#8296a5','stroke-opacity':'.7','stroke-dasharray':'4 4','stroke-width':1}));
      for(const b of data)if(selectedSet.has(b.index))canvas.append(svg('polygon',{points:points(b.ring),fill:'#16c4da','fill-opacity':'.12',stroke:'#29cee7','stroke-width':1.7}));
      if(view.box){const a=screen([view.box[0],view.box[3]]),b=screen([view.box[2],view.box[1]]);
        canvas.append(svg('rect',{x:a[0],y:a[1],width:Math.max(0,b[0]-a[0]),height:Math.max(0,b[1]-a[1]),fill:'#ffad42','fill-opacity':'.1',stroke:'#ffad42','stroke-width':2}));}
    }
  }
  window.sarvexProcessingArea={mount,intersects};
})();

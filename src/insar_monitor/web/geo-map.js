'use strict';
(() => {
  const map = document.getElementById('meta-map');
  if (!map) return;
  const tiles = document.getElementById('meta-map-tiles');
  const svg = document.getElementById('meta-map-overlay');
  const status = document.getElementById('meta-map-status');
  const aoiInput = document.getElementById('aoi');
  const pointsInput = document.getElementById('map-points');
  const NS = 'http://www.w3.org/2000/svg';
  const worldMeters = 40075016.68557849;
  const state = {center:[24,49],zoom:5,tool:'pan',geometry:null,points:[],pending:[],products:[],drag:null};
  const size = () => ({w:Math.max(1,map.clientWidth),h:Math.max(1,map.clientHeight)});
  const project = ([lon,lat],z=state.zoom) => {
    const scale=256*2**z, safe=Math.max(-85.05112878,Math.min(85.05112878,lat)),sin=Math.sin(safe*Math.PI/180);
    return {x:(lon+180)/360*scale,y:(.5-Math.log((1+sin)/(1-sin))/(4*Math.PI))*scale};
  };
  const unproject = ({x,y},z=state.zoom) => {
    const scale=256*2**z,n=Math.PI-2*Math.PI*y/scale;
    return [((x/scale*360-180+540)%360)-180,180/Math.PI*Math.atan(Math.sinh(n))];
  };
  const centerWorld=()=>project(state.center);
  const point=event=>{const r=map.getBoundingClientRect();return{x:event.clientX-r.left,y:event.clientY-r.top};};
  const geoAt=p=>{const c=centerWorld(),d=size();return unproject({x:c.x+p.x-d.w/2,y:c.y+p.y-d.h/2});};
  const screen=coord=>{const p=project(coord),c=centerWorld(),d=size(),w=256*2**state.zoom;let dx=p.x-c.x;if(dx>w/2)dx-=w;if(dx< -w/2)dx+=w;return{x:d.w/2+dx,y:d.h/2+p.y-c.y};};
  const node=(tag,attrs={})=>{const el=document.createElementNS(NS,tag);for(const[k,v]of Object.entries(attrs))el.setAttribute(k,String(v));return el;};
  const rings=geometry=>geometry?.type==='Polygon'?geometry.coordinates:geometry?.type==='MultiPolygon'?geometry.coordinates.flat():[];
  const path=ringsIn=>ringsIn.map(ring=>{if(!Array.isArray(ring)||ring.length<2)return'';return 'M'+ring.map(c=>{const p=screen(c);return p.x.toFixed(1)+','+p.y.toFixed(1);}).join('L')+'Z';}).filter(Boolean).join(' ');
  const close=points=>points.length<3?null:{type:'Polygon',coordinates:[[...points.map(p=>[...p]),[...points[0]]]]};
  const statusText=text=>{status.textContent=text;};
  const sync=()=>{if(state.points.length){aoiInput.value='';pointsInput.value=state.points.map(p=>p.map(n=>n.toFixed(6)).join(',')).join('\n');}else{pointsInput.value='';aoiInput.value=state.geometry?JSON.stringify(state.geometry):'';}draw();};
  const draw=()=>{
    const d=size();svg.setAttribute('viewBox','0 0 '+d.w+' '+d.h);svg.replaceChildren();
    for(const product of state.products){const p=path(rings(product.footprint));if(p)svg.append(node('path',{d:p,class:'catalogue-footprint'}));}
    const area=state.geometry||close(state.pending);if(area){svg.append(node('path',{d:path(rings(area)),class:state.pending.length?'draft-area':'aoi-area','data-area':'1'}));
      if(state.geometry?.type==='Polygon'){const ring=state.geometry.coordinates[0].slice(0,-1);ring.forEach((coord,index)=>{const p=screen(coord);svg.append(node('circle',{cx:p.x,cy:p.y,r:5,class:'aoi-vertex','data-vertex':index}));});}}
    const buffer=Number(document.getElementById('buffer').value);
    state.points.forEach((coord,index)=>{const p=screen(coord),radius=Math.max(2,buffer*Math.cos(coord[1]*Math.PI/180)*(256*2**state.zoom)/worldMeters);svg.append(node('circle',{cx:p.x,cy:p.y,r:radius,class:'point-buffer'}));svg.append(node('circle',{cx:p.x,cy:p.y,r:5,class:'control-point','data-point':index}));});
  };
  const drawTiles=()=>{
    const d=size(),c=centerWorld(),left=c.x-d.w/2,top=c.y-d.h/2,z=state.zoom;
    const minX=Math.floor(left/256)-1,maxX=Math.floor((left+d.w)/256)+1,minY=Math.max(0,Math.floor(top/256)-1),maxY=Math.min(2**z-1,Math.floor((top+d.h)/256)+1),frag=document.createDocumentFragment();
    let good=0;
    for(let x=minX;x<=maxX;x++)for(let y=minY;y<=maxY;y++){
      const img=document.createElement('img'),n=2**z;img.alt='';img.draggable=false;img.referrerPolicy='strict-origin';img.loading='eager';
      img.style.left=Math.round(d.w/2+x*256-c.x)+'px';img.style.top=Math.round(d.h/2+y*256-c.y)+'px';img.src='https://tile.openstreetmap.org/'+z+'/'+(((x%n)+n)%n)+'/'+y+'.png';
      img.onload=()=>{good++;statusText('OpenStreetMap · малюйте територію або переміщуйте карту');};
      img.onerror=()=>{if(!good)statusText('Базова карта недоступна. Можна ввести AOI вручну.');};frag.append(img);
    }
    tiles.replaceChildren(frag);draw();
  };
  const setTool=tool=>{state.tool=tool;for(const[name,id]of[['pan','meta-map-pan'],['rectangle','meta-map-rectangle'],['polygon','meta-map-polygon'],['points','meta-map-points']]){const b=document.getElementById(id);b.classList.toggle('active',name===tool);b.setAttribute('aria-pressed',String(name===tool));}
    statusText(tool==='rectangle'?'Протягніть карту, щоб намалювати прямокутний AOI.':tool==='polygon'?'Клацайте для вершин і натисніть «Завершити».':tool==='points'?'Клацайте для контрольних точок; налаштуйте буфер праворуч.':'Переміщуйте карту, масштабуйте або редагуйте AOI.');};
  const zoomBy=(delta,anchor={x:size().w/2,y:size().h/2})=>{const next=Math.max(2,Math.min(18,state.zoom+delta));if(next===state.zoom)return;const fixed=geoAt(anchor),p=project(fixed,next),d=size();state.zoom=next;state.center=unproject({x:p.x-anchor.x+d.w/2,y:p.y-anchor.y+d.h/2},next);drawTiles();};
  const fit=coords=>{if(!coords.length)return;state.center=[coords.reduce((s,p)=>s+p[0],0)/coords.length,coords.reduce((s,p)=>s+p[1],0)/coords.length];state.zoom=10;drawTiles();};
  const setProducts=products=>{state.products=Array.isArray(products)?products:[];document.getElementById('map-product-count').textContent=state.products.length.toLocaleString('uk-UA')+' SLC footprints';draw();};
  document.getElementById('meta-map-pan').onclick=()=>setTool('pan');
  document.getElementById('meta-map-rectangle').onclick=()=>{state.geometry=null;state.points=[];state.pending=[];sync();setTool('rectangle');};
  document.getElementById('meta-map-polygon').onclick=()=>{state.geometry=null;state.points=[];state.pending=[];sync();setTool('polygon');};
  document.getElementById('meta-map-points').onclick=()=>{state.geometry=null;state.pending=[];sync();setTool('points');};
  document.getElementById('meta-map-finish').onclick=()=>{const area=close(state.pending);if(!area){statusText('AOI має містити принаймні три вершини.');return;}state.geometry=area;state.pending=[];document.getElementById('meta-map-finish').disabled=true;setTool('pan');sync();};
  document.getElementById('meta-map-clear').onclick=()=>{state.geometry=null;state.points=[];state.pending=[];document.getElementById('meta-map-finish').disabled=true;sync();setTool('pan');};
  document.getElementById('meta-map-in').onclick=()=>zoomBy(1);document.getElementById('meta-map-out').onclick=()=>zoomBy(-1);
  document.getElementById('buffer').addEventListener('input',draw);
  map.addEventListener('wheel',e=>{e.preventDefault();zoomBy(e.deltaY<0?1:-1,point(e));},{passive:false});
  map.addEventListener('pointerdown',e=>{const marker=e.target.closest?.('[data-point]'),vertex=e.target.closest?.('[data-vertex]'),area=e.target.closest?.('[data-area]'),p=point(e);
    if(marker){state.points.splice(Number(marker.getAttribute('data-point')),1);sync();e.preventDefault();return;}
    if(vertex)state.drag={kind:'vertex',index:Number(vertex.getAttribute('data-vertex'))};
    else if(area&&state.tool==='pan'&&state.geometry?.type==='Polygon')state.drag={kind:'shape',start:p,ring:state.geometry.coordinates[0].map(c=>[...c])};
    else if(state.tool==='rectangle')state.drag={kind:'rectangle',start:p};
    else if(state.tool==='pan')state.drag={kind:'pan',start:p,center:centerWorld()};
    else if(state.tool==='points'){state.points.push(geoAt(p));sync();}
    if(state.drag)map.setPointerCapture(e.pointerId);
    if(state.tool==='polygon'&&e.target===svg){state.pending.push(geoAt(p));document.getElementById('meta-map-finish').disabled=state.pending.length<3;draw();}
  });
  map.addEventListener('pointermove',e=>{if(!state.drag)return;const p=point(e);
    if(state.drag.kind==='pan'){state.center=unproject({x:state.drag.center.x-(p.x-state.drag.start.x),y:state.drag.center.y-(p.y-state.drag.start.y)});drawTiles();}
    if(state.drag.kind==='rectangle'){const a=geoAt(state.drag.start),b=geoAt(p);state.pending=[[a[0],a[1]],[b[0],a[1]],[b[0],b[1]],[a[0],b[1]]];draw();}
    if(state.drag.kind==='vertex'){const ring=state.geometry.coordinates[0],coord=geoAt(p);if(state.drag.index<ring.length-1){ring[state.drag.index]=coord;if(!state.drag.index)ring[ring.length-1]=[...coord];draw();}}
    if(state.drag.kind==='shape'){const a=geoAt(state.drag.start),b=geoAt(p),dx=b[0]-a[0],dy=b[1]-a[1];state.geometry.coordinates[0]=state.drag.ring.map(c=>[c[0]+dx,c[1]+dy]);draw();}
  });
  const endDrag=e=>{if(!state.drag)return;const rectangle=state.drag.kind==='rectangle';state.drag=null;if(rectangle&&state.pending.length>=3){state.geometry=close(state.pending);state.pending=[];setTool('pan');sync();}else if(state.geometry)sync();if(map.hasPointerCapture?.(e.pointerId))map.releasePointerCapture(e.pointerId);};
  map.addEventListener('pointerup',endDrag);map.addEventListener('pointercancel',endDrag);
  aoiInput.addEventListener('input',()=>{if(aoiInput.value.trim()){state.points=[];pointsInput.value='';}if(!aoiInput.value.trim()){state.geometry=null;draw();return;}try{const g=JSON.parse(aoiInput.value);if(['Polygon','MultiPolygon'].includes(g?.type)){state.geometry=g;draw();}}catch{/* Search reports malformed manual GeoJSON. */}});
  pointsInput.addEventListener('input',()=>{const pts=pointsInput.value.split(/\r?\n/).filter(x=>x.trim()).map(x=>x.trim().split(/[;,\s]+/).map(Number));if(pts.every(p=>p.length===2&&p.every(Number.isFinite))){state.points=pts;state.geometry=null;draw();}});
  window.sarvexMetaMapSetProducts=setProducts;
  window.sarvexMetaMapSetAOI=geometry=>{state.geometry=geometry||null;state.points=[];pointsInput.value='';draw();};
  window.sarvexMetaMapCenterOn=(lon,lat)=>{if(Number.isFinite(lon)&&Number.isFinite(lat)){state.center=[lon,lat];state.zoom=11;drawTiles();}};
  setProducts([]);setTool('pan');drawTiles();if('ResizeObserver'in window)new ResizeObserver(drawTiles).observe(map);else window.addEventListener('resize',drawTiles);
  document.getElementById('map-place-search').addEventListener('click',async()=>{const q=document.getElementById('map-place-query').value.trim(),box=document.getElementById('map-place-results');if(!q){statusText('Введіть назву місця.');return;}box.hidden=false;box.textContent='Пошук місця…';try{const data=await window.sarvexPlaceSearch(q);box.replaceChildren();for(const item of data.results||[]){const b=document.createElement('button');b.type='button';b.textContent=item.display_name;b.onclick=()=>{window.sarvexMetaMapCenterOn(item.lon,item.lat);box.hidden=true;};box.append(b);}if(!data.results?.length)box.textContent='Місць не знайдено.';}catch(err){box.textContent=err.message||'Пошук місця недоступний.';}});
  document.getElementById('map-place-query').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();document.getElementById('map-place-search').click();}});
})();

'use strict';
(() => {
  const map = document.getElementById('asf-map');
  if (!map) return;
  map.tabIndex = 0;
  const tiles = document.getElementById('asf-map-tiles');
  const overlay = document.getElementById('asf-map-overlay');
  const status = document.getElementById('asf-map-status');
  const aoiInput = document.getElementById('asf-stack-aoi');
  const pointsInput = document.getElementById('asf-stack-points');
  const SVG = 'http://www.w3.org/2000/svg';
  const WORLD_METERS = 40075016.68557849;
  const state = {
    center: [24, 49], zoom: 5, tool: 'pan', readOnly:false, geometry: null, points: [], markers: [],
    markerIds: [], nextMarkerId: 1, catalogueProducts: [], fullSlcFootprint: null, fullSlcPairFootprint:null,
    fullSlcDirection:null, fullSlcPairDirection:null, directionFilter:'ALL',
    products: [], checkedProducts: new Set(), hoveredOrbit:null, pending: [], rectAnchor: null, suppressClick: false, drag: null, tilesLoaded: 0, tilesFailed: 0,
    basemap: 'satellite', requestedBasemap:'satellite', basemapAvailable: true,
    basemapMetadata: {}, highlightedProduct: -1,
  };
  const pairs=new window.sarvexScenePairing.PairSelection();
  const bothDirections=()=>document.getElementById('asf-stack-direction').value==='BOTH';
  const directionClass=direction=>direction==='ASCENDING'?'direction-ascending':direction==='DESCENDING'?'direction-descending':'';
  const selectionClass=()=> 'product-selection';
  const orbitKey=product=>['ASCENDING','DESCENDING'].includes(product?.direction)&&
    Number.isInteger(product.relative_orbit)&&product.relative_orbit>=1&&product.relative_orbit<=175
      ?product.direction+'-'+product.relative_orbit:null;
  const orbitLabel=product=>'R'+String(product.relative_orbit).padStart(3,'0');
  const orbitClass=key=>key&&state.hoveredOrbit===key?' is-orbit-hovered':'';
  const setOrbitHover=key=>{
    if(state.hoveredOrbit===key)return;
    state.hoveredOrbit=key;
    overlay.classList.toggle('has-orbit-hover',Boolean(key));
    for(const node of document.querySelectorAll('.is-orbit-hovered'))node.classList.remove('is-orbit-hovered');
    if(key)for(const node of document.querySelectorAll('[data-orbit-key="'+key+'"]'))
      node.classList.add('is-orbit-hovered');
  };
  const pairStatus=document.getElementById('asf-pair-status');
  let selectedPlace = null;
  let previousSelection = null;
  const restoreButton = document.getElementById('map-restore-selection');
  const previousKey=()=>window.sarvexActiveProjectId?`sarvex-map-previous-v1:${encodeURIComponent(window.sarvexActiveProjectId)}`:null;
  const savePrevious=()=>{try{const key=previousKey();if(key){if(previousSelection)localStorage.setItem(key,JSON.stringify(previousSelection));else localStorage.removeItem(key);}}catch{}};
  const copySelection = () => ({geometry: state.geometry ? JSON.parse(JSON.stringify(state.geometry)) : null,
    points: state.points.map(point => [...point])});
  const rememberSelection = () => {
    if (!state.geometry && !state.points.length) return;
    previousSelection = copySelection(); restoreButton.hidden = false; savePrevious();
  };

  const dimensions = () => ({width: Math.max(1, map.clientWidth), height: Math.max(1, map.clientHeight)});
  const project = ([lon, lat], zoom = state.zoom) => {
    const size = 256 * 2 ** zoom;
    const safeLat = Math.max(-85.05112878, Math.min(85.05112878, lat));
    const sin = Math.sin(safeLat * Math.PI / 180);
    return {x: (lon + 180) / 360 * size,
      y: (0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * size};
  };
  const unproject = ({x, y}, zoom = state.zoom) => {
    const size = 256 * 2 ** zoom;
    let lon = x / size * 360 - 180;
    lon = ((lon + 540) % 360) - 180;
    const n = Math.PI - 2 * Math.PI * y / size;
    const lat = 180 / Math.PI * Math.atan(Math.sinh(n));
    return [lon, Math.max(-85.05112878, Math.min(85.05112878, lat))];
  };
  const centerWorld = () => project(state.center);
  const eventPoint = event => {
    const rect = map.getBoundingClientRect();
    return {x: event.clientX - rect.left, y: event.clientY - rect.top};
  };
  const pointAt = point => {
    const center = centerWorld();
    const size = 256 * 2 ** state.zoom;
    return unproject({x: center.x + point.x - dimensions().width / 2,
      y: center.y + point.y - dimensions().height / 2}, state.zoom);
  };
  const screen = coordinate => {
    const p = project(coordinate);
    const c = centerWorld();
    const size = 256 * 2 ** state.zoom;
    let dx = p.x - c.x;
    if (dx > size / 2) dx -= size;
    if (dx < -size / 2) dx += size;
    const d = dimensions();
    return {x: d.width / 2 + dx, y: d.height / 2 + p.y - c.y};
  };
  const xml = (tag, attrs = {}) => {
    const node = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
    return node;
  };
  const polygonRings = geometry => {
    if (geometry?.type === 'Polygon' && Array.isArray(geometry.coordinates)) return geometry.coordinates;
    if (geometry?.type === 'MultiPolygon' && Array.isArray(geometry.coordinates)) return geometry.coordinates.flat();
    return [];
  };
  const pathForRings = rings => rings.map(ring => {
    if (!Array.isArray(ring) || ring.length < 2) return '';
    const pts = ring.map(screen);
    return `M${pts.map(p => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join('L')}Z`;
  }).filter(Boolean).join(' ');
  let lastStatus=['','',false];
  const statusText=document.getElementById('asf-map-status-text');
  const statusSettings=document.getElementById('asf-map-status-settings');
  const setStatus = (uk='',english=uk,showSettings=false) => {
    lastStatus=[uk,english,showSettings];
    statusText.textContent=window.sarvexT?.(uk,english)??uk;
    status.hidden=!uk;statusSettings.hidden=!showSettings;
    if(showSettings)statusSettings.textContent=window.sarvexT?.('Налаштування','Settings')??'Налаштування';
  };
  statusSettings.onclick=()=>window.sarvexOpenSettings?.();
  const updateScale=()=>{
    const scale=document.getElementById('asf-map-scale'),line=document.getElementById('asf-map-scale-line'),label=document.getElementById('asf-map-scale-label');
    const metersPerPixel=Math.max(1e-6,Math.cos(state.center[1]*Math.PI/180)*WORLD_METERS/(256*2**state.zoom));
    const target=metersPerPixel*112,power=10**Math.floor(Math.log10(target)),fraction=target/power;
    const nice=(fraction>=5?5:fraction>=2?2:1)*power,width=Math.max(24,Math.min(150,nice/metersPerPixel));
    line.style.width=`${width}px`;label.textContent=nice>=1000?`${Number((nice/1000).toPrecision(2))} ${document.documentElement.lang==='en'?'km':'км'}`:`${Math.round(nice)} ${document.documentElement.lang==='en'?'m':'м'}`;scale.hidden=false;
  };
  const syncSelection = () => {
    aoiInput.setCustomValidity('');
    if (state.points.length) {
      aoiInput.value = '';
      pointsInput.value = state.points.map(point => point.map(n => n.toFixed(6)).join(',')).join('\n');
    } else {
      pointsInput.value = '';
      aoiInput.value = state.geometry ? JSON.stringify(state.geometry) : '';
    }
    window.sarvexInvalidateSearch?.();
    window.sarvexProjectSearchDraftChanged?.();
    syncRectangleFields();
    renderControlPointList();
    drawOverlay();
  };
  restoreButton.onclick = () => {
    if (!previousSelection) return;
    const current=copySelection();
    state.geometry=previousSelection.geometry; state.points=previousSelection.points;
    previousSelection=current; restoreButton.hidden=!current.geometry&&!current.points.length;
    savePrevious();
    state.pending=[]; state.rectAnchor=null;
    setTool('pan'); syncSelection();
  };
  const closeRing = coordinates => {
    if (coordinates.length < 3) return null;
    if(coordinates.some(point=>!Array.isArray(point)||!point.slice(0,2).every(Number.isFinite)))return null;
    const points=[];
    for(const [lon,lat] of coordinates){let x=lon;if(points.length){while(x-points.at(-1)[0]>180)x-=360;while(x-points.at(-1)[0]<-180)x+=360;}points.push([x,lat]);}
    const cross=(a,b,c)=>(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]);
    let area=0;for(let i=0;i<points.length;i++)area+=cross(points[0],points[i],points[(i+1)%points.length]);
    if(Math.abs(area)<1e-15)return null;
    for(let i=0;i<points.length;i++)for(let j=i+1;j<points.length;j++){
      if(j===i+1||(i===0&&j===points.length-1))continue;
      const a=points[i],b=points[(i+1)%points.length],c=points[j],d=points[(j+1)%points.length];
      if(cross(a,b,c)*cross(a,b,d)<=0&&cross(c,d,a)*cross(c,d,b)<=0&&
        Math.max(Math.min(a[0],b[0]),Math.min(c[0],d[0]))<=Math.min(Math.max(a[0],b[0]),Math.max(c[0],d[0]))&&
        Math.max(Math.min(a[1],b[1]),Math.min(c[1],d[1]))<=Math.min(Math.max(a[1],b[1]),Math.max(c[1],d[1])))return null;
    }
    const ring = coordinates.map(point => [point[0], point[1]]);
    ring.push([...ring[0]]);
    return {type: 'Polygon', coordinates: [ring]};
  };
  const ringAreaKm2 = ring => {
    if (!Array.isArray(ring) || ring.length < 4) return 0;
    const radius=6371.0088;let sum=0;
    for(let index=0;index<ring.length-1;index++){
      const [lon1,lat1]=ring[index],[lon2,lat2]=ring[index+1];
      sum+=(lon2-lon1)*Math.PI/180*(2+Math.sin(lat1*Math.PI/180)+Math.sin(lat2*Math.PI/180));
    }
    return Math.abs(sum*radius*radius/2);
  };
  const areaKm2 = geometry => {
    const polygons=geometry?.type==='Polygon'?[geometry.coordinates]:geometry?.type==='MultiPolygon'?geometry.coordinates:[];
    return polygons.reduce((total,rings)=>Array.isArray(rings)&&rings.length
      ?total+Math.max(0,ringAreaKm2(rings[0])-rings.slice(1).reduce((sum,ring)=>sum+ringAreaKm2(ring),0)):total,0);
  };
  const renderControlPointList = () => {
    const list=document.getElementById('asf-control-point-list');list.replaceChildren();list.hidden=!state.points.length;
    state.points.forEach(([lon,lat],index)=>{
      const row=document.createElement('div');row.className='control-point-row';
      const label=document.createElement('span');label.textContent=`${index+1}. ${lon.toFixed(6)}, ${lat.toFixed(6)} · ${window.sarvexT?.('довгота, широта','longitude, latitude') ?? 'довгота, широта'}`;
      const remove=document.createElement('button');remove.type='button';remove.className='quiet';remove.dataset.removePoint=String(index);remove.textContent=window.sarvexT?.('Видалити') ?? 'Видалити';
      row.append(label,remove);list.append(row);
    });
  };
  const markerList=document.getElementById('map-marker-list');
  const markerStatus=document.getElementById('map-markers-status');
  const validMarker=p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite)&&
    Math.abs(p[0])<=180&&Math.abs(p[1])<=85.05112878;
  const markerMessage=(uk,en)=>{markerStatus.textContent=window.sarvexT?.(uk,en)??uk;};
  const renderMarkers=()=>{
    markerList.replaceChildren();
    document.getElementById('map-markers-heading').textContent=
      (window.sarvexT?.('Мітки на карті','Map markers')??'Мітки на карті')+' · '+state.markers.length;
    state.markers.forEach(([lon,lat],index)=>{
      const row=document.createElement('div');row.className='control-point-row';
      const label=document.createElement('span');label.textContent=`#${state.markerIds[index]} · ${lon.toFixed(6)}, ${lat.toFixed(6)}`;
      const remove=document.createElement('button');remove.type='button';remove.className='quiet';
      remove.dataset.removeMarker=String(index);remove.textContent=window.sarvexT?.('Видалити','Remove')??'Видалити';
      row.append(label,remove);markerList.append(row);
    });
    document.getElementById('map-markers-apply').disabled=state.readOnly||!state.markers.length;
    document.getElementById('map-markers-clear').disabled=state.readOnly||!state.markers.length;
    document.getElementById('map-markers-fit').disabled=!state.markers.length;
    document.getElementById('map-marker-add-coordinates').disabled=state.readOnly||state.markers.length>=100;
    document.getElementById('map-marker-lat').disabled=state.readOnly;
    document.getElementById('map-marker-lon').disabled=state.readOnly;
  };
  const markersChanged=()=>{
    state.nextMarkerId=Math.max(0,...state.markerIds)+1;
    renderMarkers();drawOverlay();window.sarvexProjectSearchDraftChanged?.();
    window.dispatchEvent(new Event('sarvex-map-markers-changed'));
  };
  const removeMarkersWhere=matches=>{
    let count=0;
    for(let i=state.markers.length-1;i>=0;i--){
      if(matches(state.markers[i],i)){
        state.markers.splice(i,1);state.markerIds.splice(i,1);count++;
      }
    }
    if(count)markersChanged();
    return count;
  };
  const markerBox=(a,b)=>({left:Math.min(a.x,b.x),right:Math.max(a.x,b.x),
    top:Math.min(a.y,b.y),bottom:Math.max(a.y,b.y)});
  const clampMapPoint=p=>({x:Math.max(0,Math.min(dimensions().width,p.x)),
    y:Math.max(0,Math.min(dimensions().height,p.y))});
  const addMarker=point=>{
    if(state.readOnly||!validMarker(point))return false;
    if(state.markers.length>=100){markerMessage('Можна додати до 100 міток.','Up to 100 markers are supported.');return false;}
    const used=new Set(state.markerIds);
    let id=1;while(used.has(id))id++;
    state.markers.push(point);state.markerIds.push(id);markersChanged();
    markerMessage('Мітку додано.','Marker added.');return true;
  };
  const markerForm=document.getElementById('map-marker-coordinates');
  const markerLat=document.getElementById('map-marker-lat'),markerLon=document.getElementById('map-marker-lon');
  const parseMarkerCoordinate=raw=>{
    const value=raw.trim();
    return /^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)$/.test(value)?Number(value.replace(',','.')):NaN;
  };
  markerForm.addEventListener('submit',event=>{
    event.preventDefault();if(state.readOnly)return;
    const lat=parseMarkerCoordinate(markerLat.value),lon=parseMarkerCoordinate(markerLon.value);
    if(!Number.isFinite(lat)||Math.abs(lat)>85.05112878){
      markerMessage('Вкажіть широту від −85,05112878° до 85,05112878° для карти Web Mercator.',
        'Enter a latitude from −85.05112878° to 85.05112878° for the Web Mercator map.');
      markerLat.focus();return;
    }
    if(!Number.isFinite(lon)||Math.abs(lon)>180){
      markerMessage('Вкажіть довготу від −180° до 180°.','Enter a longitude from −180° to 180°.');
      markerLon.focus();return;
    }
    const point=[lon,lat];
    if(!addMarker(point))return;
    const pos=screen(point),dims=dimensions();
    if(pos.x<16||pos.y<16||pos.x>dims.width-16||pos.y>dims.height-16)
      window.sarvexMapCenterOn(lon,lat,11);
    markerLat.value='';markerLon.value='';markerLat.focus();
  });
  window.sarvexMapGetMarkers=()=>state.markers.map(p=>[...p]);
  window.sarvexMapGetMarkerIdentity=()=>({ids:[...state.markerIds],next_id:state.nextMarkerId});
  window.sarvexMapSetMarkers=(markers,identity)=>{
    state.markers=Array.isArray(markers)?markers.filter(validMarker).slice(0,100).map(p=>[...p]):[];
    const ids=identity?.ids;
    const valid=Array.isArray(ids)&&ids.length===state.markers.length&&new Set(ids).size===ids.length&&
      ids.every(n=>Number.isSafeInteger(n)&&n>0&&n<=2147483646)&&Number.isSafeInteger(identity.next_id)&&
      identity.next_id>Math.max(0,...ids)&&identity.next_id<=2147483647;
    state.markerIds=valid?[...ids]:state.markers.map((_,i)=>i+1);
    state.nextMarkerId=Math.max(0,...state.markerIds)+1;
    renderMarkers();drawOverlay();markerStatus.textContent='';
    window.dispatchEvent(new Event('sarvex-map-markers-changed'));
  };
  window.sarvexMapAddMarker=point=>addMarker(point);
  window.sarvexMapRemoveMarker=id=>removeMarkersWhere((_,i)=>state.markerIds[i]===id)>0;
  markerList.addEventListener('click',event=>{
    const button=event.target.closest?.('[data-remove-marker]');if(!button||state.readOnly)return;
    const index=Number(button.dataset.removeMarker);
    state.markers.splice(index,1);state.markerIds.splice(index,1);markersChanged();markerStatus.textContent='';
  });
  document.getElementById('map-markers-clear').onclick=()=>{
    if(state.readOnly)return;
    state.markers=[];state.markerIds=[];markersChanged();markerStatus.textContent='';
  };
  const updateAreaLabel = () => {
    const output=document.getElementById('asf-aoi-area');const geometry=closeRing(state.pending)||state.geometry;
    if(state.points.length)output.textContent=`${window.sarvexT?.('Контрольних точок','Control points') ?? 'Контрольних точок'}: ${state.points.length}`;
    else if(geometry){const area=areaKm2(geometry);output.textContent=Number.isFinite(area)&&area>0?`${window.sarvexT?.('Орієнтовна площа AOI','Approximate AOI area') ?? 'Орієнтовна площа AOI'}: ≈ ${area.toLocaleString(document.documentElement.lang==='en'?'en-US':'uk-UA',{maximumFractionDigits:1})} ${document.documentElement.lang==='en'?'km²':'км²'}`:(window.sarvexT?.('Площа AOI: перевірте геометрію') ?? 'Площа AOI: перевірте геометрію');}
    else output.textContent=window.sarvexT?.('Орієнтовна площа: —','Approximate area: —') ?? 'Орієнтовна площа: —';
    const warning=document.getElementById('map-area-warning');
    const bounds=rectangleBounds(geometry);
    const tooLarge=geometry && (areaKm2(geometry)>50000 || (bounds&&(bounds[2]-bounds[0]>15||bounds[3]-bounds[1]>15)));
    warning.hidden=!tooLarge;
    warning.textContent=tooLarge?(window.sarvexT?.(
      'Зона завелика для пошуку. Максимум 50 000 км² і 15° за кожною стороною. Зменште прямокутник.',
      'Area is too large for search. The limit is 50,000 km² and 15° per side. Reduce the rectangle.')??
      'Зона завелика для пошуку. Максимум 50 000 км² і 15° за кожною стороною. Зменште прямокутник.') : '';
  };
  const publishView=()=>{
    window.sarvexProjectMapViewChanged?.({center:[...state.center],zoom:state.zoom,basemap:state.requestedBasemap});
  };
  // Project each catalogue footprint once at world zoom 0. The map view
  // transforms grouped SVG paths, so panning does not create thousands of nodes.
  const worldCache=new WeakMap();
  let visibleProducts=[], productView=null, tileFrame=0;
  const worldFootprint=geometry=>{
    if(!geometry||typeof geometry!=='object')return null;
    if(worldCache.has(geometry))return worldCache.get(geometry);
    const source=polygonRings(geometry);
    let anchor=null, minX=Infinity,minY=Infinity,maxX=-Infinity,maxY=-Infinity;
    const rings=[];
    for(const ring of source){
      if(!Array.isArray(ring)||ring.length<4)continue;
      const points=[];let previous=anchor;
      for(const coordinate of ring){
        const p=project(coordinate,0);
        if(!Number.isFinite(p.x)||!Number.isFinite(p.y))continue;
        if(previous!==null)p.x+=Math.round((previous-p.x)/256)*256;
        if(anchor===null)anchor=p.x;
        previous=p.x;points.push(p);
        minX=Math.min(minX,p.x);maxX=Math.max(maxX,p.x);
        minY=Math.min(minY,p.y);maxY=Math.max(maxY,p.y);
      }
      if(points.length>=4)rings.push(points);
    }
    const path=rings.map(r=>'M'+r.map(p=>p.x+','+p.y).join('L')+'Z').join(' ');
    const result=path?{rings,path,minX,minY,maxX,maxY}:null;
    worldCache.set(geometry,result);return result;
  };
  const hitProduct=(point,group)=>{
    if(!productView)return null;
    const {left,top,scale}=productView, x=(point.x-left)/scale, y=(point.y-top)/scale, tolerance=4/scale;
    for(const item of visibleProducts){
      if(item.group!==group)continue;
      const w=item.world, px=x-item.shift;
      if(px<w.minX-tolerance||px>w.maxX+tolerance||y<w.minY-tolerance||y>w.maxY+tolerance)continue;
      let inside=false, near=false;
      for(const ring of w.rings)for(let i=0,j=ring.length-1;i<ring.length;j=i++){
        const a=ring[j],b=ring[i],dx=b.x-a.x,dy=b.y-a.y;
        if((a.y>y)!==(b.y>y)&&px<(b.x-a.x)*(y-a.y)/(b.y-a.y)+a.x)inside=!inside;
        const t=Math.max(0,Math.min(1,((px-a.x)*dx+(y-a.y)*dy)/(dx*dx+dy*dy||1)));
        if((px-a.x-t*dx)**2+(y-a.y-t*dy)**2<=tolerance**2)near=true;
      }
      if(inside||near)return item.index;
    }
    return null;
  };
  const scheduleTileRender=()=>{
    if(tileFrame)return;
    tileFrame=requestAnimationFrame(()=>{tileFrame=0;renderTiles();});
  };
  const drawOverlay = () => {
    const d = dimensions();
    overlay.setAttribute('viewBox', `0 0 ${d.width} ${d.height}`);
    overlay.replaceChildren();
    const fills=xml('g',{class:'product-fill-layer','pointer-events':'none'});
    const outlines=xml('g',{class:'product-outline-layer'});
    const selectedPaths=[],labelCandidates=new Map(), groups=new Map();
    const center=project(state.center,0), scale=2**state.zoom;
    const left=d.width/2-center.x*scale, top=d.height/2-center.y*scale;
    productView={left,top,scale};visibleProducts=[];
    for(const [index,product] of (state.fullSlcFootprint?[]:state.products).entries()){
      const world=worldFootprint(product.footprint),key=orbitKey(product);
      if(!world)continue;
      const shift=Math.round((center.x-(world.minX+world.maxX)/2)/256)*256;
      const x0=left+(world.minX+shift)*scale,x1=left+(world.maxX+shift)*scale;
      const y0=top+world.minY*scale,y1=top+world.maxY*scale;
      if(x1< -5||x0>d.width+5||y1< -5||y0>d.height+5)continue;
      const x=(x0+x1)/2,y=(y0+y1)/2;
      if(key&&!labelCandidates.has(key)&&x>=24&&x<=d.width-24&&y>=12&&y<=d.height-12)
        labelCandidates.set(key,{x,y,product});
      if(state.highlightedProduct===index||state.checkedProducts.has(product.granule_id)){
        selectedPaths.push({path:pathForRings(polygonRings(product.footprint)),direction:product.direction});continue;
      }
      const group=(key||product.direction||'unknown')+'|'+shift;
      visibleProducts.push({index,group,shift,world});
      if(!groups.has(group))groups.set(group,{key,direction:product.direction,shift,paths:new Set()});
      // At high zoom SVG engines may lose precision on large world transforms.
      groups.get(group).paths.add(state.zoom<12?world.path:world.rings.map(r=>'M'+r.map(p=>
        (left+(p.x+shift)*scale).toFixed(2)+','+(top+p.y*scale).toFixed(2)).join('L')+'Z').join(' '));
    }
    for(const [group,{key,direction,shift,paths}] of groups){
      const attrs=key?{'data-orbit-key':key}:{}, cls=directionClass(direction)+orbitClass(key);
      const transform=state.zoom<12?`translate(${left+shift*scale} ${top}) scale(${scale})`:'', path=[...paths].join(' ');
      fills.append(xml('path',{d:path,transform,class:'product-fill '+cls,...attrs}));
      outlines.append(xml('path',{d:path,transform,class:'product-footprint '+cls,
        'data-product-group':group,...attrs}));
    }
    if(selectedPaths.length){
      // Keep other cyan footprints from showing through the selected burst.
      const defs=xml('defs',{}),mask=xml('mask',{id:'selected-burst-mask',maskUnits:'userSpaceOnUse',
        x:0,y:0,width:d.width,height:d.height});
      mask.append(xml('rect',{x:0,y:0,width:d.width,height:d.height,fill:'white'}));
      for(const {path} of selectedPaths)mask.append(xml('path',{d:path,fill:'black',stroke:'black','stroke-width':4}));
      defs.append(mask);overlay.append(defs);
      fills.setAttribute('mask','url(#selected-burst-mask)');
      outlines.setAttribute('mask','url(#selected-burst-mask)');
    }
    overlay.append(fills,outlines);
    if (state.geometry && !state.rectAnchor && state.drag?.kind!=='rectangle') {
      const path = xml('path', {d: pathForRings(polygonRings(state.geometry)), class: 'aoi-shape', 'data-aoi': '1'});
      overlay.append(path);
    }
    const draft = closeRing(state.pending);
    if (draft) overlay.append(xml('path', {d:pathForRings(polygonRings(draft)),class:'draft-shape'}));
    if(state.fullSlcFootprint){
      overlay.append(xml('path',{d:pathForRings(polygonRings(state.fullSlcFootprint)),class:selectionClass(state.fullSlcDirection)}));
      if(state.fullSlcPairFootprint)overlay.append(xml('path',{
        d:pathForRings(polygonRings(state.fullSlcPairFootprint)),class:selectionClass(state.fullSlcPairDirection)}));
    } else for(const {path,direction} of selectedPaths)overlay.append(xml('path',{d:path,class:selectionClass(direction)}));
    // One label per visible orbit. Suppress overlaps until an orbit is highlighted.
    const occupied=[];
    for(const [key,{x,y,product}] of labelCandidates){
      const box={left:x-25,right:x+25,top:y-10,bottom:y+10};
      const overlap=occupied.some(b=>box.left<b.right+3&&box.right>b.left-3&&box.top<b.bottom+3&&box.bottom>b.top-3);
      if(!overlap)occupied.push(box);
      const group=xml('g',{class:'orbit-map-label '+directionClass(product.direction)+orbitClass(key)+(overlap?' orbit-label-overlap':''),
        'data-orbit-key':key,'pointer-events':'none'});
      const title=xml('title');title.textContent=product.direction+' · '+orbitLabel(product);
      const label=xml('text',{x,y:y+4,'text-anchor':'middle'});label.textContent=orbitLabel(product);
      group.append(title,xml('rect',{x:box.left,y:box.top,width:50,height:20,rx:4}),label);overlay.append(group);
    }
    state.points.forEach((point, index) => {
      const p = screen(point);
      overlay.append(xml('circle', {cx: p.x, cy: p.y, r: 5, class: 'control-point',
        'data-point-index': index, 'aria-label': `Видалити контрольну точку ${index + 1}`}));
    });
    state.markers.forEach((point,index)=>{
      const p=screen(point);
      const group=xml('g',{'pointer-events':'none','data-map-marker':index});
      group.append(xml('circle',{cx:p.x,cy:p.y,r:8,fill:'#007caa',stroke:'#fff','stroke-width':2}));
      const label=xml('text',{x:p.x+12,y:p.y+4,fill:'#fff',stroke:'#132330','stroke-width':3,
        'paint-order':'stroke','font-size':12,'font-weight':700});
      label.textContent=String(state.markerIds[index]);group.append(label);overlay.append(group);
    });
    if(state.drag?.kind==='remove-markers'&&state.drag.moved){
      const box=markerBox(state.drag.start,state.drag.current);
      overlay.append(xml('rect',{x:box.left,y:box.top,width:box.right-box.left,
        height:box.bottom-box.top,fill:'#ef4444','fill-opacity':0.16,stroke:'#ff6464',
        'stroke-width':2,'stroke-dasharray':'5 4','pointer-events':'none','data-marker-erase-box':'1'}));
    }
    updateAreaLabel();
    document.getElementById('map-fit-selection').disabled=!(state.geometry||state.points.length);
  };
  let tileRenderId=0,tileRetryTimer=null,tileRetryDelay=10000,tileImages=new Map();
  const renderTiles = () => {
    const renderId=++tileRenderId;
    if(tileRetryTimer!==null){clearTimeout(tileRetryTimer);tileRetryTimer=null;}
    const d = dimensions();
    const center = centerWorld();
    const left = center.x - d.width / 2;
    const top = center.y - d.height / 2;
    const z = state.zoom;
    const satellite=state.basemap==='satellite';
    const level=satellite?Math.min(window.sarvexImagery.maxZoom(),z):z;
    const tileSize=256*2**(z-level);
    const tileCount=2**level;
    const minX = Math.floor(left / tileSize);
    const maxX = Math.floor((left + d.width) / tileSize);
    const minY = Math.max(0, Math.floor(top / tileSize));
    const maxY = Math.min(tileCount - 1, Math.floor((top + d.height) / tileSize));
    const fragment = document.createDocumentFragment(), nextImages=new Map();
    state.tilesLoaded = 0;
    state.tilesFailed = 0;
    for (let x = minX; x <= maxX; x++) for (let y = minY; y <= maxY; y++) {
      const wrappedX = ((x % tileCount) + tileCount) % tileCount;
      if(satellite&&!window.sarvexImagery.tileAvailable(level,wrappedX,y))continue;
      const tileKey=[satellite?'satellite':'osm',level,x,y].join('/');
      const previous=tileImages.get(tileKey);
      const reuse=previous&&!(previous.complete&&!previous.naturalWidth);
      const image=reuse?previous:document.createElement('img');
      nextImages.set(tileKey,image);
      image.alt = '';
      image.draggable = false;
      image.referrerPolicy = satellite?window.sarvexImagery.referrerPolicy():'strict-origin';
      image.loading = 'eager';
      image.style.width=`${tileSize}px`;image.style.height=`${tileSize}px`;
      image.style.left = `${Math.round(d.width / 2 + x * tileSize - center.x)}px`;
      image.style.top = `${Math.round(d.height / 2 + y * tileSize - center.y)}px`;
      let counted=Boolean(reuse&&image.complete&&image.naturalWidth);
      if(counted)state.tilesLoaded++;
      image.onload = () => {
        if(!image.isConnected||renderId!==tileRenderId||counted)return;
        counted=true;state.tilesLoaded++;tileRetryDelay=10000;
        if(tileRetryTimer!==null){clearTimeout(tileRetryTimer);tileRetryTimer=null;}
        setStatus('');
      };
      image.onerror = () => {
        if(!image.isConnected||renderId!==tileRenderId)return;
        image.remove();state.tilesFailed++;
        if(!state.tilesLoaded){
          setStatus('Підкладка недоступна. Перевірте локальний сервер та інтернет. Повторюємо спробу.',
            'Basemap unavailable. Check the local server and internet connection. Retrying.');
          if(tileRetryTimer===null){
            tileRetryTimer=setTimeout(()=>{
              tileRetryTimer=null;
              if(map.isConnected&&!document.hidden)renderTiles();
              else if(map.isConnected)tileRetryDelay=10000;
            },tileRetryDelay);
            tileRetryDelay=Math.min(60000,tileRetryDelay*2);
          }
        }
      };
      if(!reuse)image.src = satellite?window.sarvexImagery.tileUrl(level,y,wrappedX):`https://tile.openstreetmap.org/${z}/${wrappedX}/${y}.png`;
      fragment.append(image);
    }
    tileImages=nextImages;
    tiles.replaceChildren(fragment);
    window.sarvexImagery.renderLabels(tiles,state.center,z,d.width,d.height,1,satellite);
    window.sarvexPlaceLabels?.render(tiles,state.center,z,d.width,d.height,1,satellite);
    const attribution=document.getElementById('map-attribution');
    if(satellite)window.sarvexImagery.credit(attribution,state.center,state.zoom);
    else attribution.innerHTML='© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a>';
    updateScale();
    if(state.tilesLoaded||state.tilesFailed===0)setStatus('');
    drawOverlay();
    publishView();
  };
  const setTool = tool => {
    state.tool = tool;
    for (const [name, id] of [['pan', 'map-tool-pan'], ['rectangle', 'map-tool-rectangle'],
      ['points', 'map-tool-points'], ['markers','map-tool-markers'], ['remove-marker','map-tool-remove-marker']]) {
      const button = document.getElementById(id);
      button.classList.toggle('active', name === tool);
      button.setAttribute('aria-pressed', String(name === tool));
    }
    map.classList.toggle('drawing', tool !== 'pan');
    setStatus('');
  };
  const fitPoints = (points, zoomLimit = 16) => {
    const valid=points.filter(point=>Array.isArray(point)&&point.length===2&&point.every(Number.isFinite));
    if(!valid.length)return;
    const base=valid.map(point=>project(point,0)),anchor=base[0].x;
    const xs=base.map(point=>{let x=point.x;while(x-anchor>128)x-=256;while(x-anchor< -128)x+=256;return x;});
    const minX=Math.min(...xs),maxX=Math.max(...xs),minY=Math.min(...base.map(point=>point.y)),maxY=Math.max(...base.map(point=>point.y));
    const dims=dimensions(),spanX=Math.max(1,maxX-minX),spanY=Math.max(1,maxY-minY);
    const zoom=Math.max(2,Math.min(zoomLimit,Math.floor(Math.log2(Math.min(Math.max(1,dims.width-96)/spanX,Math.max(1,dims.height-96)/spanY)))));
    const factor=2**zoom;state.zoom=zoom;state.center=unproject({x:(minX+maxX)*factor/2,y:(minY+maxY)*factor/2},zoom);renderTiles();
  };
  const geometryPoints = geometry => polygonRings(geometry).flat();
  const fitSelection=()=>{const points=state.geometry?geometryPoints(state.geometry):state.points;if(points.length)fitPoints(points,16);};
  document.getElementById('map-fit-selection').onclick=fitSelection;
  document.getElementById('map-markers-fit').onclick=()=>fitPoints(state.markers,16);
  document.getElementById('map-help-open').onclick=()=>document.getElementById('map-help-dialog').showModal();
  document.getElementById('map-help-close').onclick=()=>document.getElementById('map-help-dialog').close();
  const highlightProduct=(index,fit=false)=>{
    const product=state.products[index];
    if(!product||!geometryPoints(product.footprint).length)return;
    state.fullSlcFootprint=null;state.fullSlcPairFootprint=null;document.getElementById('asf-full-slc-map-reset').hidden=true;
    state.highlightedProduct=index;
    const list=document.getElementById('asf-product-list');
    if(!list.querySelector('[data-product-index="'+index+'"]')){
      if(state.directionFilter!=='ALL'&&product.direction!==state.directionFilter)state.directionFilter='ALL';
      const visible=state.products.slice(0,index+1).filter(p=>
        state.directionFilter==='ALL'||p.direction===state.directionFilter).length;
      listLimit=Math.max(listLimit,Math.ceil(visible/150)*150);renderProductRows();
    }
    for(const row of list.children){
      const selected=Number(row.dataset.productIndex)===index;
      row.classList.toggle('selected',selected);
      row.querySelector('button')?.setAttribute('aria-pressed',String(selected));
    }
    const caption=document.getElementById('map-highlighted-product');
    caption.hidden=false;caption.textContent=`${window.sarvexT?.('На карті','On map')??'На карті'} · ${product.granule_id}`;
    drawOverlay();
    if(fit)fitPoints(geometryPoints(product.footprint));
  };
  const renderCheckedProducts=()=>{
    const panel=document.getElementById('asf-full-slc-panel');
    panel.hidden=!state.products.length;
    document.getElementById('asf-full-slc-count').textContent=
      (window.sarvexT?.('Позначено','Selected')??'Позначено')+': '+state.checkedProducts.size+' / 200';
    document.getElementById('asf-prepare-full-slcs').disabled=state.readOnly||!state.checkedProducts.size;
    document.getElementById('asf-cart-add').disabled=state.readOnly||!state.checkedProducts.size;
    pairStatus.hidden=!(bothDirections()&&state.products.length&&pairStatus.textContent);
    document.getElementById('asf-direction-filters').hidden=!(bothDirections()&&state.products.length);
    for(const input of document.querySelectorAll('.product-select')){
      input.checked=state.checkedProducts.has(input.value);
      input.disabled=state.readOnly||(!input.checked&&state.checkedProducts.size>=200);
      input.closest('.product-row')?.classList.toggle('auto-paired',pairs.automatic.has(input.value));
      input.closest('.product-row')?.classList.toggle('is-checked',input.checked);
    }
  };
  const applyDirectionFilter=()=>{
    if(!bothDirections())state.directionFilter='ALL';
    for(const row of document.querySelectorAll('#asf-product-list .product-row'))
      row.hidden=state.directionFilter!=='ALL'&&row.dataset.direction!==state.directionFilter;
    for(const button of document.querySelectorAll('[data-asf-direction-filter]'))
      button.setAttribute('aria-pressed',String(button.dataset.asfDirectionFilter===state.directionFilter));
  };
  for(const button of document.querySelectorAll('[data-asf-direction-filter]'))button.addEventListener('click',()=>{
    state.directionFilter=button.dataset.asfDirectionFilter;listLimit=150;renderProductRows();
  });
  const setCheckedProducts=ids=>{
    const available=new Set(state.products.map(p=>p.granule_id));
    pairs.set((Array.isArray(ids)?ids:[]).filter(id=>available.has(id)).slice(0,200));
    state.checkedProducts=pairs.ids;
    renderCheckedProducts();
    window.sarvexFullSlcSelectionChanged?.();
  };
  let listLimit=150;
  const renderProductRows=()=>{
    const list = document.getElementById('asf-product-list');
    list.replaceChildren();
    list.hidden = !state.products.length;
    const hint=document.getElementById('asf-orbit-hover-hint');
    hint.hidden=!state.products.length;
    hint.textContent=window.sarvexT?.('Наведіть курсор на знімок, щоб підсвітити його орбіту на карті.',
      'Hover over a scene to highlight its orbit on the map.')??hint.textContent;
    const entries=[...state.products.entries()].filter(([,p])=>
      state.directionFilter==='ALL'||p.direction===state.directionFilter);
    for (const [index, product] of entries.slice(0,listLimit)) {
      const row = document.createElement('div');
      row.className = 'product-row';row.dataset.productIndex=String(index);row.dataset.direction=product.direction;
      const key=orbitKey(product), direction=directionClass(product.direction);
      if(direction)row.classList.add(direction);
      if(key)row.dataset.orbitKey=key;
      if(key&&state.hoveredOrbit===key)row.classList.add('is-orbit-hovered');
      row.addEventListener('pointerenter',event=>{if(event.pointerType!=='touch')setOrbitHover(key);});
      row.addEventListener('pointerleave',()=>setOrbitHover(null));
      row.addEventListener('focusin',()=>setOrbitHover(key));
      row.addEventListener('focusout',event=>{if(!row.contains(event.relatedTarget))setOrbitHover(null);});
      row.classList.toggle('selected',index===state.highlightedProduct);
      const label = document.createElement('span');
      const coverage=Number.isFinite(product.target_coverage_fraction)?` · coverage ${(100*product.target_coverage_fraction).toLocaleString('uk-UA',{maximumFractionDigits:1})}%`:'';
      const burst=product.full_burst_id?` · ${product.full_burst_id}`:'';
      const date=document.createElement('strong');date.className='scene-date';
      date.textContent=(window.sarvexT?.('Знято','Acquired')??'Знято')+' · '+
        (window.sarvexFormatSceneDate?.(product.acquired_at)||product.acquired_at||'—');
      const details=document.createElement('span');details.className='scene-details';
      details.textContent=[product.platform,product.direction,'R'+(product.relative_orbit??'—'),product.subswath,
        product.polarization,product.full_burst_id,coverage,product.granule_id].filter(Boolean).join(' · ');
      if(key){
        const badge=document.createElement('span');badge.className='direction-badge';
        badge.textContent=product.direction+' · '+orbitLabel(product);label.append(badge);
      }
      label.append(date,details);
      if(product.processing_date){const processed=document.createElement('span');processed.className='scene-processing';
        processed.textContent=(window.sarvexT?.('Оброблено','Processed')??'Оброблено')+' · '+
          (window.sarvexFormatSceneDate?.(product.processing_date)||product.processing_date);label.append(processed);}
      const focus = document.createElement('button');
      focus.type = 'button';
      focus.textContent = product.footprint?(window.sarvexT?.('Показати на мапі','Show on map') ?? 'Показати на мапі'):(window.sarvexT?.('Геометрія відсутня','No geometry') ?? 'Геометрія відсутня');
      focus.disabled=!geometryPoints(product.footprint).length;
      focus.setAttribute('aria-label', `${window.sarvexT?.('Показати footprint','Show footprint') ?? 'Показати footprint'} ${product.granule_id}`);
      focus.setAttribute('aria-pressed',String(index===state.highlightedProduct));
      focus.onclick = () => highlightProduct(index,true);
      const check=document.createElement('input');check.type='checkbox';check.className='product-select';
      check.value=product.granule_id;check.setAttribute('aria-label',
        (window.sarvexT?.('Позначити burst','Select burst')??'Позначити burst')+' '+product.granule_id);
      check.checked=state.checkedProducts.has(check.value);
      check.disabled=state.readOnly||(!check.checked&&state.checkedProducts.size>=200);
      check.onchange=()=>{
        const match=pairs.toggle(check.value,check.checked,state.products,
          bothDirections()?window.sarvexPairOptions():false,200);
        state.checkedProducts=pairs.ids;
        pairStatus.textContent=window.sarvexPairMessage(match);
        if(check.checked)highlightProduct(index,false);
        else{state.highlightedProduct=-1;document.getElementById('map-highlighted-product').hidden=true;drawOverlay();}
        renderCheckedProducts();window.sarvexFullSlcSelectionChanged?.();
        window.sarvexProjectCheckedProductsChanged?.([...state.checkedProducts]);
      };
      row.append(check,label,focus);
      list.append(row);
    }
    const more=document.getElementById('asf-show-more');
    more.hidden=entries.length<=listLimit;
    more.textContent=(window.sarvexT?.('Показати ще','Show more')??'Показати ще')+
      ' · '+Math.min(150,Math.max(0,entries.length-listLimit));
    applyDirectionFilter();renderCheckedProducts();
  };
  document.getElementById('asf-show-more').onclick=()=>{
    listLimit+=150;renderProductRows();
  };
  overlay.addEventListener('pointerover',event=>{
    if(event.pointerType==='touch')return;
    const key=event.target.closest?.('[data-orbit-key]')?.dataset.orbitKey;
    if(key)setOrbitHover(key);
  });
  overlay.addEventListener('pointerout',event=>{
    const from=event.target.closest?.('[data-orbit-key]')?.dataset.orbitKey;
    const to=event.relatedTarget?.closest?.('[data-orbit-key]')?.dataset.orbitKey;
    if(from&&from!==to)setOrbitHover(to||null);
  });
  const setProducts = products => {
    setOrbitHover(null);
    const previous=state.products[state.highlightedProduct]?.granule_id;
    state.catalogueProducts=Array.isArray(products)?products:[];
    const swaths=new Set([...document.querySelectorAll('.asf-subswath:checked')].map(el=>el.value));
    state.products=state.catalogueProducts.filter(p=>swaths.has(p.subswath))
      .sort((a,b)=>(Date.parse(b.acquired_at)||0)-(Date.parse(a.acquired_at)||0));
    state.fullSlcFootprint=null;state.fullSlcPairFootprint=null;document.getElementById('asf-full-slc-map-reset').hidden=true;
    setCheckedProducts([...state.checkedProducts]);
    state.highlightedProduct=previous?state.products.findIndex(p=>p.granule_id===previous):-1;
    const caption=document.getElementById('map-highlighted-product');
    caption.hidden=state.highlightedProduct<0;caption.textContent=caption.hidden?'':`${window.sarvexT?.('На карті','On map')??'На карті'} · ${previous}`;
    const count = document.getElementById('asf-product-count');
    count.textContent = `${state.products.length.toLocaleString('uk-UA')} burst footprints`;
    listLimit=150;
    renderProductRows();
    applyDirectionFilter();drawOverlay();
  };
  window.sarvexPairOptions=()=>({date:document.getElementById('asf-auto-pair').checked,
    spatial:document.getElementById('asf-auto-overlap').checked});
  for(const id of ['asf-auto-pair','asf-auto-overlap'])document.getElementById(id).addEventListener('change',()=>{
    const before=[...pairs.ids].join('\0');
    const match=pairs.reapply(state.products,bothDirections()?window.sarvexPairOptions():false,200);
    state.checkedProducts=pairs.ids;pairStatus.textContent=window.sarvexPairMessage(match);
    renderCheckedProducts();drawOverlay();window.sarvexRefreshFullSlcPairs?.();
    if(before!==[...pairs.ids].join('\0'))window.sarvexProjectCheckedProductsChanged?.([...pairs.ids]);
    window.sarvexProjectSearchDraftChanged?.();
  });
  const zoomBy = (delta, anchor = {x: dimensions().width / 2, y: dimensions().height / 2}) => {
    const oldZoom = state.zoom;
    const next = Math.max(2, Math.min(18, oldZoom + delta));
    if (next === oldZoom) return;
    const fixed = pointAt(anchor);
    const fixedWorld = project(fixed, next);
    state.zoom = next;
    state.center = unproject({x: fixedWorld.x - anchor.x + dimensions().width / 2,
      y: fixedWorld.y - anchor.y + dimensions().height / 2}, next);
    renderTiles();
  };

  document.getElementById('map-tool-pan').onclick = () => { if(state.pending.length||state.rectAnchor)cancelDraft();else setTool('pan'); };
  document.getElementById('map-tool-rectangle').onclick = () => {
    state.pending = []; state.rectAnchor = null;  setTool('rectangle'); drawOverlay();
    setStatus('Клацніть два протилежні кути або перетягніть курсор. Новий прямокутник замінить попередній.',
      'Click opposite corners or drag. The new rectangle replaces the previous one.');
  };
  document.getElementById('map-tool-points').onclick = () => { state.pending = []; state.rectAnchor = null; setTool('points'); drawOverlay(); };
  document.getElementById('map-tool-markers').onclick=()=>{
    if(state.readOnly)return;
    state.pending=[];state.rectAnchor=null;setTool('markers');drawOverlay();
    document.getElementById('map-marker-panel').open=true;
    setStatus('Клацніть карту, щоб додати мітки.','Click the map to add markers.');
  };
  document.getElementById('map-tool-remove-marker').onclick=()=>{
    if(state.readOnly)return;
    document.getElementById('map-marker-panel').open=true;
    state.pending=[];state.rectAnchor=null;setTool('remove-marker');drawOverlay();
    markerMessage('Клацніть мітку або обведіть рамкою мітки для видалення.',
      'Click a marker or drag a box around markers to remove them.');
  };
  const cancelDraft = () => {

    if (!state.pending.length && !state.rectAnchor && state.tool!=='rectangle') return;
    state.pending = []; state.rectAnchor = null;
    setTool('pan'); drawOverlay(); setStatus('Чернетку скасовано. Попередню територію збережено.','Draft cancelled. The previous selection is unchanged.');
  };
  document.getElementById('map-clear-area').onclick = () => {
    rememberSelection();
    state.geometry = null; state.points = []; state.pending = []; state.rectAnchor = null;

    syncSelection(); setTool('pan'); setStatus('AOI очищено. Намалюйте нову територію або вставте її вручну.','AOI cleared. Draw a new area or enter it manually.');
  };
  document.getElementById('map-zoom-in').onclick = () => zoomBy(1);
  document.getElementById('map-zoom-out').onclick = () => zoomBy(-1);

  document.getElementById('asf-control-point-list').addEventListener('click',event=>{
    const button=event.target.closest?.('[data-remove-point]');if(!button)return;
    state.points.splice(Number(button.dataset.removePoint),1);syncSelection();
  });
  const setBasemap = value => {
    state.requestedBasemap=value==='street'?'street':'satellite';
    state.basemap=state.requestedBasemap;
    for(const [name,id] of [['street','map-basemap-street'],['satellite','map-basemap-satellite']]){
      const button=document.getElementById(id);button.classList.toggle('active',state.basemap===name);button.setAttribute('aria-pressed',String(state.basemap===name));
    }
    renderTiles();
  };
  document.getElementById('map-basemap-street').onclick=()=>setBasemap('street');
  document.getElementById('map-basemap-satellite').onclick=()=>setBasemap('satellite');
  window.sarvexMapSetBasemap=setBasemap;
  window.sarvexMapRefreshBasemap=()=>setBasemap(state.requestedBasemap);
  window.addEventListener('sarvex-imagery-changed',()=>renderTiles());
  document.addEventListener('visibilitychange',()=>{
    if(!document.hidden&&state.tilesFailed&&!state.tilesLoaded)renderTiles();
  });

  map.addEventListener('wheel', event => {
    event.preventDefault();
    zoomBy(event.deltaY < 0 ? 1 : -1, eventPoint(event));
  }, {passive: false});
  const rectangleDraft = (a, b) => {
    return [[a[0],a[1]],[b[0],a[1]],[b[0],b[1]],[a[0],b[1]]];
  };
  const isRectangle = geometry => {
    const rings=geometry?.coordinates;
    if(geometry?.type!=='Polygon'||!Array.isArray(rings)||rings.length!==1)return false;
    const ring=rings[0];
    if(!Array.isArray(ring)||ring.length!==5||ring.some(p=>!Array.isArray(p)||p.length!==2||
      !p.every(Number.isFinite)||Math.abs(p[0])>180||Math.abs(p[1])>85.05112878))return false;
    if(ring[0][0]!==ring[4][0]||ring[0][1]!==ring[4][1])return false;
    const xs=new Set(ring.slice(0,4).map(p=>p[0])),ys=new Set(ring.slice(0,4).map(p=>p[1]));
    return xs.size===2&&ys.size===2&&new Set(ring.slice(0,4).map(p=>JSON.stringify(p))).size===4&&
      ring.slice(0,4).every((p,i)=>(p[0]===ring[i+1][0]) !== (p[1]===ring[i+1][1]));
  };
  window.sarvexMapIsRectangle=isRectangle;
  const boundsFields=['map-west','map-south','map-east','map-north'].map(id=>document.getElementById(id));
  const boundsStatus=document.getElementById('map-bounds-status');
  const tr=(uk,en)=>window.sarvexT?.(uk,en)??uk;
  const rectangleBounds=geometry=>{
    if(!isRectangle(geometry))return null;
    const ring=geometry.coordinates[0].slice(0,4),xs=ring.map(p=>p[0]),ys=ring.map(p=>p[1]);
    return [Math.min(...xs),Math.min(...ys),Math.max(...xs),Math.max(...ys)];
  };
  const boundsMessage=geometry=>{
    const bounds=rectangleBounds(geometry);
    if(!bounds)return ['Намалюйте прямокутник або введіть координати WGS84.','Draw a rectangle or enter WGS84 coordinates.',false];
    const [w,s,e,n]=bounds;
    if(e-w>180)return ['Перетин 180° потребує поділу на окремі області.','Split areas crossing 180° into separate regions.',true];
    if(e-w>15||n-s>15)return ['Для пошуку ширина й висота мають бути до 15°. Зменште прямокутник.','Search extents must be at most 15°. Reduce the rectangle.',true];
    const area=areaKm2(geometry);
    if(area>50000)return ['Зона завелика для пошуку. Максимум 50 000 км². Зменште прямокутник.','Area exceeds the 50,000 km² search limit. Reduce the rectangle.',true];
    if(!(area>0))return ['Площа прямокутника має бути більшою за нуль.','Rectangle area must be greater than zero.',true];
    return ['Координати карти й полів синхронізовано.','Map and coordinate fields are synchronized.',false];
  };
  const showBoundsMessage=([uk,en,error])=>{boundsStatus.textContent=tr(uk,en);boundsStatus.dataset.error=String(error);};
  function syncRectangleFields(){
    const bounds=rectangleBounds(state.geometry);
    boundsFields.forEach((field,index)=>{field.value=bounds?String(Number(bounds[index].toFixed(8))):'';});
    showBoundsMessage(boundsMessage(state.geometry));
  }
  const geometryFromBounds=values=>({type:'Polygon',coordinates:[[
    [values[0],values[1]],[values[2],values[1]],[values[2],values[3]],[values[0],values[3]],[values[0],values[1]]
  ]]});
  const applyBounds=values=>{
    const [w,s,e,n]=values;
    if(!values.every(Number.isFinite)||w< -180||e>180||s< -85.05112878||n>85.05112878||w>=e||s>=n){
      showBoundsMessage(['Перевірте межі WGS84. Захід має бути меншим за схід, південь меншим за північ.','Check WGS84 bounds. West must be less than east, and south less than north.',true]);return;
    }
    const geometry=geometryFromBounds(values);
    rememberSelection();state.geometry=geometry;state.points=[];state.pending=[];state.rectAnchor=null;
    setTool('pan');syncSelection();fitSelection();
  };
  document.getElementById('map-markers-apply').onclick=()=>{
    if(state.readOnly||!state.markers.length)return;
    const raw=document.getElementById('map-markers-padding').value.trim(),km=Number(raw);
    if(!raw||!Number.isFinite(km)||km<0.1||km>50){
      markerMessage('Вкажіть запас від 0,1 до 50 км.','Enter padding from 0.1 to 50 km.');return;
    }
    const xs=state.markers.map(p=>p[0]),ys=state.markers.map(p=>p[1]);
    const west=Math.min(...xs),east=Math.max(...xs),south=Math.min(...ys),north=Math.max(...ys);
    const dy=km/111.19508,maxLat=Math.max(Math.abs(south-dy),Math.abs(north+dy));
    if(east-west>180||maxLat>85.05112878){
      markerMessage('Мітки або запас виходять за підтримувані межі карти.','Markers or padding exceed the supported map bounds.');return;
    }
    const dx=dy/Math.cos(maxLat*Math.PI/180);
    if(west-dx< -180||east+dx>180){
      markerMessage('Прямокутник перетинає 180°. Зменште запас або розділіть мітки.','Rectangle crosses 180°. Reduce padding or split the markers.');return;
    }
    applyBounds([west-dx,south-dy,east+dx,north+dy]);
    markerMessage('Прямокутник побудовано. Перевірте його межі перед пошуком.','Rectangle created. Review its bounds before searching.');
  };
  document.getElementById('map-bounds-apply').onclick=()=>{
    if(boundsFields.some(field=>field.value.trim()==='')){
      showBoundsMessage(['Заповніть усі чотири координати.','Enter all four coordinates.',true]);return;
    }
    applyBounds(boundsFields.map(field=>Number(field.value)));
  };
  window.sarvexMapValidateRectangle=geometry=>{
    const [uk,en,error]=boundsMessage(geometry);
    if(error)throw new Error(tr(uk,en));
  };
  const choosePlace=(lon,lat,label)=>{
    if(!Number.isFinite(lon)||!Number.isFinite(lat)||Math.abs(lon)>180||Math.abs(lat)>85.05112878){
      showBoundsMessage(['Місце поза межами карти Web Mercator.','Place is outside the Web Mercator map.',true]);return false;
    }
    selectedPlace=[lon,lat,String(label).slice(0,240)];document.getElementById('map-place-create').disabled=false;
    window.sarvexMapCenterOn(lon,lat,11);
    return true;
  };
  document.getElementById('map-place-create').onclick=()=>{
    const size=Number(document.getElementById('map-place-size').value);
    if(!selectedPlace||!Number.isFinite(size)||size<0.1||size>100){
      showBoundsMessage(['Оберіть місце й розмір від 0,1 до 100 км.','Select a place and a size from 0.1 to 100 km.',true]);return;
    }
    const [lon,lat]=selectedPlace,dy=size/2/111.195,dx=dy/Math.cos(lat*Math.PI/180);
    if(lon-dx< -180||lon+dx>180||lat-dy< -85.05112878||lat+dy>85.05112878){
      showBoundsMessage(['Прямокутник виходить за межі карти. Зменште розмір.','The rectangle extends beyond the map. Reduce its size.',true]);return;
    }
    document.getElementById('map-aoi-label').value=selectedPlace[2];
    applyBounds([lon-dx,lat-dy,lon+dx,lat+dy]);
  };
  document.getElementById('map-place-query').addEventListener('input',()=>{
    selectedPlace=null;document.getElementById('map-place-create').disabled=true;
    document.getElementById('map-place-results').hidden=true;
  });
  const commitRectangle = (a,b) => {
    const pa=screen(a),pb=screen(b);
    if(Math.abs(pa.x-pb.x)<4||Math.abs(pa.y-pb.y)<4)return false;
    const result=closeRing(rectangleDraft(a,b));
    if(!result)return false;
    rememberSelection();
    state.geometry=result;state.points=[];state.pending=[];state.rectAnchor=null;
    const bounds=rectangleBounds(result);
    if(selectedPlace&&bounds&&selectedPlace[0]>=bounds[0]&&selectedPlace[0]<=bounds[2]&&selectedPlace[1]>=bounds[1]&&selectedPlace[1]<=bounds[3])
      document.getElementById('map-aoi-label').value=selectedPlace[2];
    setTool('pan');syncSelection();
    setStatus('Прямокутник встановлено.','Rectangle set.');
    return true;
  };
  map.addEventListener('pointerdown', event => {
    if(event.button!==0)return;
    state.suppressClick=false;
    if(state.readOnly){
      state.drag={kind:'pan',start:eventPoint(event),center:centerWorld(),moved:false};
      map.classList.add('dragging');map.setPointerCapture(event.pointerId);return;
    }
    if(state.tool==='rectangle'){
      event.preventDefault();
      const point=eventPoint(event);
      state.drag={kind:'rectangle',start:point,anchor:state.rectAnchor||pointAt(point),moved:false};
      state.pending=rectangleDraft(state.drag.anchor,pointAt(point));
      map.setPointerCapture(event.pointerId);drawOverlay();return;
    }
    if(state.tool==='remove-marker'){
      const point=clampMapPoint(eventPoint(event));
      state.drag={kind:'remove-markers',start:point,current:point,moved:false};
      map.setPointerCapture(event.pointerId);return;
    }
    const vertex=event.target.closest?.('[data-vertex]');
    const pointMarker=event.target.closest?.('[data-point-index]');
    const aoiPath=event.target.closest?.('[data-aoi]');
    const productTarget=event.target.closest?.('[data-product-group]');
    const productIndex=productTarget?hitProduct(eventPoint(event),productTarget.getAttribute('data-product-group')):null;
    if(state.tool==='pan'&&Number.isInteger(productIndex)){
      state.drag={kind:'pan',start:eventPoint(event),center:centerWorld(),moved:false,productIndex};
      map.classList.add('dragging');map.setPointerCapture(event.pointerId);return;
    }
    const point=eventPoint(event);
    if(pointMarker&&['pan','points'].includes(state.tool)){
      state.suppressClick=true;
      state.drag={kind:'control-point',index:Number(pointMarker.getAttribute('data-point-index')),start:point,moved:false};
      event.preventDefault();
    }else if(vertex&&state.tool==='pan'){
      state.suppressClick=true;
      state.drag={kind:'vertex',index:Number(vertex.getAttribute('data-vertex')),start:point,moved:false};
    }else if(aoiPath&&state.tool==='pan'&&state.geometry?.type==='Polygon'){
      state.suppressClick=true;
      state.drag={kind:'shape',start:point,original:state.geometry.coordinates[0].map(value=>[...value]),moved:false};
    }else if(state.tool==='pan'||state.tool==='rectangle'){
      state.drag={kind:'pan',start:point,center:centerWorld(),moved:false};
      map.classList.add('dragging');
    }
    if(state.drag)map.setPointerCapture(event.pointerId);
  });
  map.addEventListener('pointermove', event => {
    const point=eventPoint(event);
    if(!state.drag){
      if(state.tool==='rectangle'&&state.rectAnchor){
        state.pending=rectangleDraft(state.rectAnchor,pointAt(point));drawOverlay();
      }
      return;
    }
    if(state.drag.kind==='rectangle'){
      state.drag.moved ||= Math.hypot(point.x-state.drag.start.x,point.y-state.drag.start.y)>=5;
      state.pending=rectangleDraft(state.drag.anchor,pointAt(point));drawOverlay();return;
    }
    if(state.drag.kind==='remove-markers'){
      state.drag.current=clampMapPoint(point);
      state.drag.moved ||= Math.hypot(state.drag.current.x-state.drag.start.x,
        state.drag.current.y-state.drag.start.y)>=5;
      if(state.drag.moved)drawOverlay();
      return;
    }
    if(state.drag.kind!=='pan'&&!state.drag.moved&&Math.hypot(point.x-state.drag.start.x,point.y-state.drag.start.y)<5)return;
    if(state.drag.kind==='pan'){
      const dx=point.x-state.drag.start.x,dy=point.y-state.drag.start.y;
      if(!state.drag.moved&&Math.hypot(dx,dy)<5)return;
      if(!state.drag.moved){state.drag.moved=true;}
      state.center=unproject({x:state.drag.center.x-dx,y:state.drag.center.y-dy});scheduleTileRender();
    }else if(state.drag.kind==='vertex'){
      const ring=state.geometry?.coordinates?.[0];
      if(ring&&state.drag.index<ring.length-1){
        const coordinate=pointAt(point);ring[state.drag.index]=coordinate;
        if(state.drag.index===0)ring[ring.length-1]=[...coordinate];state.drag.moved=true;drawOverlay();
      }
    }else if(state.drag.kind==='control-point'){
      if(state.points[state.drag.index]){state.points[state.drag.index]=pointAt(point);state.drag.moved=true;drawOverlay();renderControlPointList();}
    }else if(state.drag.kind==='shape'){
      const before=pointAt(state.drag.start),after=pointAt(point),dx=after[0]-before[0],dy=after[1]-before[1];
      state.geometry.coordinates[0]=state.drag.original.map(([lon,lat])=>[lon+dx,lat+dy]);state.drag.moved=true;drawOverlay();
    }
  });
  const endDrag = event => {
    if(!state.drag)return;
    const drag=state.drag;state.drag=null;map.classList.remove('dragging');
    if(drag.kind==='remove-markers'){
      const end=clampMapPoint(eventPoint(event));
      const moved=drag.moved||Math.hypot(end.x-drag.start.x,end.y-drag.start.y)>=5;
      if(event.type==='pointercancel'){state.suppressClick=true;}
      else if(moved){
        state.suppressClick=true;
        const box=markerBox(drag.start,end);
        const count=removeMarkersWhere(marker=>{
          const p=screen(marker);
          return p.x>=box.left&&p.x<=box.right&&p.y>=box.top&&p.y<=box.bottom;
        });
        markerMessage('Видалено міток: '+count+'.','Markers removed: '+count+'.');
      }
      drawOverlay();
    }else if(drag.kind==='rectangle'){
      state.suppressClick=true;
      if(event.type==='pointercancel'){state.pending=[];state.rectAnchor=null;drawOverlay();}
      else if(drag.moved||state.rectAnchor){
        if(!commitRectangle(drag.anchor,pointAt(eventPoint(event)))){
          state.rectAnchor=drag.anchor;state.pending=[];drawOverlay();
          setStatus('Задайте протилежний кут далі від першого.','Choose an opposite corner farther from the first.');
        }
      }else{
        state.rectAnchor=drag.anchor;state.pending=[];
        drawOverlay();setStatus('Перший кут задано. Клацніть протилежний кут.','First corner set. Click the opposite corner.');
      }
    }else if(drag.kind==='pan'){
      state.suppressClick=Boolean(drag.moved);
      if(!drag.moved&&Number.isInteger(drag.productIndex))highlightProduct(drag.productIndex);
    }
    else if(drag.kind==='control-point'&&drag.moved)syncSelection();
    else if((drag.kind==='vertex'||drag.kind==='shape')&&drag.moved)syncSelection();
    if(map.hasPointerCapture?.(event.pointerId))map.releasePointerCapture(event.pointerId);
  };
  map.addEventListener('pointerup',endDrag);
  map.addEventListener('pointercancel',endDrag);
  map.addEventListener('click',event=>{
    if(state.readOnly)return;
    if(state.suppressClick){state.suppressClick=false;return;}
    if(state.tool==='remove-marker'){
      const click=eventPoint(event);
      let nearest=-1, distance=18;
      state.markers.forEach((p,i)=>{
        const pos=screen(p), d=Math.hypot(pos.x-click.x,pos.y-click.y);
        if(d<=distance){nearest=i;distance=d;}
      });
      if(nearest>=0){removeMarkersWhere((_,i)=>i===nearest);markerMessage('Мітку видалено.','Marker removed.');}
      else markerMessage('Клацніть ближче до мітки.','Click closer to a marker.');
      return;
    }
    if(state.tool==='markers'){
      const point=pointAt(eventPoint(event));if(!validMarker(point))return;
      addMarker(point);return;
    }
    if(state.tool!=='points')return;
    if(state.geometry){rememberSelection();state.geometry=null;}
    state.points.push(pointAt(eventPoint(event)));syncSelection();
    setStatus('Контрольну точку додано.','Control point added.');
  });
  map.addEventListener('dblclick',event=>event.preventDefault());
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&state.drag?.kind==='remove-markers'){
      event.preventDefault();state.drag=null;state.suppressClick=true;drawOverlay();return;
    }
    if(event.key==='Escape'&&(state.tool==='rectangle'||state.pending.length||state.rectAnchor)){
      event.preventDefault();state.pending=[];state.rectAnchor=null;state.drag=null;
      setTool('pan');drawOverlay();
    }
  });

  aoiInput.addEventListener('input', () => {
    aoiInput.setCustomValidity('');
    if (aoiInput.value.trim()) { state.points = []; pointsInput.value = ''; renderControlPointList(); }
    if (!aoiInput.value.trim()) { state.geometry = null; syncRectangleFields();drawOverlay(); return; }
    try {
      let parsed = JSON.parse(aoiInput.value);
      if(Array.isArray(parsed)&&parsed.length===4&&parsed.every(Number.isFinite)){
        const [w,s,e,n]=parsed;parsed={type:'Polygon',coordinates:[[...rectangleDraft([w,s],[e,n]),[w,s]]]};
      }
      if (isRectangle(parsed)) {
        state.geometry = parsed; state.points = []; syncRectangleFields();drawOverlay();
      } else {
        state.geometry=null;syncRectangleFields();drawOverlay();
        aoiInput.setCustomValidity('Вкажіть один прямокутник.');
      }
    } catch { state.geometry=null;syncRectangleFields();drawOverlay();aoiInput.setCustomValidity('Перевірте JSON прямокутника.'); }
  });
  pointsInput.addEventListener('input', () => {
    const parsed = pointsInput.value.split(/\r?\n/).filter(line => line.trim()).map(line =>
      line.trim().split(/[;,\s]+/).map(Number));
    if (parsed.every(point => point.length === 2 && point.every(Number.isFinite))) {
      state.points = parsed; state.geometry = null; renderControlPointList(); drawOverlay();
    }
  });
  document.getElementById('asf-map-tiles').addEventListener('click', event => {
    if (event.target.classList.contains('product-footprint')) return;
  });
  window.sarvexMapLanguageChanged=()=>{
    restoreButton.textContent=window.sarvexT?.('Відновити попередній вибір','Restore previous selection')??'Відновити попередній вибір';
    const labels=[['map-fit-selection','Вмістити територію','Fit selection'],['map-help-open','Довідка карти','Map help'],
      ['map-tool-markers','Додати мітки','Add markers'],['map-tool-remove-marker','Видалити мітку','Remove marker']];
    for(const [id,uk,en] of labels){const button=document.getElementById(id);button.setAttribute('aria-label',window.sarvexT?.(uk,en)??uk);button.title=window.sarvexT?.(uk,en)??uk;button.querySelector('.map-tool-label').textContent=window.sarvexT?.(uk,en)??uk;}
    statusSettings.textContent=window.sarvexT?.('Налаштування','Settings')??'Налаштування';
    for(const [id,uk,en] of [
      ['map-markers-heading','Мітки на карті','Map markers'],
      ['map-markers-help','Клацніть карту або введіть координати WGS84, щоб додати мітку.','Click the map or enter WGS84 coordinates to add a marker.'],
      ['map-marker-lat-label','Широта (lat)','Latitude (lat)'],
      ['map-marker-lon-label','Довгота (lon)','Longitude (lon)'],
      ['map-marker-add-coordinates','Додати мітку','Add marker'],
      ['map-markers-padding-caption','Запас від крайніх міток, км','Padding from outer markers, km'],
      ['map-markers-fit','Показати всі мітки','Fit all markers'],
      ['map-markers-apply','Побудувати прямокутник за мітками','Create rectangle from markers'],
      ['map-markers-clear','Очистити мітки','Clear markers']]){
      document.getElementById(id).textContent=window.sarvexT?.(uk,en)??uk;
    }
    renderMarkers();
    const [uk,en,action]=lastStatus;statusText.textContent=window.sarvexT?.(uk,en)??uk;status.hidden=!uk;statusSettings.hidden=!action;updateScale();
    const translations=[['map-help-pan','Переміщення: перетягніть карту; колесо миші масштабує під курсором.','Pan: drag the map; the mouse wheel zooms at the cursor.'],['map-help-rectangle','Прямокутник: клацніть два кути або перетягніть курсор. Новий замінює попередній.','Rectangle: click two corners or drag. A new rectangle replaces the previous one.'],['map-help-points','Точки: виберіть інструмент і клацніть карту; перетягніть маркер, щоб змінити координати.','Points: choose the tool and click the map; drag a marker to edit its coordinates.']];
    for(const [id,ukText,enText] of translations){const item=document.getElementById(id);const [lead,body]=ukText.split(': '),[enLead,enBody]=enText.split(': ');item.replaceChildren();const strong=document.createElement('strong');strong.textContent=`${window.sarvexT?.(lead,enLead)??lead}: `;item.append(strong,document.createTextNode(window.sarvexT?.(body,enBody)??body));}
    document.getElementById('map-help-title').textContent=window.sarvexT?.('Керування картою','Map controls')??'Керування картою';
    document.getElementById('map-help-close').textContent=window.sarvexT?.('Закрити','Close')??'Закрити';
  };
  window.sarvexMapSetProducts = setProducts;
  for(const el of document.querySelectorAll('.asf-subswath'))el.addEventListener('change',()=>{
    const before=JSON.stringify([...state.checkedProducts]);
    setProducts(state.catalogueProducts);
    if(before!==JSON.stringify([...state.checkedProducts]))window.sarvexProjectCheckedProductsChanged?.([...state.checkedProducts]);
  });
  window.sarvexMapShowFullSlc=(footprint,id,pairedFootprint=null,direction=null,pairedDirection=null)=>{
    if(!geometryPoints(footprint).length)return;
    state.fullSlcFootprint=footprint;
    state.fullSlcPairFootprint=pairedFootprint;
    state.fullSlcDirection=direction;state.fullSlcPairDirection=pairedDirection;
    const caption=document.getElementById('map-highlighted-product');
    caption.hidden=false;caption.textContent=(window.sarvexT?.('Повний SAFE','Full SAFE')??'Повний SAFE')+' · '+id;
    document.getElementById('asf-full-slc-map-reset').hidden=false;
    fitPoints([...geometryPoints(footprint),...(pairedFootprint?geometryPoints(pairedFootprint):[])]);drawOverlay();
  };
  document.getElementById('asf-full-slc-map-reset').onclick=()=>{
    setProducts(state.catalogueProducts);
    const caption=document.getElementById('map-highlighted-product');
    caption.hidden=state.highlightedProduct<0;
  };
  window.sarvexMapSetCheckedProducts=setCheckedProducts;
  window.sarvexMapGetCheckedProducts=()=>[...state.checkedProducts];
  window.sarvexMapGetCheckedProductDetails=()=>state.products.filter(p=>state.checkedProducts.has(p.granule_id));
  window.sarvexMapCenterOn = (lon, lat, zoom = 11) => {
    if (!Number.isFinite(lon) || !Number.isFinite(lat)) return;
    state.center = [lon, lat]; state.zoom = Math.max(2, Math.min(18, zoom)); renderTiles();
  };
  window.sarvexMapSetTool = setTool;
  window.sarvexMapSetReadOnly = value => {
    state.readOnly=Boolean(value);
    if(state.readOnly){cancelDraft();setTool('pan');}
    document.getElementById('map-tool-markers').disabled=state.readOnly;
    document.getElementById('map-tool-remove-marker').disabled=state.readOnly;renderMarkers();renderCheckedProducts();
  };
  window.sarvexMapSetSelection = (geometry, points = []) => {
    previousSelection=null;restoreButton.hidden=true;state.rectAnchor=null;
    try{const key=previousKey(),saved=key?JSON.parse(localStorage.getItem(key)||'null'):null;
      if(saved&&Array.isArray(saved.points)&&(saved.geometry||saved.points.length)){previousSelection=saved;restoreButton.hidden=false;}}
    catch{}
    state.geometry = geometry || null; state.points = points; state.pending = [];
    syncRectangleFields();
    renderControlPointList();
    drawOverlay();
  };
  window.sarvexMapGetView=()=>({center:[...state.center],zoom:state.zoom,basemap:state.requestedBasemap});
  window.sarvexMapSetView=view=>{
    if(!view||!Array.isArray(view.center)||view.center.length!==2||!view.center.every(Number.isFinite))return;
    if(Math.abs(view.center[0])>180||Math.abs(view.center[1])>85.05112878)return;
    state.center=[...view.center];state.zoom=Math.max(2,Math.min(18,Number.isInteger(view.zoom)?view.zoom:5));
    setBasemap(view.basemap||'satellite');
  };
  window.sarvexMapSetProducts([]);
  setTool('pan');
  renderTiles();
  window.sarvexMapLanguageChanged();
  window.sarvexMapRefreshBasemap();
  if ('ResizeObserver' in window) new ResizeObserver(renderTiles).observe(map);
  else window.addEventListener('resize', renderTiles);

  document.getElementById('map-place-search').addEventListener('click', async () => {
    const query = document.getElementById('map-place-query').value.trim();
    const resultsBox = document.getElementById('map-place-results');
    if (!query) { setStatus('Введіть назву місця.'); return; }
    const coordinates=query.match(/^\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*$/);
    if(coordinates){
      const lat=Number(coordinates[1]),lon=Number(coordinates[2]);
      if(Math.abs(lat)>90||Math.abs(lon)>180){setStatus('Координати очікують широту −90…90, довготу −180…180.');return;}
      resultsBox.hidden=true;if(choosePlace(lon,lat,`${lat}, ${lon}`))setStatus('Місце вибрано. Можна створити прямокутник навколо нього.','Place selected. You can create a rectangle around it.');return;
    }
    resultsBox.hidden = false;
    resultsBox.textContent = window.sarvexT?.('Пошук місця…') ?? 'Пошук місця…';
    try {
      const response = await window.sarvexPlaceSearch(query);
      if(document.getElementById('map-place-query').value.trim()!==query)return;
      resultsBox.replaceChildren();
      for (const result of response.results || []) {
        const button = document.createElement('button');
        button.type = 'button'; button.textContent = result.display_name;
        button.onclick = () => { choosePlace(Number(result.lon), Number(result.lat), result.display_name); resultsBox.hidden = true; };
        resultsBox.append(button);
      }
      if (!response.results?.length) resultsBox.textContent = window.sarvexT?.('Місць не знайдено.') ?? 'Місць не знайдено.';
    } catch (error) {
      resultsBox.textContent = error.message || 'Пошук місця недоступний.';
    }
  });
  document.getElementById('map-place-query').addEventListener('keydown', event => {
    if (event.key === 'Enter') { event.preventDefault(); document.getElementById('map-place-search').click(); }
  });
  const refreshMapLabels=window.sarvexMapLanguageChanged;
  window.sarvexMapLanguageChanged=()=>{
    renderControlPointList();updateAreaLabel();refreshMapLabels();
    document.getElementById('map-direction-selected-key').textContent=
      window.sarvexT?.('Вибраний burst','Selected burst')??'Вибраний burst';
    window.sarvexMapSetProducts(state.products||[]);
  };
})();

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
    center: [24, 49], zoom: 5, tool: 'pan', readOnly:false, geometry: null, points: [],
    products: [], pending: [], rectAnchor: null, suppressClick: false, drag: null, tilesLoaded: 0, tilesFailed: 0,
    basemap: 'street', requestedBasemap:'satellite-labels', basemapAvailable: false,
    basemapMetadata: {}, highlightedProduct: -1,
  };
  let rectangleCommitTimer = 0;
  let previousSelection = null, protectedGesture = false;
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
    if (state.points.length) {
      aoiInput.value = '';
      pointsInput.value = state.points.map(point => point.map(n => n.toFixed(6)).join(',')).join('\n');
    } else {
      pointsInput.value = '';
      aoiInput.value = state.geometry ? JSON.stringify(state.geometry) : '';
    }
    window.sarvexInvalidateSearch?.();
    window.sarvexProjectSearchDraftChanged?.();
    renderControlPointList();
    drawOverlay();
  };
  restoreButton.onclick = () => {
    if (!previousSelection) return;
    const current=copySelection();
    state.geometry=previousSelection.geometry; state.points=previousSelection.points;
    previousSelection=current; restoreButton.hidden=!current.geometry&&!current.points.length;
    savePrevious();
    state.pending=[]; state.rectAnchor=null; clearTimeout(rectangleCommitTimer);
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
  const updateAreaLabel = () => {
    const output=document.getElementById('asf-aoi-area');const geometry=closeRing(state.pending)||state.geometry;
    if(state.points.length)output.textContent=`${window.sarvexT?.('Контрольних точок','Control points') ?? 'Контрольних точок'}: ${state.points.length} · ${window.sarvexT?.('буфер','buffer') ?? 'буфер'} ${document.getElementById('asf-stack-buffer').value||'—'} ${window.sarvexT?.('м','m') ?? 'м'}`;
    else if(geometry){const area=areaKm2(geometry);output.textContent=Number.isFinite(area)&&area>0?`${window.sarvexT?.('Орієнтовна площа AOI','Approximate AOI area') ?? 'Орієнтовна площа AOI'}: ≈ ${area.toLocaleString(document.documentElement.lang==='en'?'en-US':'uk-UA',{maximumFractionDigits:1})} ${document.documentElement.lang==='en'?'km²':'км²'}`:(window.sarvexT?.('Площа AOI: перевірте геометрію') ?? 'Площа AOI: перевірте геометрію');}
    else output.textContent=window.sarvexT?.('Орієнтовна площа: —','Approximate area: —') ?? 'Орієнтовна площа: —';
  };
  const publishView=()=>window.sarvexProjectMapViewChanged?.({center:[...state.center],zoom:state.zoom,basemap:state.requestedBasemap});
  const drawOverlay = () => {
    const d = dimensions();
    overlay.setAttribute('viewBox', `0 0 ${d.width} ${d.height}`);
    overlay.replaceChildren();
    for (const [index, product] of state.products.entries()) {
      const shape = product.footprint;
      const path = pathForRings(polygonRings(shape));
      if (!path) continue;
      const node = xml('path', {d: path, class: `product-footprint${state.highlightedProduct===index?' selected':''}`, 'data-product': index});
      node.setAttribute('aria-label', `${product.platform} ${product.granule_id}`);
      overlay.append(node);
    }
    if (state.geometry) {
      const path = xml('path', {d: pathForRings(polygonRings(state.geometry)), class: 'aoi-shape', 'data-aoi': '1'});
      overlay.append(path);
      if (state.geometry.type === 'Polygon' && state.geometry.coordinates?.[0]) {
        const ring = state.geometry.coordinates[0].slice(0, -1);
        ring.forEach((point, index) => { const p = screen(point); overlay.append(xml('circle', {cx:p.x,cy:p.y,r:5,class:'vertex','data-vertex':index})); });
      }
    }
    const draft = closeRing(state.pending);
    if (draft) overlay.append(xml('path', {d:pathForRings(polygonRings(draft)),class:'draft-shape'}));
    const buffer = Number(document.getElementById('asf-stack-buffer').value);
    if (state.points.length && Number.isFinite(buffer) && buffer > 0) {
      for (const point of state.points) {
        const p = screen(point);
        const radius = buffer * Math.cos(point[1] * Math.PI / 180) * (256 * 2 ** state.zoom) / WORLD_METERS;
        overlay.append(xml('circle', {cx: p.x, cy: p.y, r: Math.max(2, radius), class: 'point-buffer'}));
      }
    }
    state.points.forEach((point, index) => {
      const p = screen(point);
      overlay.append(xml('circle', {cx: p.x, cy: p.y, r: 5, class: 'control-point',
        'data-point-index': index, 'aria-label': `Видалити контрольну точку ${index + 1}`}));
    });
    updateAreaLabel();
    document.getElementById('map-fit-selection').disabled=!(state.geometry||state.points.length);
  };
  const renderTiles = () => {
    const d = dimensions();
    const center = centerWorld();
    const left = center.x - d.width / 2;
    const top = center.y - d.height / 2;
    const z = state.zoom;
    const satellite=state.basemap==='satellite'||state.basemap==='satellite-labels';
    const imageryLabels=state.basemap==='satellite-labels';
    const tileSize=imageryLabels?512:256;
    const level=imageryLabels?Math.max(0,z-1):z;
    const tileCount=2**level;
    const minX = Math.floor(left / tileSize) - 1;
    const maxX = Math.floor((left + d.width) / tileSize) + 1;
    const minY = Math.max(0, Math.floor(top / tileSize) - 1);
    const maxY = Math.min(tileCount - 1, Math.floor((top + d.height) / tileSize) + 1);
    const fragment = document.createDocumentFragment();
    state.tilesLoaded = 0;
    state.tilesFailed = 0;
    for (let x = minX; x <= maxX; x++) for (let y = minY; y <= maxY; y++) {
      const image = document.createElement('img');
      const wrappedX = ((x % tileCount) + tileCount) % tileCount;
      image.alt = '';
      image.draggable = false;
      image.referrerPolicy = 'strict-origin';
      image.loading = 'eager';
      image.style.width=`${tileSize}px`;image.style.height=`${tileSize}px`;
      image.style.left = `${Math.round(d.width / 2 + x * tileSize - center.x)}px`;
      image.style.top = `${Math.round(d.height / 2 + y * tileSize - center.y)}px`;
      image.src = satellite?`/api/basemap/tile/${state.basemap}/${level}/${y}/${wrappedX}`:`https://tile.openstreetmap.org/${z}/${wrappedX}/${y}.png`;
      image.onload = () => {
        if(!image.isConnected)return;
        state.tilesLoaded++;
        if(state.tilesFailed===0&&(!state.basemapAvailable&&state.requestedBasemap!=='street'))
          setStatus('Супутник не підключено. Показано схематичну карту; налаштуйте ArcGIS у параметрах.','Satellite imagery is not configured. Showing the schematic map; configure ArcGIS in settings.',true);
        else if(state.tilesFailed===0)setStatus('');
      };
      image.onerror = () => {
        image.remove();
        state.tilesFailed++;
        if(!state.tilesLoaded){
          if(!state.basemapAvailable&&state.requestedBasemap!=='street')setStatus('Супутник не підключено, а схематична підкладка недоступна. AOI можна намалювати або вставити вручну.','Satellite imagery is not configured and the schematic basemap is unavailable. You can still draw or paste an AOI.',true);
          else setStatus('Базова карта недоступна. AOI можна намалювати або вставити вручну.','Basemap unavailable. Draw the AOI or paste it manually.');
        }
      };
      fragment.append(image);
    }
    tiles.replaceChildren(fragment);
    const attribution=document.getElementById('map-attribution');
    if(satellite)attribution.textContent=state.basemapMetadata[state.basemap]?.attribution||'ArcGIS imagery attribution unavailable';
    else attribution.innerHTML='© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap contributors</a>';
    updateScale();
    if(!state.basemapAvailable&&state.requestedBasemap!=='street')setStatus('Супутник не підключено. Доступна схематична карта; налаштуйте ArcGIS у параметрах.','Satellite imagery is not configured. The schematic map is available; configure ArcGIS in settings.',true);
    else if(state.tilesLoaded||state.requestedBasemap==='street')setStatus('');
    drawOverlay();
    publishView();
  };
  const setTool = tool => {
    state.tool = tool;
    for (const [name, id] of [['pan', 'map-tool-pan'], ['rectangle', 'map-tool-rectangle'],
      ['polygon', 'map-tool-polygon'], ['points', 'map-tool-points']]) {
      const button = document.getElementById(id);
      button.classList.toggle('active', name === tool);
      button.setAttribute('aria-pressed', String(name === tool));
    }
    map.classList.toggle('drawing', tool !== 'pan');
    if(!state.basemapAvailable&&state.requestedBasemap!=='street')setStatus('Супутник не підключено. Доступна схематична карта; налаштуйте ArcGIS у параметрах.','Satellite imagery is not configured. The schematic map is available; configure ArcGIS in settings.',true);
    else setStatus('');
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
  document.getElementById('map-help-open').onclick=()=>document.getElementById('map-help-dialog').showModal();
  document.getElementById('map-help-close').onclick=()=>document.getElementById('map-help-dialog').close();
  const setProducts = products => {
    state.products = Array.isArray(products) ? products : [];
    state.highlightedProduct=-1;
    const count = document.getElementById('asf-product-count');
    count.textContent = `${state.products.length.toLocaleString('uk-UA')} burst footprints`;
    const list = document.getElementById('asf-product-list');
    list.replaceChildren();
    list.hidden = !state.products.length;
    for (const [index, product] of state.products.entries()) {
      const row = document.createElement('div');
      row.className = 'product-row';
      const label = document.createElement('span');
      const coverage=Number.isFinite(product.target_coverage_fraction)?` · coverage ${(100*product.target_coverage_fraction).toLocaleString('uk-UA',{maximumFractionDigits:1})}%`:'';
      const burst=product.full_burst_id?` · ${product.full_burst_id}`:'';
      label.textContent = `${product.platform||'Sentinel-1'} · ${product.direction|| (window.sarvexT?.('напрямок —','orbit —') ?? 'напрямок —')} · ${window.sarvexT?.('орбіта','orbit') ?? 'орбіта'} ${product.relative_orbit??'—'} · ${product.subswath||'IW —'} · ${product.polarization|| (window.sarvexT?.('поляризація —','polarization —') ?? 'поляризація —')} · ${product.acquired_at?.slice(0, 10) || ''}${burst}${coverage} · ${product.granule_id}`;
      const focus = document.createElement('button');
      focus.type = 'button';
      focus.textContent = product.footprint?(window.sarvexT?.('Показати на мапі','Show on map') ?? 'Показати на мапі'):(window.sarvexT?.('Геометрія відсутня','No geometry') ?? 'Геометрія відсутня');
      focus.disabled=!geometryPoints(product.footprint).length;
      focus.setAttribute('aria-label', `${window.sarvexT?.('Показати footprint','Show footprint') ?? 'Показати footprint'} ${product.granule_id}`);
      focus.onclick = () => {state.highlightedProduct=index;drawOverlay();fitPoints(geometryPoints(product.footprint));};
      row.append(label, focus);
      list.append(row);
    }
    drawOverlay();
  };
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
    state.pending = []; state.rectAnchor = null; document.getElementById('map-finish-polygon').disabled = true; setTool('rectangle'); drawOverlay();
  };
  document.getElementById('map-tool-polygon').onclick = () => {
    state.pending = []; state.rectAnchor = null; document.getElementById('map-finish-polygon').disabled = true; setTool('polygon'); drawOverlay();
  };
  document.getElementById('map-tool-points').onclick = () => { state.pending = []; state.rectAnchor = null; setTool('points'); drawOverlay(); };
  const finishPolygon = () => {
    const result = closeRing(state.pending);
    if (!result) { setStatus('Полігон має містити щонайменше три різні вершини без перетинів.','The polygon needs at least three distinct vertices and must not intersect itself.'); return; }
    if(state.points.length)rememberSelection();
    state.geometry = result; state.points=[];
    state.pending = []; state.rectAnchor = null;
    document.getElementById('map-finish-polygon').disabled = true;
    setTool('pan');
    syncSelection();
  };
  document.getElementById('map-finish-polygon').onclick = finishPolygon;
  const cancelDraft = () => {
    clearTimeout(rectangleCommitTimer); rectangleCommitTimer = 0;
    if (!state.pending.length && !state.rectAnchor) return;
    state.pending = []; state.rectAnchor = null; document.getElementById('map-finish-polygon').disabled = true;
    setTool('pan'); drawOverlay(); setStatus('Чернетку скасовано. Попередню територію збережено.','Draft cancelled. The previous selection is unchanged.');
  };
  document.getElementById('map-clear-area').onclick = () => {
    rememberSelection(); clearTimeout(rectangleCommitTimer);
    state.geometry = null; state.points = []; state.pending = []; state.rectAnchor = null;
    document.getElementById('map-finish-polygon').disabled = true;
    syncSelection(); setTool('pan'); setStatus('AOI очищено. Намалюйте нову територію або вставте її вручну.','AOI cleared. Draw a new area or enter it manually.');
  };
  document.getElementById('map-zoom-in').onclick = () => zoomBy(1);
  document.getElementById('map-zoom-out').onclick = () => zoomBy(-1);
  document.getElementById('asf-stack-buffer').addEventListener('input',()=>{drawOverlay();renderControlPointList();});
  document.getElementById('asf-control-point-list').addEventListener('click',event=>{
    const button=event.target.closest?.('[data-remove-point]');if(!button)return;
    state.points.splice(Number(button.dataset.removePoint),1);syncSelection();
  });
  const setBasemap = value => {
    state.requestedBasemap=['satellite','satellite-labels'].includes(value)?value:'street';
    state.basemap=state.requestedBasemap!=='street'&&state.basemapAvailable?state.requestedBasemap:'street';
    for(const [name,id] of [['street','map-basemap-street'],['satellite','map-basemap-satellite'],['satellite-labels','map-basemap-satellite-labels']]){
      const button=document.getElementById(id);button.classList.toggle('active',state.basemap===name);button.setAttribute('aria-pressed',String(state.basemap===name));
    }
    renderTiles();
  };
  document.getElementById('map-basemap-street').onclick=()=>setBasemap('street');
  document.getElementById('map-basemap-satellite').onclick=()=>setBasemap('satellite');
  document.getElementById('map-basemap-satellite-labels').onclick=()=>setBasemap('satellite-labels');
  window.sarvexMapSetBasemap=setBasemap;
  window.sarvexMapRefreshBasemap=async()=>{
    try{
      const response=await fetch('/api/basemap/metadata',{credentials:'same-origin'});
      if(!response.ok)throw new Error('Satellite basemap is not configured');
      const metadata=await response.json();
      if(!metadata.styles?.satellite||!metadata.styles?.['satellite-labels'])throw new Error('Satellite basemap styles are incomplete');
      state.basemapMetadata=metadata.styles;state.basemapAvailable=true;
      document.getElementById('map-basemap-satellite').hidden=false;
      document.getElementById('map-basemap-satellite-labels').hidden=false;
      if(state.requestedBasemap!=='street')setBasemap(state.requestedBasemap);else renderTiles();
    }catch{
      state.basemapAvailable=false;state.basemapMetadata={};
      document.getElementById('map-basemap-satellite').hidden=true;
      document.getElementById('map-basemap-satellite-labels').hidden=true;
      setBasemap(state.requestedBasemap);
    }
  };

  map.addEventListener('wheel', event => {
    event.preventDefault();
    zoomBy(event.deltaY < 0 ? 1 : -1, eventPoint(event));
  }, {passive: false});
  const rectangleDraft = (a, b) => {
    return [[a[0],a[1]],[b[0],a[1]],[b[0],b[1]],[a[0],b[1]]];
  };
  map.addEventListener('pointerdown', event => {
    if(event.button!==0)return;
    state.suppressClick=false;
    if(state.readOnly){
      state.drag={kind:'pan',start:eventPoint(event),center:centerWorld(),moved:false};
      map.classList.add('dragging');map.setPointerCapture(event.pointerId);return;
    }
    const vertex=event.target.closest?.('[data-vertex]');
    const pointMarker=event.target.closest?.('[data-point-index]');
    const aoiPath=event.target.closest?.('[data-aoi]');
    if(state.tool==='polygon')return;
    protectedGesture=Boolean(vertex||pointMarker||aoiPath||event.target.closest?.('.product-footprint'));
    if(event.target.closest?.('.product-footprint')){state.suppressClick=true;return;}
    const point=eventPoint(event);
    if(pointMarker){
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
      if((state.tool==='pan'||state.tool==='rectangle')&&state.rectAnchor){
        state.pending=rectangleDraft(state.rectAnchor,pointAt(point));drawOverlay();
      }
      return;
    }
    if(state.drag.kind!=='pan'&&!state.drag.moved&&Math.hypot(point.x-state.drag.start.x,point.y-state.drag.start.y)<5)return;
    if(state.drag.kind==='pan'){
      const dx=point.x-state.drag.start.x,dy=point.y-state.drag.start.y;
      if(!state.drag.moved&&Math.hypot(dx,dy)<5)return;
      if(!state.drag.moved){state.drag.moved=true;if(state.rectAnchor)cancelDraft();}
      state.center=unproject({x:state.drag.center.x-dx,y:state.drag.center.y-dy});renderTiles();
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
    if(drag.kind==='pan')state.suppressClick=Boolean(drag.moved);
    else if(drag.kind==='control-point'&&drag.moved)syncSelection();
    else if((drag.kind==='vertex'||drag.kind==='shape')&&drag.moved)syncSelection();
    if(map.hasPointerCapture?.(event.pointerId))map.releasePointerCapture(event.pointerId);
  };
  map.addEventListener('pointerup',endDrag);
  map.addEventListener('pointercancel',endDrag);
  map.addEventListener('click',event=>{
    if(state.readOnly)return;
    if(state.suppressClick){state.suppressClick=false;return;}
    if(state.tool!=='polygon'&&event.target.closest?.('[data-aoi],[data-vertex],[data-point-index],.product-footprint'))return;
    const point=eventPoint(event);
    if(state.tool==='pan'||state.tool==='rectangle'){
      if(!state.rectAnchor){
        state.rectAnchor=pointAt(point);state.pending=rectangleDraft(state.rectAnchor,state.rectAnchor);drawOverlay();
        setStatus('Перший кут задано. Наведіть курсор і клацніть другий кут.','First corner set. Move the cursor and click the opposite corner.');
        return;
      }
      const corner=pointAt(point),screenA=screen(state.rectAnchor),dx=Math.abs(point.x-screenA.x),dy=Math.abs(point.y-screenA.y);
      if(dx<3||dy<3){setStatus('Прямокутник замалий. Задайте другий кут ще раз або натисніть Esc.','The rectangle is too small. Choose another corner or press Esc.');return;}
      const vertices=rectangleDraft(state.rectAnchor,corner);
      clearTimeout(rectangleCommitTimer);
      rectangleCommitTimer=setTimeout(()=>{
        const result=closeRing(vertices);
        if(!result)return;
        if(state.points.length)rememberSelection();
        state.geometry=result;state.points=[];state.pending=[];state.rectAnchor=null;
        setTool('pan');syncSelection();
      },500);
      return;
    }
    if(state.tool==='polygon'){
      const first=state.pending[0];
      if(first&&state.pending.length>=3){
        const start=screen(first);
        if(Math.hypot(start.x-point.x,start.y-point.y)<=12){finishPolygon();return;}
      }
      state.pending.push(pointAt(point));
      document.getElementById('map-finish-polygon').disabled=state.pending.length<3;
      drawOverlay();setStatus('Вершин: '+state.pending.length+'. Натисніть Enter або клацніть першу вершину для завершення.');
      return;
    }
  });
  map.addEventListener('dblclick',event=>{
    event.preventDefault();
    if(state.readOnly)return;
    if(protectedGesture||!['pan','rectangle','points'].includes(state.tool)||event.target.closest?.('[data-aoi],[data-vertex],[data-point-index],.product-footprint'))return;
    clearTimeout(rectangleCommitTimer);rectangleCommitTimer=0;
    state.pending=[];state.rectAnchor=null;
    if(state.geometry)rememberSelection();
    state.points.push(pointAt(eventPoint(event)));state.geometry=null;
    setTool('pan');syncSelection();
    setStatus('Контрольну точку додано.','Control point added.');
  });
  map.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&(state.pending.length||state.rectAnchor)){event.preventDefault();cancelDraft();}
    else if(event.key==='Enter'&&state.tool==='polygon'){event.preventDefault();finishPolygon();}
  });
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&(state.pending.length||state.rectAnchor)&&!map.contains(document.activeElement)){cancelDraft();}
    else if(event.key==='Enter'&&state.tool==='polygon'&&!['INPUT','TEXTAREA','SELECT','BUTTON'].includes(event.target?.tagName)){event.preventDefault();finishPolygon();}
  });

  aoiInput.addEventListener('input', () => {
    if (aoiInput.value.trim()) { state.points = []; pointsInput.value = ''; renderControlPointList(); }
    if (!aoiInput.value.trim()) { state.geometry = null; drawOverlay(); return; }
    try {
      const parsed = JSON.parse(aoiInput.value);
      if (parsed?.type === 'Polygon' || parsed?.type === 'MultiPolygon') {
        state.geometry = parsed; state.points = []; drawOverlay();
      }
    } catch { /* The form reports malformed manual input when search is submitted. */ }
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
    const labels=[['map-fit-selection','Вмістити територію','Fit selection'],['map-help-open','Довідка карти','Map help']];
    for(const [id,uk,en] of labels){const button=document.getElementById(id);button.setAttribute('aria-label',window.sarvexT?.(uk,en)??uk);button.title=window.sarvexT?.(uk,en)??uk;button.querySelector('.map-tool-label').textContent=window.sarvexT?.(uk,en)??uk;}
    statusSettings.textContent=window.sarvexT?.('Налаштування','Settings')??'Налаштування';
    const [uk,en,action]=lastStatus;statusText.textContent=window.sarvexT?.(uk,en)??uk;status.hidden=!uk;statusSettings.hidden=!action;updateScale();
    const translations=[['map-help-pan','Переміщення: перетягніть карту; колесо миші масштабує під курсором.','Pan: drag the map; the mouse wheel zooms at the cursor.'],['map-help-rectangle','Прямокутник: виберіть інструмент і клацніть два кути.','Rectangle: choose the tool and click two corners.'],['map-help-polygon','Полігон: додайте вершини; Enter або перша вершина завершує, Esc скасовує чернетку.','Polygon: add vertices; Enter or the first vertex finishes, Esc cancels the draft.'],['map-help-points','Точки: двічі клацніть, щоб додати точку; перетягніть маркер, щоб змінити координати.','Points: double-click to add one; drag a marker to edit its coordinates.']];
    for(const [id,ukText,enText] of translations){const item=document.getElementById(id);const [lead,body]=ukText.split(': '),[enLead,enBody]=enText.split(': ');item.replaceChildren();const strong=document.createElement('strong');strong.textContent=`${window.sarvexT?.(lead,enLead)??lead}: `;item.append(strong,document.createTextNode(window.sarvexT?.(body,enBody)??body));}
    document.getElementById('map-help-title').textContent=window.sarvexT?.('Керування картою','Map controls')??'Керування картою';
    document.getElementById('map-help-close').textContent=window.sarvexT?.('Закрити','Close')??'Закрити';
  };
  window.sarvexMapSetProducts = setProducts;
  window.sarvexMapCenterOn = (lon, lat, zoom = 11) => {
    if (!Number.isFinite(lon) || !Number.isFinite(lat)) return;
    state.center = [lon, lat]; state.zoom = Math.max(2, Math.min(18, zoom)); renderTiles();
  };
  window.sarvexMapSetTool = setTool;
  window.sarvexMapSetReadOnly = value => {
    state.readOnly=Boolean(value);
    if(state.readOnly){cancelDraft();setTool('pan');}
  };
  window.sarvexMapSetSelection = (geometry, points = []) => {
    clearTimeout(rectangleCommitTimer);previousSelection=null;restoreButton.hidden=true;state.rectAnchor=null;
    try{const key=previousKey(),saved=key?JSON.parse(localStorage.getItem(key)||'null'):null;
      if(saved&&Array.isArray(saved.points)&&(saved.geometry||saved.points.length)){previousSelection=saved;restoreButton.hidden=false;}}
    catch{}
    state.geometry = geometry || null; state.points = points; state.pending = [];
    renderControlPointList();
    drawOverlay();
  };
  window.sarvexMapGetView=()=>({center:[...state.center],zoom:state.zoom,basemap:state.requestedBasemap});
  window.sarvexMapSetView=view=>{
    if(!view||!Array.isArray(view.center)||view.center.length!==2||!view.center.every(Number.isFinite))return;
    if(Math.abs(view.center[0])>180||Math.abs(view.center[1])>85.05112878)return;
    state.center=[...view.center];state.zoom=Math.max(2,Math.min(18,Number.isInteger(view.zoom)?view.zoom:5));
    const viewBasemap=view.basemap;
    state.requestedBasemap=viewBasemap==='satellite-labels'?'satellite-labels':
      ['satellite','imagery'].includes(viewBasemap)?'satellite':viewBasemap==='street'?'street':'satellite-labels';
    state.basemap=state.requestedBasemap!=='street'&&state.basemapAvailable?state.requestedBasemap:'street';
    for(const [name,id] of [['street','map-basemap-street'],['satellite','map-basemap-satellite'],['satellite-labels','map-basemap-satellite-labels']]){
      const button=document.getElementById(id);button.classList.toggle('active',state.basemap===name);button.setAttribute('aria-pressed',String(state.basemap===name));
    }
    renderTiles();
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
      resultsBox.hidden=true;window.sarvexMapCenterOn(lon,lat,11);setStatus('Координати введено як широта, довгота; мережевий пошук не виконувався.');return;
    }
    resultsBox.hidden = false;
    resultsBox.textContent = window.sarvexT?.('Пошук місця…') ?? 'Пошук місця…';
    try {
      const response = await window.sarvexPlaceSearch(query);
      resultsBox.replaceChildren();
      for (const result of response.results || []) {
        const button = document.createElement('button');
        button.type = 'button'; button.textContent = result.display_name;
        button.onclick = () => { window.sarvexMapCenterOn(result.lon, result.lat, 11); resultsBox.hidden = true; };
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
    window.sarvexMapSetProducts(state.products||[]);
  };
})();

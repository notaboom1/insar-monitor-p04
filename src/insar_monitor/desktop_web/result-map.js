'use strict';
(() => {
  const canvas=document.getElementById('map');
  const tileRoot=document.getElementById('result-map-tiles');
  const toolbar=document.getElementById('result-map-toolbar');
  const status=document.getElementById('result-map-status');
  const attribution=document.getElementById('result-map-attribution');
  if(!canvas||!tileRoot||!toolbar)return;
  const state={data:null,grid:null,center:[0,20],zoom:2,style:'street',requestedStyle:'satellite-labels',available:false,
    metadata:{},preferredView:null,drag:null,suppressClick:false,layerVisible:true,opacity:1,transform:null,tileRenderId:0,tilesLoaded:0,tilesFailed:0};
  const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));
  const basePixel=(lon,lat)=>{
    const bounded=clamp(lat,-85.05112878,85.05112878),sine=Math.sin(bounded*Math.PI/180);
    return {x:(lon+180)/360*256,y:(0.5-Math.log((1+sine)/(1-sine))/(4*Math.PI))*256};
  };
  const worldPixel=(lon,lat,zoom)=>{const point=basePixel(lon,lat),factor=2**zoom;return {x:point.x*factor,y:point.y*factor};};
  const inverseWorld=(x,y,zoom)=>{
    const size=256*2**zoom,lon=x/size*360-180,n=Math.PI-2*Math.PI*y/size;
    return [lon,180/Math.PI*Math.atan(Math.sinh(n))];
  };
  function gridFor(data){
    if(data?.kind!=='raster'||data.coordinates!=='geographic_grid'||data.coordinate_reference!=='EPSG:4326')return null;
    const grid=data.grid_transform,shape=data.full_shape;
    if(!grid||!Array.isArray(shape)||shape.length!==2)return null;
    const {west,north,x_step,y_step}=grid;
    if(![west,north,x_step,y_step].every(Number.isFinite)||x_step===0||y_step===0||shape.some(v=>!Number.isInteger(v)||v<1))return null;
    const east=west+shape[1]*x_step,south=north+shape[0]*y_step;
    const minLon=Math.min(west,east),maxLon=Math.max(west,east);
    if(minLon < -180 || maxLon > 180 || minLon>=maxLon || Math.max(north,south)>85 || Math.min(north,south)<-85)return null;
    return {west,north,east,south,minLon,maxLon,x_step,y_step,height:shape[0],width:shape[1],step:data.step||1};
  }
  function fit(grid){
    const a=basePixel(grid.west,grid.north),b=basePixel(grid.east,grid.south);
    const spanX=Math.max(1,Math.abs(b.x-a.x)),spanY=Math.max(1,Math.abs(b.y-a.y));
    const width=Math.max(1,canvas.width-56),height=Math.max(1,canvas.height-56);
    const zoom=clamp(Math.floor(Math.log2(Math.min(width/spanX,height/spanY))),0,19);
    const scale=2**zoom;
    const centerX=(a.x+b.x)/2*scale,centerY=(a.y+b.y)/2*scale;
    state.zoom=zoom;state.center=inverseWorld(centerX,centerY,zoom);
    if(state.preferredView?.center?.length===2){
      const [lon,lat]=state.preferredView.center;
      const marginLon=(grid.maxLon-grid.minLon)*0.2,marginLat=(Math.max(grid.north,grid.south)-Math.min(grid.north,grid.south))*0.2;
      if(Number.isFinite(lon)&&Number.isFinite(lat)&&lon>=grid.minLon-marginLon&&lon<=grid.maxLon+marginLon&&lat>=Math.min(grid.north,grid.south)-marginLat&&lat<=Math.max(grid.north,grid.south)+marginLat){
        state.center=[lon,lat];state.zoom=clamp(Math.round(Number(state.preferredView.zoom)||zoom),0,19);
      }
    }
    const center=worldPixel(state.center[0],state.center[1],state.zoom);
    state.transform={zoom:state.zoom,worldSize:256*2**state.zoom,cx:center.x,cy:center.y,grid};
  }
  let lastStatus=['','',false];
  const statusText=document.getElementById('result-map-status-text'),statusSettings=document.getElementById('result-map-status-settings');
  function setStatus(text='',english=text,showSettings=false){lastStatus=[text,english,showSettings];statusText.textContent=window.sarvexT?.(text,english)||text;status.hidden=!text;statusSettings.hidden=!showSettings;if(showSettings)statusSettings.textContent=window.sarvexT?.('Налаштування','Settings')||'Налаштування';}
  statusSettings.onclick=()=>window.sarvexOpenSettings?.();
  function publishView(){window.sarvexProjectMapViewChanged?.({center:[...state.center],zoom:state.zoom,basemap:state.requestedStyle});}
  function updateButtons(){
    for(const [style,id] of [['satellite','result-basemap-satellite'],['satellite-labels','result-basemap-satellite-labels'],['street','result-basemap-street']]){
      const button=document.getElementById(id);if(!button)continue;
      button.classList.toggle('active',style===state.style);button.setAttribute('aria-pressed',String(style===state.style));
      button.disabled=Boolean(state.data&&!state.grid)&&style!=='street';
    }
  }
  function updateAttribution(){
    attribution.replaceChildren();
    if(state.style==='street'){
      const link=document.createElement('a');link.href='https://www.openstreetmap.org/copyright';link.target='_blank';link.rel='noreferrer';
      link.textContent='© OpenStreetMap contributors';attribution.append(link);return;
    }
    attribution.textContent=state.metadata[state.style]?.attribution||'ArcGIS World Imagery';
  }
  function renderTiles(){
    const renderId=++state.tileRenderId;state.tilesLoaded=0;state.tilesFailed=0;
    if(!state.grid||!state.transform){tileRoot.replaceChildren();tileRoot.hidden=true;updateButtons();return;}
    tileRoot.hidden=false;
    const width=canvas.width,height=canvas.height,ratio=canvas.clientWidth/Math.max(1,width);
    const center=worldPixel(state.center[0],state.center[1],state.zoom);
    state.transform={zoom:state.zoom,worldSize:256*2**state.zoom,cx:center.x,cy:center.y,grid:state.grid};
    const satellite=state.style!=='street',labels=state.style==='satellite-labels';
    const size=labels?512:256,level=labels?Math.max(0,state.zoom-1):state.zoom,count=2**level;
    const minX=Math.floor((center.x-width/2)/size)-1,maxX=Math.floor((center.x+width/2)/size)+1;
    const minY=Math.max(0,Math.floor((center.y-height/2)/size)-1),maxY=Math.min(count-1,Math.floor((center.y+height/2)/size)+1);
    const fragment=document.createDocumentFragment();
    for(let x=minX;x<=maxX;x++)for(let y=minY;y<=maxY;y++){
      const image=document.createElement('img'),wrapped=((x%count)+count)%count;
      image.alt='';image.draggable=false;image.referrerPolicy='strict-origin';image.loading='eager';
      image.style.width=`${size*ratio}px`;image.style.height=`${size*ratio}px`;
      image.style.left=`${(canvas.clientWidth/2+(x*size-center.x)*ratio)}px`;
      image.style.top=`${(canvas.clientHeight/2+(y*size-center.y)*ratio)}px`;
      image.src=satellite?`/api/basemap/tile/${state.style}/${level}/${y}/${wrapped}`:`https://tile.openstreetmap.org/${state.zoom}/${wrapped}/${y}.png`;
      image.onload=()=>{if(renderId!==state.tileRenderId)return;state.tilesLoaded++;if(state.tilesFailed===0)setStatus('');};
      image.onerror=()=>{if(renderId!==state.tileRenderId)return;state.tilesFailed++;setStatus('Базова карта недоступна. Геоприв’язаний шар результату залишається видимим.','Basemap unavailable. The georeferenced results layer remains visible.',satellite);};
      fragment.append(image);
    }
    tileRoot.replaceChildren(fragment);updateAttribution();updateButtons();
    const unavailable=!state.available&&state.requestedStyle!=='street';
    if(unavailable)setStatus('Супутник не підключено. Доступна схематична карта; налаштуйте ArcGIS у параметрах.','Satellite imagery is not configured. The schematic map is available; configure ArcGIS in settings.',true);
    else setStatus('');
    updateScale();publishView();
  }
  function updateScale(){
    if(!state.grid||!state.transform)return;
    const line=document.getElementById('result-map-scale-line'),label=document.getElementById('result-map-scale-label'),scale=document.getElementById('result-map-scale');
    const lat=state.center[1],metersPerPixel=Math.max(1e-6,Math.cos(lat*Math.PI/180)*40075016.68557849/(256*2**state.zoom));
    const target=metersPerPixel*112,power=10**Math.floor(Math.log10(target)),fraction=target/power,nice=(fraction>=5?5:fraction>=2?2:1)*power;
    line.style.width=`${Math.max(24,Math.min(150,nice/metersPerPixel))}px`;label.textContent=nice>=1000?`${Number((nice/1000).toPrecision(2))} ${document.documentElement.lang==='en'?'km':'км'}`:`${Math.round(nice)} ${document.documentElement.lang==='en'?'m':'м'}`;scale.hidden=false;
  }
  function setBasemap(value){
    state.requestedStyle=['satellite','satellite-labels'].includes(value)?value:'street';
    state.style=state.requestedStyle!=='street'&&state.available?state.requestedStyle:'street';
    updateButtons();renderTiles();
  }
  async function refreshBasemap(){
    try{
      const response=await fetch('/api/basemap/metadata',{credentials:'same-origin'});
      if(!response.ok)throw new Error('Satellite basemap unavailable');
      const metadata=await response.json();
      if(!metadata.styles?.satellite||!metadata.styles?.['satellite-labels'])throw new Error('Satellite basemap styles are incomplete');
      state.metadata=metadata.styles;state.available=true;
      document.getElementById('result-basemap-satellite').hidden=false;
      document.getElementById('result-basemap-satellite-labels').hidden=false;
      setBasemap(state.requestedStyle);
    }catch{
      state.metadata={};state.available=false;state.style='street';
      document.getElementById('result-basemap-satellite').hidden=true;
      document.getElementById('result-basemap-satellite-labels').hidden=true;
      setBasemap(state.requestedStyle);
    }
  }
  function setProduct(data){
    if(!data){state.data=null;state.grid=null;state.transform=null;tileRoot.replaceChildren();tileRoot.hidden=true;setStatus('');document.getElementById('result-map-scale').hidden=true;return null;}
    if(state.data!==data){state.data=data;state.grid=gridFor(data);state.transform=null;
      if(state.grid){state.style=state.requestedStyle!=='street'&&state.available?state.requestedStyle:'street';fit(state.grid);setStatus('');renderTiles();}
      else{tileRoot.replaceChildren();tileRoot.hidden=true;state.transform=null;document.getElementById('result-map-scale').hidden=true;
        state.style='street';
        setStatus(data.kind==='raster'?'Радарна сітка без карти WGS84 affine transform; базова карта вимкнена.':'PS точки збережено в локальній ENU сітці; карта не геоприв’язана.',data.kind==='raster'?'Radar grid has no WGS84 affine transform; basemap disabled.':'PS points are in a local ENU grid; no geographic map is available.');updateButtons();}
    }
    return state.transform;
  }
  function project(lon,lat){
    if(!state.transform)return null;
    const point=worldPixel(lon,lat,state.zoom),ratio=canvas.width/Math.max(1,canvas.clientWidth);
    return {x:(canvas.clientWidth/2+(point.x-state.transform.cx))*ratio,
      y:(canvas.clientHeight/2+(point.y-state.transform.cy))*ratio};
  }
  function hitTest(x,y){
    if(state.suppressClick){state.suppressClick=false;return null;}
    const t=state.transform,g=state.grid;if(!t||!g)return null;
    const ratio=canvas.width/Math.max(1,canvas.clientWidth);
    const lonLat=inverseWorld(t.cx+(x-canvas.width/2),t.cy+(y-canvas.height/2),state.zoom);
    const col=Math.floor((lonLat[0]-g.west)/(g.x_step*g.step));
    const row=Math.floor((lonLat[1]-g.north)/(g.y_step*g.step));
    if(row<0||col<0||row>=Math.ceil(g.height/g.step)||col>=Math.ceil(g.width/g.step))return null;
    return {row:row*g.step,column:col*g.step};
  }
  function redraw(){window.sarvexAppRedrawMap?.();updateScale();}
  function setLayerVisible(value){state.layerVisible=Boolean(value);canvas.style.visibility=state.layerVisible?'visible':'hidden';}
  function setOpacity(value){state.opacity=clamp(Number(value)/100,0,1);canvas.style.opacity=String(state.opacity);}
  function setView(view){
    if(view&&Array.isArray(view.center)&&view.center.length===2&&view.center.every(Number.isFinite))state.preferredView={center:[...view.center],zoom:view.zoom,basemap:view.basemap};
    if(view?.basemap)setBasemap(view.basemap);
  }
  window.sarvexResultMapLanguageChanged=()=>{const [uk,en,action]=lastStatus;setStatus(uk,en,action);updateScale();};
  document.getElementById('result-basemap-satellite').onclick=()=>setBasemap('satellite');
  document.getElementById('result-basemap-satellite-labels').onclick=()=>setBasemap('satellite-labels');
  document.getElementById('result-basemap-street').onclick=()=>setBasemap('street');
  document.getElementById('result-layer-velocity').onchange=event=>setLayerVisible(event.target.checked);
  document.getElementById('result-opacity').oninput=event=>setOpacity(event.target.value);
  canvas.addEventListener('wheel',event=>{
    if(!state.grid)return;event.preventDefault();
    const rect=canvas.getBoundingClientRect(),ratio=canvas.width/Math.max(1,rect.width);
    const x=(event.clientX-rect.left)*ratio,y=(event.clientY-rect.top)*ratio;
    const oldCenter=worldPixel(state.center[0],state.center[1],state.zoom);
    const anchor=inverseWorld(oldCenter.x+(x-canvas.width/2),oldCenter.y+(y-canvas.height/2),state.zoom);
    const nextZoom=clamp(state.zoom+(event.deltaY<0?1:-1),0,19);if(nextZoom===state.zoom)return;
    const anchored=worldPixel(anchor[0],anchor[1],nextZoom);state.zoom=nextZoom;
    state.center=inverseWorld(anchored.x-(x-canvas.width/2),anchored.y-(y-canvas.height/2),nextZoom);
    renderTiles();redraw();
  },{passive:false});
  canvas.addEventListener('pointerdown',event=>{
    if(!state.grid||event.button!==0)return;
    state.drag={x:event.clientX,y:event.clientY,center:worldPixel(state.center[0],state.center[1],state.zoom),moved:false};canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener('pointermove',event=>{
    if(!state.drag)return;const ratio=canvas.width/Math.max(1,canvas.clientWidth),dx=(event.clientX-state.drag.x)*ratio,dy=(event.clientY-state.drag.y)*ratio;
    if(Math.abs(dx)+Math.abs(dy)>2)state.drag.moved=true;
    const center=inverseWorld(state.drag.center.x-dx,state.drag.center.y-dy,state.zoom);state.center=center;renderTiles();redraw();
  });
  canvas.addEventListener('pointerup',()=>{
    if(!state.drag)return;state.suppressClick=state.drag.moved;state.drag=null;
  });
  canvas.addEventListener('dblclick',event=>event.preventDefault());
  window.sarvexResultMap={setProduct,project,hitTest,setBasemap,setView,setLayerVisible,setOpacity,
    resize:()=>{if(state.grid)renderTiles();},
    layerVisible:()=>state.layerVisible,opacity:()=>state.opacity};
  window.sarvexResultMapRefreshBasemap=refreshBasemap;
  refreshBasemap();
  new ResizeObserver(()=>{if(state.grid){fit(state.grid);renderTiles();redraw();}}).observe(canvas);
})();

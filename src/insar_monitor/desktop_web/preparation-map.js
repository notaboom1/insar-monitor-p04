'use strict';
(() => {
  const rad = Math.PI / 180;
  const project = ([x, y]) => [(x + 180) / 360, (1 - Math.asinh(Math.tan(rad * y)) / Math.PI) / 2];
  const geographic = ([x, y]) => [360 * x - 180, Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) / rad];
  const clamp = (a, lo, hi) => Math.max(lo, Math.min(a, hi));
  function extent(points) {
    const xs = points.map((p) => p[0]),
      ys = points.map((p) => p[1]);
    return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
  }
  // Sutherland-Hodgman. Ignore touches, keep any positive area. The final
  // selection is made by the engine on actual radar pixel centres.
  function intersects(ring, box) {
    if (!box) return true;
    let out = ring;
    for (let k = 0; k < 4; k++) {
      const axis = k % 2,
        limit = box[k],
        inside = (p) => (k < 2 ? p[axis] >= limit : p[axis] <= limit);
      const input = out;
      if (input.length < 3) return false;
      let a = input.at(-1);
      out = [];
      for (const b of input) {
        if (inside(a) !== inside(b)) {
          const t = (limit - a[axis]) / (b[axis] - a[axis]);
          out.push(a.map((v, i) => v + t * (b[i] - v)));
        }
        if (inside(b)) out.push(b);
        a = b;
      }
    }
    if (out.length < 3) return false;
    const [x, y] = out[0];
    return (
      Math.abs(
        out.reduce((sum, [ax, ay], i) => {
          const [bx, by] = out[(i + 1) % out.length];
          return sum + (ax - x) * (by - y) - (bx - x) * (ay - y);
        }, 0),
      ) > 1e-19
    );
  }
  const earth = 6371008.8;
  function squareAt([lon,lat], metres) {
    if(![lon,lat,metres].every(Number.isFinite)||metres<10||metres>100000)return null;
    const dy=metres/(2*earth)/rad, dx=dy/Math.cos(lat*rad);
    if(lon-dx < -180 || lon+dx > 180 || lat-dy < -85.05112878 || lat+dy > 85.05112878)return null;
    return [lon-dx,lat-dy,lon+dx,lat+dy];
  }
  function sideOf(box) { return box ? (box[3]-box[1])*rad*earth : 0; }
  function mount(canvas, credit, changed, initialBox=null) {
    const ctx = canvas.getContext('2d'),
      imagery = window.sarvexImagery;
    const initialView=window.sarvexMapGetView?.()||{center:[24,49],zoom:5};
    let center = project(initialView.center),
      zoom = clamp(initialView.zoom||5,1,22),
      box = null,
      parts = [],
      common = [],
      zones = [],
      masks = [],
      drag = null,
      mode = 'select',
      satellite = true,
      side = 1000,
      locked = true,
      minZoom = 1,
      fallbackQueued = false,
      frame,
      disposed = false;
    const tiles = new Map();
    const footprintMask=document.createElement('canvas'), footprintEdge=document.createElement('canvas');
    const labels=document.createElement('div');
    labels.className='prep-place-labels';
    credit.id='prep-map-credit';labels.dataset.placeCredit=credit.id;
    canvas.parentElement.append(labels);
    const markerRefresh=()=>redraw();
    window.addEventListener('sarvex-map-markers-changed',markerRefresh);
    function bounds(){
      const pts=parts.flatMap(p=>p.ring.map(project));
      if(pts.length)return extent(pts);
      return initialBox?extent([project([initialBox[0],initialBox[1]]),project([initialBox[2],initialBox[3]])]):null;
    }
    function constrain(c){
      const b=locked?bounds():null;
      if(!b)return c.map(v=>clamp(v,0,1));
      const padX=Math.max((b[2]-b[0])*.2,canvas.width/size()*.12);
      const padY=Math.max((b[3]-b[1])*.2,canvas.height/size()*.12);
      return [clamp(c[0],Math.max(0,b[0]-padX),Math.min(1,b[2]+padX)),
        clamp(c[1],Math.max(0,b[1]-padY),Math.min(1,b[3]+padY))];
    }
    const size = () => 256 * 2 ** zoom;
    const local = ([x, y]) => [
      (x - center[0]) * size() + canvas.width / 2,
      (y - center[1]) * size() + canvas.height / 2,
    ];
    const world = ([x, y]) => [
      center[0] + (x - canvas.width / 2) / size(),
      center[1] + (y - canvas.height / 2) / size(),
    ];
    function redraw() {
      if (!frame && !disposed) frame = requestAnimationFrame(draw);
    }
    function path(ring) {
      ring.forEach((p, i) => {
        const [x, y] = local(project(p));
        if (i) ctx.lineTo(x, y);
        else ctx.moveTo(x, y);
      });
      ctx.closePath();
    }
    const offline = document.createElement('small');
    offline.className = 'prep-offline';
    offline.textContent =
      window.sarvexT?.(
        'Підкладка недоступна',
        'Basemap unavailable',
      ) ?? 'Підкладка недоступна';
    offline.hidden = true;
    credit.after(offline);
    function background() {
      let loaded = false,
        pending = false;
      ctx.fillStyle = '#233c47';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      if (satellite ? !!imagery : true) {
        const level = Math.min(zoom, satellite ? imagery.maxZoom() : 19),
          n = 2 ** level,
          step = size() / n;
        const [x0, y0] = world([0, 0]).map((v) => Math.floor(v * n));
        const [x1, y1] = world([canvas.width, canvas.height]).map((v) => Math.floor(v * n));
        for (let x = Math.max(x0, 0); x <= Math.min(n - 1, x1); x++)
          for (let y = Math.max(y0, 0); y <= Math.min(n - 1, y1); y++) {
            const url = satellite ? imagery.tileUrl(level, y, x) :
              'https://tile.openstreetmap.org/'+level+'/'+x+'/'+y+'.png';
            let image = tiles.get(url);
            if (!image) {
              image = new Image();
              image.referrerPolicy = satellite ? imagery.referrerPolicy() : 'strict-origin';
              image.onload = image.onerror = redraw;
              image.src = url;
              if (tiles.size >= 96) tiles.delete(tiles.keys().next().value);
            } else tiles.delete(url);
            tiles.set(url, image);
            if (!image.complete) pending = true;
            if (image.naturalWidth) {
              loaded = true;
              const [px, py] = local([x / n, y / n]);
              ctx.drawImage(image, Math.round(px), Math.round(py), step, step);
            }
          }
      }
      if(satellite && !pending && !loaded && tiles.size && !fallbackQueued){
        fallbackQueued=true;
        queueMicrotask(()=>{if(!disposed && satellite)imageryMode(false);});
      }
      offline.hidden = pending || loaded;
      credit.hidden = !loaded;
      ctx.strokeStyle = 'rgba(212,241,246,.15)';
      ctx.beginPath();
      const [ox, oy] = local([0, 0]);
      for (let x = ox % 96; x < canvas.width; x += 96) {
        ctx.moveTo(x, 0);
        ctx.lineTo(x, canvas.height);
      }
      for (let y = oy % 96; y < canvas.height; y += 96) {
        ctx.moveTo(0, y);
        ctx.lineTo(canvas.width, y);
      }
      ctx.stroke();
    }
    function draw() {
      frame = null;
      if (disposed || canvas.clientWidth === 0) return;
      canvas.width = canvas.clientWidth;
      canvas.height = canvas.clientHeight;
      ctx.save();
      ctx.filter = 'grayscale(100%) brightness(48%)';
      background();
      ctx.restore();
      for(const zone of zones){
        if(!zone.parts.length || !zone.common.length)continue;
        ctx.save();ctx.beginPath();
        for(const p of zone.parts)path(p.ring);
        ctx.clip();ctx.beginPath();zone.common.forEach(path);ctx.clip('evenodd');
        if(box){
          const [w,s,e,n]=box, [x,y]=local(project([w,n])), [r,b]=local(project([e,s]));
          ctx.beginPath();ctx.rect(x,y,r-x,b-y);ctx.clip();
        }
        background();ctx.restore();
      }
      ctx.lineWidth = 1.8;
      ctx.strokeStyle = '#4ee2c3';
      ctx.font = 'bold 12px system-ui';
      if(parts.length){
        footprintMask.width=footprintEdge.width=canvas.width;
        footprintMask.height=footprintEdge.height=canvas.height;
        const mask=footprintMask.getContext('2d'), edge=footprintEdge.getContext('2d');
        mask.fillStyle='#fff';
        for(const part of parts){
          mask.beginPath();
          part.ring.forEach((p,i)=>{const [x,y]=local(project(p));if(i)mask.lineTo(x,y);else mask.moveTo(x,y);});
          mask.closePath();mask.fill();
        }
        for(const [dx,dy] of [[-1,-1],[0,-1],[1,-1],[-1,0],[1,0],[-1,1],[0,1],[1,1]])
          edge.drawImage(footprintMask,dx,dy);
        edge.globalCompositeOperation='destination-out';edge.drawImage(footprintMask,0,0);
        edge.globalCompositeOperation='source-in';edge.fillStyle='#4ee2c3';edge.fillRect(0,0,canvas.width,canvas.height);
        ctx.drawImage(footprintEdge,0,0);
      }
      for(const zone of zones){
        if(!zone.swath || !zone.parts.length)continue;
        const [w,s,e,n]=extent(zone.parts.flatMap(p=>p.ring));
        const [x,y]=local(project([(w+e)/2,(s+n)/2]));
        if(x<0||y<0||x>canvas.width-35||y>canvas.height-20)continue;
        ctx.fillStyle='#102725';ctx.fillRect(x-18,y-11,38,20);
        ctx.fillStyle='#7dffe4';ctx.fillText(zone.swath,x-13,y+4);
      }
      ctx.save();
      ctx.beginPath();
      for (const p of parts) path(p.ring);
      ctx.clip();
      ctx.lineWidth = 1;
      ctx.setLineDash([6, 5]);
      ctx.strokeStyle = '#fff';
      ctx.beginPath();
      common.forEach(path);
      ctx.stroke();
      ctx.restore();
      for (const [color, geometry] of masks) {
        const polygons = geometry?.type === 'Polygon' ? [geometry.coordinates] :
          geometry?.type === 'MultiPolygon' ? geometry.coordinates : [];
        ctx.fillStyle = color;
        for (const polygon of polygons) {
          ctx.beginPath();
          polygon.forEach(path);
          ctx.fill('evenodd');
        }
      }
      const markers=window.sarvexMapGetMarkers?.()||[], ids=window.sarvexMapGetMarkerIdentity?.().ids||[];
      for(const [i,m] of markers.entries()){
        const [x,y]=local(project(m));
        if(x<0||y<0||x>canvas.width||y>canvas.height)continue;
        ctx.beginPath();ctx.arc(x,y,6,0,2*Math.PI);ctx.fillStyle='#ffcf5b';ctx.fill();
        ctx.strokeStyle='#17242b';ctx.lineWidth=2;ctx.stroke();
        ctx.fillStyle='#fff';ctx.font='bold 12px system-ui';ctx.fillText('#'+ids[i],x+9,y-7);
      }
      window.sarvexPlaceLabels?.render(labels,geographic(center),zoom,canvas.width,canvas.height,1,true);
      if (box) {
        const [w, s, e, n] = box,
          [x, y] = local(project([w, n])),
          [r, b] = local(project([e, s]));
        ctx.fillStyle = 'rgba(255,185,51,.15)';
        ctx.fillRect(x, y, r - x, b - y);
        ctx.strokeStyle = '#ffc358';
        ctx.lineWidth = 2.5;
        ctx.strokeRect(x, y, r - x, b - y);
        ctx.fillStyle = '#ffc358';
        for (const a of [x, r]) for (const t of [y, b]) ctx.fillRect(a - 3, t - 3, 6, 6);
      }
      ctx.fillStyle = '#09161dd9';
      ctx.fillRect(0, canvas.height - 24, canvas.width, 24);
      ctx.fillStyle = '#d2e3ea';
      ctx.font = '12px monospace';
      ctx.fillText(
        'WGS84   ' +
          geographic(center)
            .map((v) => v.toFixed(6) + '°')
            .join('   ') +
          '     z' +
          zoom,
        10,
        canvas.height - 8,
      );
    }
    function fit() {
      const focus=parts.length?null:(box||initialBox);
      const points=focus ? [project([focus[0],focus[1]]),project([focus[2],focus[3]])] :
        parts.flatMap(p=>p.ring.map(project));
      if (!points.length || canvas.clientWidth<50 || canvas.clientHeight<70) return;
      const [x, y, r, b] = extent(points);
      center = [(x + r) / 2, (y + b) / 2];
      zoom = clamp(
        Math.floor(
          Math.log2(
            Math.min((canvas.clientWidth - 48) / (r - x), (canvas.clientHeight - 60) / (b - y)) / 256,
          ),
        ),
        1,
        22,
      );
      minZoom=Math.max(1,zoom-2);
      center=constrain(center);
      redraw();
    }
    function scale(delta, p = [canvas.width / 2, canvas.height / 2]) {
      if (drag) return;
      const a = world(p);
      zoom = clamp(zoom + delta, locked?minZoom:1, 22);
      const b = world(p);
      center = constrain(center.map((v, i) => v + a[i] - b[i]));
      redraw();
    }
    const pos = (e) => {
      const rect = canvas.getBoundingClientRect();
      return [clamp(e.clientX - rect.left, 0, rect.width), clamp(e.clientY - rect.top, 0, rect.height)];
    };
    canvas.onwheel = (e) => {
      e.preventDefault();
      scale(e.deltaY < 0 ? 1 : -1, pos(e));
    };
    canvas.onpointerdown = (e) => {
      if (drag || e.button !== 0) return;
      if(mode==='marker-add' || mode==='marker-remove'){
        const p=pos(e);
        if(mode==='marker-add')window.sarvexMapAddMarker?.(geographic(world(p)));
        else {
          const markers=window.sarvexMapGetMarkers?.()||[], ids=window.sarvexMapGetMarkerIdentity?.().ids||[];
          let best=-1, distance=18;
          markers.forEach((m,i)=>{const [x,y]=local(project(m)),d=Math.hypot(x-p[0],y-p[1]);if(d<distance){best=i;distance=d;}});
          if(best>=0)window.sarvexMapRemoveMarker?.(ids[best]);
        }
        redraw();return;
      }
      if(mode==='point' && !e.shiftKey) {
        const next=squareAt(geographic(world(pos(e))),side);
        if(next){box=next;changed(box);redraw();}
        return;
      }
      canvas.setPointerCapture(e.pointerId);
      drag = { id: e.pointerId, start: pos(e), center, box, pan: mode === 'pan' || e.shiftKey };
    };
    canvas.onpointermove = (e) => {
      if (!drag || drag.id !== e.pointerId) return;
      const p = pos(e);
      if (drag.pan) center = constrain(drag.center.map((v, i) => v + (drag.start[i] - p[i]) / size()));
      else {
        const a=geographic(world(drag.start)), b=geographic(world(p));
        const mid=[(a[0]+b[0])/2,(a[1]+b[1])/2];
        const width=Math.abs(b[0]-a[0])*rad*earth*Math.cos(mid[1]*rad);
        const height=Math.abs(b[1]-a[1])*rad*earth;
        box = Math.min(width,height)>=10 ? (squareAt(mid,Math.min(width,height))||drag.box) : drag.box;
        changed(box);
      }
      redraw();
    };
    canvas.onpointerup = (e) => {
      if (drag?.id === e.pointerId) {
        canvas.onpointermove(e);
        drag = null;
      }
    };
    canvas.onlostpointercapture = (e) => {
      if (drag?.id === e.pointerId) {
        box = drag.box;
        drag = null;
        changed(box);
        redraw();
      }
    };
    const observer = new ResizeObserver(redraw);
    observer.observe(canvas);
    function imageryMode(on) {
      satellite = on;
      canvas.dispatchEvent(new CustomEvent('basemapchange',{detail:on}));
      credit.hidden = !on;
      if (on) imagery?.credit(credit);
      else {const a=document.createElement('a');a.href='https://www.openstreetmap.org/copyright';
        a.textContent='© OpenStreetMap contributors';a.target='_blank';a.rel='noreferrer';credit.replaceChildren(a);}
      redraw();
    }
    imageryMode(true);
    return {
      fit,
      scale,
      imageryMode,
      setSize(metres){side=metres;},
      setLocked(value){locked=value;if(locked){zoom=Math.max(zoom,minZoom);center=constrain(center);}redraw();},
      refresh:redraw,
      getCenter(){return geographic(center);},
      mode(next) {
        mode = next;
        canvas.style.cursor = mode === 'pan' ? 'grab' : 'crosshair';
      },
      data(list, geometry, roi, reset = true, extras = [], swath = '') {
        const rings=g=>g?.type==='Polygon'?g.coordinates:g?.type==='MultiPolygon'?g.coordinates.flat():[];
        zones=[{list,geometry,swath},...extras].map(z=>({parts:z.list,common:rings(z.geometry),swath:z.swath}));
        parts=zones.flatMap(z=>z.parts);common=zones.flatMap(z=>z.common);
        box=roi;drag=null;
        if (reset) fit();
        redraw();
      },
      coverageMasks(gaps, overlaps) {
        masks = [['rgba(255,65,70,.55)', gaps], ['rgba(40,190,255,.55)', overlaps]];
        redraw();
      },
      setBox(next) {
        box = next;
        changed(box);
        redraw();
      },
      destroy() {
        disposed = true;
        observer.disconnect();
        window.removeEventListener('sarvex-map-markers-changed',markerRefresh);
        window.sarvexPlaceLabels?.remove(labels);labels.remove();
        cancelAnimationFrame(frame);
        tiles.clear();
      },
    };
  }
  window.sarvexPreparationMap = { mount, intersects, squareAt, sideOf };
})();

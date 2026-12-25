'use strict';
(() => {
  // Coordinates are stored in WGS84. Labels are drawn in Web Mercator pixels.
  const views = new Map();
  let places = [], loading = null, retryAfter = 0, frame = 0;
  const project = (lon, lat) => {
    const s = Math.sin(Math.max(-85.05112878, Math.min(85.05112878, lat)) * Math.PI / 180);
    return [(lon + 180) / 360 * 256, (0.5 - Math.log((1+s)/(1-s))/(4*Math.PI))*256];
  };
  function schedule() {
    if (!frame) frame=requestAnimationFrame(()=>{frame=0;for(const [root,view] of views) if(root.isConnected) draw(root,view);});
  }
  function load() {
    if (loading || Date.now()<retryAfter) return;
    loading=Promise.all(['places-world.json','places-ua.json'].map(async file=>{
      const response=await fetch('/assets/'+file);
      if(!response.ok) throw Error('Place labels unavailable');
      return response.json();
    })).then(groups=>{
      places=groups.flat().map(([lon,lat,uk,en,min,priority])=>{
        const [x,y]=project(lon,lat);return {x,y,uk,en,min,priority};
      }).sort((a,b)=>b.priority-a.priority);
      schedule();
    }).catch(()=>{retryAfter=Date.now()+30000;}).finally(()=>{loading=null;});
  }
  function credit(root) {
    const id=root.dataset.placeCredit||(root.id==='asf-map-tiles'?'map-attribution':'result-map-attribution');
    const attribution=document.getElementById(id);
    if(!attribution || attribution.querySelector('.place-label-credit')) return;
    const credit=document.createElement('span');credit.className='place-label-credit';
    credit.append(document.documentElement.lang==='en'?' · Places: ':' · Назви: ');
    for(const [name,href] of [['КАТОТТГ','https://github.com/alexbabintsev/ua-geo'],
      ['© OpenStreetMap','https://www.openstreetmap.org/copyright'],
      ['ODbL','https://opendatacommons.org/licenses/odbl/1-0/'],
      ['Дані','/assets/places-ua.json'],
      ['Natural Earth','https://www.naturalearthdata.com/about/terms-of-use/']]) {
      if(credit.querySelector('a'))credit.append(' · ');
      const a=document.createElement('a');a.textContent=name;a.href=href;a.target='_blank';a.rel='noreferrer';credit.append(a);
    }
    attribution.append(credit);
  }
  function draw(root, view) {
    root.querySelector('.place-label-layer')?.remove();
    if(!view.enabled || !view.width || !view.height || !places.length) return;
    const {center,zoom,width,height,ratio}=view, [cx,cy]=project(...center);
    const factor=2**zoom, world=256*factor, x0=cx*factor, y0=cy*factor;
    const w=width*ratio,h=height*ratio, layer=document.createElement('div');
    layer.className='place-label-layer';layer.setAttribute('aria-hidden','true');
    const occupied=new Map(), english=document.documentElement.lang==='en';
    const cells=(box)=>{
      const keys=[];
      for(let x=Math.floor(box[0]/64);x<=Math.floor(box[2]/64);x++)
        for(let y=Math.floor(box[1]/32);y<=Math.floor(box[3]/32);y++)keys.push(x+':'+y);
      return keys;
    };
    const overlaps=(a,b)=>a[0]<b[2]&&a[2]>b[0]&&a[1]<b[3]&&a[3]>b[1];
    let count=0;
    for(const p of places) {
      if(zoom<p.min)continue;
      let dx=p.x*factor-x0;dx-=Math.round(dx/world)*world;
      const x=(width/2+dx)*ratio,y=(height/2+p.y*factor-y0)*ratio;
      if(x < -8 || x>w+8 || y<8 || y>h-12)continue;
      const name=english?p.en:p.uk;
      if(!name)continue;
      // Conservative estimates keep labels separated at every device scale.
      const textWidth=Math.min(190,Array.from(name).length*6.9+6);
      const box=[x+5,y-8,x+5+textWidth,y+9];
      if(box[2]>w || box[0]<0)continue;
      const keys=cells(box);
      if(keys.some(k=>(occupied.get(k)||[]).some(b=>overlaps(box,b))))continue;
      for(const k of keys){if(!occupied.has(k))occupied.set(k,[]);occupied.get(k).push(box);}
      const label=document.createElement('span');label.className='place-label';
      label.textContent=name;label.style.left=(x+5)+'px';label.style.top=y+'px';
      layer.append(label);
      if(++count>=200)break;
    }
    root.append(layer);
  }
  window.sarvexPlaceLabels={
    remove(root){views.delete(root);},
    render(root,center,zoom,width,height,ratio=1,enabled=true) {
      if(!root)return;
      if(root.id==='result-place-labels')root.hidden=!enabled;
      views.set(root,{center:[...center],zoom,width,height,ratio,enabled});
      if(enabled){if(!places.length)load();queueMicrotask(()=>credit(root));}
      schedule();
    }
  };
  new MutationObserver(schedule).observe(document.documentElement,{attributes:true,attributeFilter:['lang']});
})();

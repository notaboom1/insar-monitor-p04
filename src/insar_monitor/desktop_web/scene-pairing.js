'use strict';
(() => {
  const id=scene=>scene?.granule_id||scene?.parent_slc_id;
  const channels=scene=>[...(scene?.polarizations||(scene?.polarization?[scene.polarization]:[]))]
    .map(x=>String(x).toUpperCase()).sort().join('+');
  const options=value=>typeof value==='boolean'?{date:value,spatial:false}:
    {date:Boolean(value?.date),spatial:Boolean(value?.spatial)};

  // Measure footprint overlap in a local longitude/latitude projection.
  // Integrating vertical sections also handles concave polygons and holes.
  function geometry(geo,anchor,scale){
    const polys=geo?.type==='Polygon'?[geo.coordinates]:geo?.type==='MultiPolygon'?geo.coordinates:null;
    if(!Array.isArray(polys)||!polys.length)return null;
    const polygons=[],edges=[],xs=[];
    let minX=Infinity,maxX=-Infinity,minY=Infinity,maxY=-Infinity;
    for(const polygon of polys){
      if(!Array.isArray(polygon)||!polygon.length)return null;
      const rings=[];
      for(const ring of polygon){
        if(!Array.isArray(ring)||ring.length<3)return null;
        const points=[];
        for(const p of ring){
          if(!Array.isArray(p)||!Number.isFinite(p[0])||!Number.isFinite(p[1])||
             Math.abs(p[0])>180||Math.abs(p[1])>90)return null;
          let lon=p[0];while(lon-anchor>180)lon-=360;while(lon-anchor< -180)lon+=360;
          points.push([(lon-anchor)*scale,p[1]]);
        }
        const ringEdges=[];
        for(let i=0;i<points.length;i++){
          const a=points[i],b=points[(i+1)%points.length];
          if(a[0]===b[0]&&a[1]===b[1])continue;
          ringEdges.push([a,b]);edges.push([a,b]);xs.push(a[0]);
          minX=Math.min(minX,a[0]);maxX=Math.max(maxX,a[0]);
          minY=Math.min(minY,a[1]);maxY=Math.max(maxY,a[1]);
        }
        if(ringEdges.length<3)return null;
        rings.push(ringEdges);
      }
      polygons.push(rings);
    }
    return {polygons,edges,xs,minX,maxX,minY,maxY};
  }
  function intervals(shape,x){
    const spans=[];
    for(const polygon of shape.polygons){
      const ys=[];
      for(const ring of polygon)for(const [a,b] of ring){
        if(x>=Math.min(a[0],b[0])&&x<Math.max(a[0],b[0]))
          ys.push(a[1]+(x-a[0])*(b[1]-a[1])/(b[0]-a[0]));
      }
      ys.sort((a,b)=>a-b);
      for(let i=0;i+1<ys.length;i+=2)spans.push([ys[i],ys[i+1]]);
    }
    spans.sort((a,b)=>a[0]-b[0]);
    const merged=[];
    for(const span of spans){
      const last=merged[merged.length-1];
      if(last&&span[0]<=last[1])last[1]=Math.max(last[1],span[1]);else merged.push(span);
    }
    return merged;
  }
  const cross=(a,b)=>a[0]*b[1]-a[1]*b[0];
  const sub=(a,b)=>[a[0]-b[0],a[1]-b[1]];
  function crossingX(first,second){
    const [a,b]=first,[c,d]=second,r=sub(b,a),s=sub(d,c),den=cross(r,s);
    if(Math.abs(den)<1e-15)return null;
    const t=cross(sub(c,a),s)/den,u=cross(sub(c,a),r)/den;
    return t>0&&t<1&&u>0&&u<1?a[0]+t*r[0]:null;
  }
  function area(a,b=null){
    const xs=[...a.xs,...(b?b.xs:[])];
    if(b)for(const e of a.edges)for(const f of b.edges){
      const x=crossingX(e,f);if(x!==null)xs.push(x);
    }
    xs.sort((u,v)=>u-v);
    let total=0;
    for(let i=1;i<xs.length;i++){
      const width=xs[i]-xs[i-1];if(width<=0)continue;
      const x=(xs[i]+xs[i-1])/2,one=intervals(a,x);
      if(!b){total+=width*one.reduce((sum,s)=>sum+s[1]-s[0],0);continue;}
      const two=intervals(b,x);let j=0,k=0,length=0;
      while(j<one.length&&k<two.length){
        length+=Math.max(0,Math.min(one[j][1],two[k][1])-Math.max(one[j][0],two[k][0]));
        if(one[j][1]<two[k][1])j++;else k++;
      }
      total+=width*length;
    }
    return total;
  }
  function spatialSource(footprint){
    const first=footprint?.type==='Polygon'?footprint.coordinates?.[0]?.[0]:
      footprint?.type==='MultiPolygon'?footprint.coordinates?.[0]?.[0]?.[0]:null;
    if(!Array.isArray(first)||!Number.isFinite(first[0])||!Number.isFinite(first[1]))return null;
    const anchor=first[0],scale=Math.max(1e-6,Math.cos(first[1]*Math.PI/180));
    const shape=geometry(footprint,anchor,scale);
    if(!shape)return null;
    const size=area(shape);return size>1e-14?{shape,size,anchor,scale}:null;
  }
  function overlap(source,footprint){
    const other=geometry(footprint,source.anchor,source.scale),a=source.shape;
    if(!other||other.maxX<=a.minX||other.minX>=a.maxX||other.maxY<=a.minY||other.minY>=a.maxY)return 0;
    return Math.min(1,Math.max(0,area(a,other)/source.size));
  }
  function choose(source,scenes,settings={date:true}){
    const opt=options(settings);
    if(!source||!['ASCENDING','DESCENDING'].includes(source.direction)||(!opt.date&&!opt.spatial))return null;
    const time=Date.parse(source.acquired_at),pol=channels(source);
    if(!pol||(opt.date&&!Number.isFinite(time)))return null;
    const spatial=opt.spatial?spatialSource(source.footprint):null;
    if(opt.spatial&&!spatial)return null;
    const candidates=[];
    for(const scene of scenes){
      if(id(scene)===id(source)||scene.direction===source.direction||
         !['ASCENDING','DESCENDING'].includes(scene.direction)||channels(scene)!==pol)continue;
      const date=Date.parse(scene.acquired_at),delta=Number.isFinite(date)&&Number.isFinite(time)?Math.abs(date-time):Infinity;
      if(opt.date&&!Number.isFinite(delta))continue;
      const fraction=opt.spatial?overlap(spatial,scene.footprint):null;
      if(opt.spatial&&fraction<=1e-9)continue;
      candidates.push({scene,delta,fraction});
    }
    if(!candidates.length)return null;
    const byId=(a,b)=>String(id(a.scene)).localeCompare(String(id(b.scene)));
    if(opt.date&&opt.spatial){
      // Equal weight for date and overlap ranks among intersecting candidates.
      const dates=[...new Set(candidates.map(c=>c.delta))].sort((a,b)=>a-b);
      const fractions=[...new Set(candidates.map(c=>Math.round(c.fraction*1e6)))].sort((a,b)=>b-a);
      const dr=new Map(dates.map((v,i)=>[v,i/Math.max(1,dates.length-1)]));
      const sr=new Map(fractions.map((v,i)=>[v,i/Math.max(1,fractions.length-1)]));
      for(const c of candidates){
        const d=dr.get(c.delta),s=sr.get(Math.round(c.fraction*1e6));
        c.rank=d+s;c.worstRank=Math.max(d,s);
      }
      candidates.sort((a,b)=>a.rank-b.rank||a.worstRank-b.worstRank||
        b.fraction-a.fraction||a.delta-b.delta||byId(a,b));
    }else if(opt.spatial)candidates.sort((a,b)=>b.fraction-a.fraction||a.delta-b.delta||byId(a,b));
    else candidates.sort((a,b)=>a.delta-b.delta||
      (b.scene.target_coverage_fraction||0)-(a.scene.target_coverage_fraction||0)||byId(a,b));
    const best=candidates[0];
    return {source,mate:best.scene,deltaMs:best.delta,overlapFraction:best.fraction};
  }
  const nearest=(source,scenes,settings={date:true})=>choose(source,scenes,settings)?.mate||null;
  class PairSelection {
    constructor(){this.ids=new Set();this.links=new Map();this.automatic=new Set();}
    set(ids){
      const next=new Set(ids);
      if(next.size===this.ids.size&&[...next].every(x=>this.ids.has(x)))return;
      this.ids=next;this.links.clear();this.automatic.clear();
    }
    toggle(key,checked,scenes,settings,limit=Infinity){
      if(!checked){
        this.ids.delete(key);this.automatic.delete(key);
        const mate=this.links.get(key);this.links.delete(key);
        for(const [source,target] of this.links)if(target===key)this.links.delete(source);
        if(mate&&this.automatic.has(mate)&&![...this.links.values()].includes(mate)){
          this.ids.delete(mate);this.automatic.delete(mate);
        }
        return null;
      }
      if(!this.ids.has(key)&&this.ids.size>=limit)return null;
      this.ids.add(key);
      const opt=options(settings);if(!opt.date&&!opt.spatial)return null;
      const source=scenes.find(s=>id(s)===key),match=choose(source,scenes,opt);
      if(!match)return {source,missing:true,spatial:opt.spatial};
      const mateId=id(match.mate);
      if(!this.ids.has(mateId)&&this.ids.size>=limit)return {source,limited:true};
      if(!this.ids.has(mateId)){this.ids.add(mateId);this.automatic.add(mateId);}
      this.links.set(key,mateId);
      return match;
    }
    reapply(scenes,settings,limit=Infinity){
      const manual=[...this.ids].filter(key=>!this.automatic.has(key));
      this.ids=new Set(manual);this.links.clear();this.automatic.clear();
      let result=null;
      for(const key of manual){const match=this.toggle(key,true,scenes,settings,limit);if(match)result=match;}
      return result;
    }
  }
  window.sarvexScenePairing={id,nearest,choose,PairSelection};
  window.sarvexPairMessage=result=>{
    const tr=(uk,en)=>window.sarvexT?.(uk,en)??uk;
    if(!result)return '';
    if(result.missing)return result.spatial?
      tr('Знімка протилежного напрямку з відповідною поляризацією та перетином не знайдено.',
         'No overlapping opposite-direction scene with matching polarization was found.'):
      tr('Знімка протилежного напрямку з такою поляризацією не знайдено.',
         'No opposite-direction scene with matching polarization was found.');
    if(result.limited)return tr('Досягнуто ліміту вибраних знімків.','Selection limit reached.');
    const parts=[tr('Автопара','Auto-pair'),result.mate.direction,
      window.sarvexFormatSceneDate?.(result.mate.acquired_at)||result.mate.acquired_at||'—'];
    if(Number.isFinite(result.deltaMs))parts.push('Δ '+(result.deltaMs/86400000).toLocaleString(document.documentElement.lang,
      {maximumFractionDigits:2})+' '+tr('дн.','days'));
    if(Number.isFinite(result.overlapFraction))parts.push(tr('Перетин','Overlap')+' '+
      (100*result.overlapFraction).toLocaleString(document.documentElement.lang,{maximumFractionDigits:1})+'%');
    return parts.join(' · ');
  };
})();

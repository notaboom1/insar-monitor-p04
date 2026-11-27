// Offline deterministic execution of the actual app.js with a minimal test-only DOM.
// No browser, HTTP requests, Sentinel data or production UI fallback.
const fs = require('fs');
const vm = require('vm');
const path = require('path');
const root = process.argv[2];
const output = process.argv[3];
if (!root || !output) throw new Error('Usage: node reproduce_ui_race.cjs REPO OUTPUT.json');
class Element {
  constructor(){this.listeners={}; this.value=''; this.disabled=false; this.hidden=false; this.textContent=''; this.classList={toggle(){}};}
  addEventListener(name, fn){this.listeners[name]=fn;}
  append(){} replaceChildren(){} setAttribute(){} click(){}
}
const elements={};const get=id=>elements[id]??(elements[id]=new Element());
get('aoi').value=JSON.stringify({type:'Polygon',coordinates:[[[0,0],[1,0],[1,1],[0,1],[0,0]]]});
get('start').value='2021-01-01';get('end').value='2021-01-31';get('polarization').value='VV';get('direction').value='BOTH';get('buffer').value='0';
const pending=[];
const context=vm.createContext({
 document:{getElementById:get,createElement:()=>new Element(),createElementNS:()=>new Element()},
 fetch:(url,options)=>new Promise(resolve=>pending.push({url,options,resolve})),
 setTimeout, Blob, URL, console
});
const source=fs.readFileSync(path.join(root,'src/insar_monitor/web/app.js'),'utf8');
vm.runInContext(source,context);
const result=id=>({id,products:[],stacks:[],selected_stacks:{ASCENDING:'test'},selection_status:'TEST_ONLY',missing_directions:[],warnings:[],rejected:[],provenance:{test_only:true}});
const answer=(request,body)=>request.resolve({ok:true,json:async()=>body});
(async()=>{
 const a=get('search-form').listeners.submit({preventDefault(){}});answer(pending.shift(),result('SEARCH_A'));await a;
 const subset=get('subset').listeners.click();const oldRequest=pending.shift();
 const b=get('search-form').listeners.submit({preventDefault(){}});answer(pending.shift(),result('SEARCH_B'));await b;
 answer(oldRequest,{for_search:'SEARCH_A',subset_status:'PREPARED_METADATA_ONLY',test_only:true});await subset;
 const observed=vm.runInContext('({current_search:discovery.id,current_plan_for:subsetPlan&&subsetPlan.for_search})',context);
 const report={id:'R18_UI_STALE_SUBSET',scope:'OFFLINE_NODE_VM_MINIMAL_TEST_DOM_NOT_BROWSER_VALIDATION',stale_response_rejected:observed.current_search==='SEARCH_B'&&observed.current_plan_for===null,observed,subset_panel_visible:!get('subset-result').hidden};
 fs.writeFileSync(output,JSON.stringify(report,null,2)+'\n');console.log(JSON.stringify(report));
})().catch(error=>{console.error(error);process.exitCode=1});

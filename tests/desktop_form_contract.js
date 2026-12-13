'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(process.argv[2],'utf8');
const line=prefix=>{const value=source.split(/\r?\n/).find(item=>item.startsWith(prefix));assert.ok(value,`missing application function: ${prefix}`);return value;};
const fields=new Map();
const field=id=>{if(!fields.has(id))fields.set(id,{value:'',checked:false,hidden:false,dataset:{},scrollIntoView(){}});return fields.get(id);};
Object.assign(field('kind'),{value:'safe_sbas'});
Object.assign(field('timeout'),{value:'60'});
Object.assign(field('asf-stack-engine'),{value:'safe_sbas'});
Object.assign(field('swath'),{value:'IW2'});
Object.assign(field('safe-polarization'),{value:'VV'});
Object.assign(field('coregistration'),{value:'geometry'});
Object.assign(field('bursts'),{value:'{}'});
Object.assign(field('ps-mode'),{value:'standard'});
let report=null;
const state={acquisitions:[{safe:'/old/stack.SAFE'}],jobs:[{id:'job-1',label:'synthetic handoff'}]};
const context={console,$:field,state,api:async()=>report,renderAcquisitions(){},message(){},refreshValidationPlan(){},window:{sarvexProjectConfigurationChanged(){}}};
vm.createContext(context);
const buildStart=source.indexOf('function buildSpec(){');
const buildEnd=source.indexOf('function updateKind(){',buildStart);
assert.ok(buildStart>=0&&buildEnd>buildStart,'buildSpec and updateKind are present');
vm.runInContext(line('function validateEsdResidualTolerance(')+'\n'+source.slice(buildStart,buildEnd)+'\n'+line('function updateKind(){')+'\n'+line('async function loadAsfStackIntoSafeForm('),context);
async function main(){
  for(const [subswath,polarization] of [['IW1','VH'],['IW2','VV'],['IW3','HH']]){
    report={status:'MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED',subswath,polarization,epochs:[
      {epoch_index:0,acquired_at:'2020-01-01T00:00:00Z',safe_path:`/${subswath}-${polarization}-a.SAFE`},
      {epoch_index:1,acquired_at:'2020-01-13T00:00:00Z',safe_path:`/${subswath}-${polarization}-b.SAFE`}
    ]};
    state.acquisitions=[{safe:'/old/previous-stack.SAFE'}];
    await context.loadAsfStackIntoSafeForm('job-1');
    const spec=JSON.parse(JSON.stringify(context.buildSpec()));
    assert.equal(spec.pair_config.swath,subswath);
    assert.equal(spec.pair_config.polarization,polarization);
    assert.deepEqual(spec.acquisitions.map(item=>item.safe),report.epochs.map(item=>item.safe_path));
    assert.ok(!spec.acquisitions.some(item=>item.safe==='/old/previous-stack.SAFE'));
  }
  const prior={pairs:[{half_width_pixels:0.01}]};
  field('coregistration').value='esd';
  field('esd-prior').value=JSON.stringify(prior);
  field('esd-residual-tolerance').value='';
  assert.throws(()=>context.buildSpec(),/positive ESD residual tolerance/);
  field('esd-residual-tolerance').value='0.01';
  assert.throws(()=>context.buildSpec(),/strictly smaller/);
  field('esd-residual-tolerance').value='0.009';
  const spec=JSON.parse(JSON.stringify(context.buildSpec()));
  assert.equal(spec.pair_config.esd_residual_tolerance_pixels,0.009);
  assert.deepEqual(spec.pair_config.esd_prior,prior);
  field('coregistration').value='geometry';
  field('esd-residual-tolerance').value='';
  assert.equal(context.buildSpec().pair_config.esd_residual_tolerance_pixels,undefined);
  process.stdout.write('desktop form contracts passed: ASF swath/polarization handoff and ESD tolerance\n');
}
main().catch(error=>{console.error(error.stack||error);process.exitCode=1;});

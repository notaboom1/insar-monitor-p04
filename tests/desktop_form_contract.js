'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync(process.argv[2],'utf8');
const line=prefix=>{const value=source.split(/\r?\n/).find(item=>item.startsWith(prefix));assert.ok(value,`missing application function: ${prefix}`);return value;};
const fields=new Map();
const field=id=>{if(!fields.has(id))fields.set(id,{value:'',checked:false,hidden:false,disabled:false,dataset:{},options:[],children:[],scrollIntoView(){},append(...children){this.children.push(...children);},replaceChildren(...children){this.options=children;this.children=children;if(children.length&&!children.some(option=>option.value===this.value))this.value=children[0].value??'';}});return fields.get(id);};
Object.assign(field('kind'),{value:'safe_sbas'});
Object.assign(field('timeout'),{value:'60'});
Object.assign(field('asf-stack-engine'),{value:'safe_sbas'});
Object.assign(field('swath'),{value:'IW2'});
Object.assign(field('safe-polarization'),{value:'VV'});
Object.assign(field('coregistration'),{value:'geometry'});
Object.assign(field('bursts'),{value:'{}'});
Object.assign(field('ps-mode'),{value:'standard'});
let report=null;
let guidance=null;
const state={acquisitions:[{safe:'/old/stack.SAFE'}],jobs:[{id:'job-1',label:'synthetic handoff'}],decisionTouched:new Set()};
const document={createElement:tag=>({tag,className:'',textContent:'',value:'',disabled:false,children:[],append(...children){this.children.push(...children);}})};
const context={console,$:field,state,api:async path=>path.includes('/guidance')?guidance:report,renderAcquisitions(){},message(){},refreshValidationPlan(){},document,element:(tag,text)=>({tag,textContent:text,value:'',disabled:false}),appText:(uk)=>uk,format:value=>String(value),GUIDANCE_POLICY_VERSION:'sarvex-user-guidance/1.0.0',window:{sarvexProjectConfigurationChanged(){},sarvexGetDisplayMode:()=> 'user'}};
vm.createContext(context);
const buildStart=source.indexOf('function buildSpec(){');
const buildEnd=source.indexOf('function updateKind(){',buildStart);
assert.ok(buildStart>=0&&buildEnd>buildStart,'buildSpec and updateKind are present');
const loadStart=source.indexOf('async function loadAsfStackIntoSafeForm(');
const loadEnd=source.indexOf('\nfunction renderJobs()',loadStart);
assert.ok(loadStart>=0&&loadEnd>loadStart,'SAFE stack handoff function is present');
vm.runInContext(line('function validateEsdResidualTolerance(')+'\n'+source.slice(buildStart,buildEnd)+'\n'+line('function updateKind(){')+'\n'+source.slice(loadStart,loadEnd),context);
const safeGuidanceStart=source.indexOf('function applySafeGuidanceRecommendation(');
const safeGuidanceEnd=source.indexOf('function clearPreparedGuidance()',safeGuidanceStart);
assert.ok(safeGuidanceStart>=0&&safeGuidanceEnd>safeGuidanceStart,'SAFE guidance form functions are present');
vm.runInContext(source.slice(safeGuidanceStart,safeGuidanceEnd),context);
const decisionsStart=source.indexOf('function parameterValue(');
const decisionsEnd=source.indexOf('function exactPointId(',decisionsStart);
assert.ok(decisionsStart>=0&&decisionsEnd>decisionsStart,'decision provenance and project snapshot functions are present');
vm.runInContext(source.slice(decisionsStart,decisionsEnd),context);
const burstStart=source.indexOf('function asfBurstSelectionKey(){');
const burstEnd=source.indexOf('function asfStackSearchSignature(){',burstStart);
assert.ok(burstStart>=0&&burstEnd>burstStart,'ASF single-burst selection functions are present');
vm.runInContext(source.slice(burstStart,burstEnd),context);
async function main(){
  state.safeGuidance={policy_version:'sarvex-user-guidance/1.0.0',recommendations:[
    {id:'first_stack_epoch_datum',parameter:'reference_date',value:'20200101',basis_code:'FIRST_STACK_EPOCH_TEMPORAL_DATUM'}
  ]};
  state.safeGuidanceApplied={first_stack_epoch_datum:{value:'20200101',basis_code:'FIRST_STACK_EPOCH_TEMPORAL_DATUM'}};
  const accepted=context.window.sarvexCollectDecisionProvenance({reference_date:'20200101'});
  assert.equal(accepted.schema_version,'sarvex-parameter-decisions/2');
  assert.equal(accepted.policy_version,'sarvex-user-guidance/1.0.0');
  assert.equal(accepted.entries[0].source,'accepted_recommendation');
  state.decisionTouched=new Set(['reference_date']);
  const overridden=context.window.sarvexCollectDecisionProvenance({reference_date:'20200113'});
  assert.equal(overridden.entries[0].source,'manual_override');
  state.decisionTouched=new Set();
  const snapshot=context.window.sarvexGetDecisionSnapshot();
  assert.equal(snapshot.safe_guidance.policy_version,'sarvex-user-guidance/1.0.0');
  for(const [subswath,polarization] of [['IW1','VH'],['IW2','VV'],['IW3','HH']]){
    report={status:'MULTIBURST_STACK_ASSEMBLED_STRUCTURALLY_VALIDATED',epoch_count:2,subswath,polarization,epochs:[
      {epoch_index:0,acquisition_id:'20200101T000000',acquired_at:'2020-01-01T00:00:00Z',safe_path:`/${subswath}-${polarization}-a.SAFE`},
      {epoch_index:1,acquisition_id:'20200113T000000',acquired_at:'2020-01-13T00:00:00Z',safe_path:`/${subswath}-${polarization}-b.SAFE`}
    ]};
    guidance={policy_version:'sarvex-user-guidance/1.0.0',analysis_scope:'verified_asf_stack_report_metadata_only',
      facts:{method:'safe_sbas'},recommendations:[
        {id:'stack_subswath',parameter:'swath',value:subswath,basis_code:'EXACT_VERIFIED_STACK_SUBSWATH',evidence:{subswath},auto_apply:true},
        {id:'stack_polarization',parameter:'polarization',value:polarization,basis_code:'EXACT_VERIFIED_STACK_POLARIZATION',evidence:{polarization},auto_apply:true},
        {id:'first_stack_epoch_datum',parameter:'reference_date',value:'20200101',basis_code:'FIRST_STACK_EPOCH_TEMPORAL_DATUM',evidence:{},auto_apply:false}
      ],manual_decisions:[],blocking_issues:[]};
    state.acquisitions=[{safe:'/old/previous-stack.SAFE'}];
    await context.loadAsfStackIntoSafeForm('job-1',{method:'safe_sbas'});
    field('coregistration').value='geometry';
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
  const preparedPlan={stacks:[{epochs:[
    {acquisition_id:'epoch-a',acquired_at:'2020-01-01T00:00:00Z',complete_burst_set:true,missing_full_burst_ids:[],granule_ids:['g-a','g-b']},
    {acquisition_id:'epoch-incomplete',complete_burst_set:false,missing_full_burst_ids:['burst-c'],granule_ids:['g-c']},
    {acquisition_id:'epoch-b',acquired_at:'2020-01-25T00:00:00Z',complete_burst_set:true,missing_full_burst_ids:[],granule_ids:['g-d']}
  ]}],burst_products:[
    {granule_id:'g-a',full_burst_id:'IW2-001'},{granule_id:'g-b',full_burst_id:'IW2-002'},
    {granule_id:'g-c',full_burst_id:'IW2-003'},{granule_id:'g-d',full_burst_id:'IW2-004'}
  ]};
  field('asf-stack-plan').value=JSON.stringify(preparedPlan);
  field('asf-stack-index').value='0';
  field('asf-burst-epoch').value='';
  field('asf-burst-index').value='';
  field('asf-burst-confirm').checked=false;
  context.updateAsfBurstOptions();
  assert.deepEqual(Array.from(field('asf-burst-epoch').options,option=>option.value),['0','2']);
  assert.equal(field('asf-burst-epoch').disabled,false);
  assert.equal(field('asf-burst-index').options[0].textContent,'IW2-001 · g-a');
  assert.deepEqual(JSON.parse(JSON.stringify(context.asfBurstPayload())),
    {plan:preparedPlan,stack_index:0,epoch_index:0,burst_index:0});
  const selection=context.asfBurstSelectionKey();
  state.asfBurstPreview={selection};
  field('asf-burst-confirm').checked=true;
  context.updateAsfBurstSubmit();
  assert.equal(field('asf-burst-submit').disabled,false);
  field('asf-burst-index').value='1';
  context.updateAsfBurstSubmit();
  assert.equal(field('asf-burst-confirm').disabled,true);
  assert.equal(field('asf-burst-confirm').checked,false);
  assert.equal(field('asf-burst-submit').disabled,true);
  field('asf-burst-epoch').value='2';
  context.updateAsfBurstOptions();
  assert.equal(field('asf-burst-epoch').value,'2');
  assert.deepEqual(Array.from(field('asf-burst-index').options,option=>option.value),['0']);
  assert.equal(state.asfBurstPreview,null);
  field('asf-stack-plan').value=JSON.stringify({stacks:[{epochs:[
    {complete_burst_set:false,missing_full_burst_ids:['burst-x'],granule_ids:['g-x']}
  ]}]});
  context.updateAsfBurstOptions();
  assert.equal(field('asf-burst-epoch').disabled,true);
  assert.equal(field('asf-burst-preflight').disabled,true);
  process.stdout.write('desktop form contracts passed: ASF handoff, ESD tolerance, and single-burst selection invalidation\n');
}
main().catch(error=>{console.error(error.stack||error);process.exitCode=1;});

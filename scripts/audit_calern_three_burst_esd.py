"""Audit real three-burst mixed-provider assembly and both ESD overlaps."""
from pathlib import Path
import json,sys
import numpy as np
REPO=Path(__file__).resolve().parents[1];sys.path.insert(0,str(REPO/'src'))
from insar_monitor.transfer import file_sha256 as digest
from insar_monitor.snap_diagnostics import inspect_snap_esd
from insar_monitor.esd_block_diagnostics import summarize_esd_blocks

def read(p):return json.loads(p.read_text(encoding='utf-8'))

def main():
    assembly=read(REPO/'work/cb314/execution.json');esd=read(REPO/'work/ce314/execution.json')
    direct_root=REPO/'work/cd314';execution=read(direct_root/'execution.json');direct=read(direct_root/'direct-block-diagnostics.json')
    assert assembly['status']=='TWO_THREE_BURST_SAFES_ASSEMBLED_AND_SOURCE_SAMPLES_EXACT'
    assert esd['status']=='NATIVE_CALERN_THREE_BURST_ESD_CONTROL_COMPLETED_NOT_SCIENTIFICALLY_ACCEPTED'
    assert execution['status']=='DIRECT_NATIVE_BLOCK_DIAGNOSTIC_COMPLETED_NOT_ACCEPTED'
    assert digest(direct_root/'direct-block-diagnostics.json')==execution['diagnostic_sha256']
    for p,h in direct['evidence_sha256'].items():assert digest(Path(p))==h
    for p,h in direct['native_module_sha256'].items():assert digest(Path(p))==h
    for p,h in esd['input_sha256'].items():assert digest(Path(p))==h
    assert digest(REPO/'work/ce314/esd.xml')==esd['graph_sha256']
    assert digest(REPO/'work/ce314/esd-stack.dim')==esd['output_dimap_sha256']
    assert digest(direct_root/'executed-script.py')==execution['script_sha256']
    previous_execution=read(REPO/'work/ce14/execution.json')
    assert esd['esd_parameters']==previous_execution['esd_parameters']
    assert esd['parameters']==previous_execution['parameters']
    lineage=read(REPO/'work/cb314/source-lineage-check.json')
    assert len(lineage['sources'])==6
    for source in lineage['sources']:
        assert digest(Path(source['archive']))==source['archive_sha256']
        assert digest(Path(source['tiff']))==source['tiff_sha256']
    counts=[]
    for epoch,read_step in zip(assembly['epochs'],esd['steps']):
        eq=epoch['sample_equality'];assert eq['mismatching_complex_samples']==read_step['mismatching_samples']==0
        assert eq['complex_samples_compared']==read_step['exact_source_samples_compared']==98_544_432
        for p,h in eq['input_sha256'].items():assert digest(Path(p))==h
        counts.append(dict(date=epoch['date'],providers=epoch['providers'],source_samples=eq['complex_samples_compared'],assembly_mismatches=0,snap_read_mismatches=0))
    old=read(REPO/'work/cd14a/direct-block-diagnostics.json');methods={}
    for estimator,method in direct['methods'].items():
        actual=dict(method['native_parameters']);expected=dict(esd['esd_parameters'])
        assert actual.pop('doNotWriteTargetBands')=='true' and expected.pop('doNotWriteTargetBands')=='false'
        expected['esdEstimator']=estimator
        assert actual==expected
        imported=inspect_snap_esd(direct_root/estimator/'native-metadata.dim');assert len(imported['pairs'])==1
        sections=imported['pairs'][0]['sections'];records=sections['Azimuth_Shift_Per_Block']['IW1']
        assert records==method['blocks']
        assert {(v['overlapIndex'],v['blockIndex']) for v in records}=={(j,k) for j in range(2) for k in range(10)}
        assert summarize_esd_blocks(records)==method['summary']
        rows=[]
        for j in range(2):
            subset=[v for v in records if v['overlapIndex']==j];summary=summarize_esd_blocks(subset)
            assert summary==method['per_overlap_summaries'][str(j)]
            native=next(v for v in sections['Azimuth_Shift_Per_Overlap']['IW1'] if v['overlapIndex']==j)
            delete=summary['leave_one_block_out_mean_range_pixels']
            rows.append(dict(overlap_index=j,burst_pair=[187127+j,187128+j],second_epoch_providers=['CDSE','CDSE'] if j==0 else ['CDSE','ASF'],native_overlap_block_sign_shift_pixels=native['azimuthShift'],
                equivalent_correction_sign_pixels=-native['azimuthShift'],positive_weight_blocks=summary['positive_weight_blocks'],zero_weight_blocks=summary['zero_weight_blocks'],
                weighted_block_mean_pixels=summary['weighted_block_mean_pixels'],weighted_rms_spread_pixels=summary['weighted_block_rms_spread_pixels'],
                leave_one_block_out_correction_range_pixels=None if delete is None else [-delete[1],-delete[0]],native_search_boundary_pixels=native.get('searchBoundary')))
        first_prior=old['methods'][estimator]['native_overall_azimuth_shift_pixels']
        methods[estimator]=dict(global_correction_pixels=method['native_json_shift_pixels'],
            native_range_per_burst=sorted(sections['Range_Shift_Per_Burst']['IW1'],key=lambda v:v['burstIndex']),
            correction_difference_between_overlaps_pixels=rows[1]['equivalent_correction_sign_pixels']-rows[0]['equivalent_correction_sign_pixels'],
            first_overlap_minus_prior_two_burst_correction_pixels=rows[0]['equivalent_correction_sign_pixels']-first_prior,
            overlaps=rows,pooled_block_weight_summary=method['summary'])
    direct_periodogram=methods['Periodogram']['global_correction_pixels'];raster_periodogram=esd['native_shift_files']['azimuth']['value_pixels']
    assert np.isclose(direct_periodogram,raster_periodogram,atol=1e-10,rtol=0)
    amplitude=read(REPO/'work/ca314/amplitude-by-burst.json')
    for p,h in amplitude['input_sha256'].items():assert digest(Path(p))==h
    result=dict(status='THREE_BURST_MIXED_PROVIDER_NATIVE_ESD_PROVENANCE_AND_OVERLAP_DIAGNOSTICS_VERIFIED',scientific_readiness='NOT_VALIDATED',network_requests=0,
        samples=counts,total_complex_source_samples=sum(c['source_samples'] for c in counts),methods=methods,
        direct_minus_raster_native_azimuth_pixels=direct_periodogram-raster_periodogram,native_range_correction_pixels=esd['native_shift_files']['range']['value_pixels'],
        evidence_sha256={str(p):digest(p) for p in (REPO/'work/cb314/execution.json',REPO/'work/cb314/sample-equality.json',REPO/'work/ce314/execution.json',direct_root/'execution.json',direct_root/'direct-block-diagnostics.json',Path(__file__))},
        limitations=['Two native estimators and both overlaps share source data/geometry/processing; they are not independent physical phase truth.',
        'Overlap disagreement and deletion sensitivity are internal consistency diagnostics, not an independently measured residual or confidence interval.',
        'Native search boundaries, coherence and correlation settings are diagnostic processor parameters, not scientific acceptance thresholds.',
        'Same-burst exact provider comparison previously covered 187128 only; 187129 has no CDSE twin here. This is an operational mixed-provider control, not general provider phase acceptance.',
        'Single two-date IW1 crop, no unwrapping, displacement or Kyiv/full-AOI scientific acceptance.'])
    result['amplitude_by_burst_summaries']=amplitude['summaries']
    result['evidence_sha256'][str(REPO/'work/ca314/amplitude-by-burst.json')]=digest(REPO/'work/ca314/amplitude-by-burst.json')
    result['limitations'].append('Native third-burst range shift is zero with no independent confidence flag here; zero alone establishes neither successful registration nor failure.')
    (REPO/'work/ce314/three-burst-audit.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:result[k] for k in ('status','total_complex_source_samples','direct_minus_raster_native_azimuth_pixels','native_range_correction_pixels')}))
    print(json.dumps(methods))

if __name__=='__main__':main()

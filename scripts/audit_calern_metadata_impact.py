"""Verify metadata intervention and trace retained diagnostic dependencies."""
from pathlib import Path
import json,sys
import xml.etree.ElementTree as ET
import numpy as np
REPO=Path(__file__).resolve().parents[1];BASE=REPO/'work/paris-validation/calern-metadata-search'
sys.path.insert(0,str(REPO/'src'))
from insar_monitor.diagnostic_helpers import load_tracked_helper
from insar_monitor.sample_equality import _envi

def main():
    global m
    m=load_tracked_helper(REPO, "scripts/helpers/run_calern_tops_deramp.py")
    root=REPO/'work/cx14';record=json.loads((root/'metadata-isolation.json').read_text())
    assert record['status']=='THREE_CONTROLLED_METADATA_INTERVENTIONS_COMPLETED_NOT_SCIENTIFIC_ACCEPTANCE'
    assert m.digest(REPO/'scripts/isolate_calern_phase_metadata.py')==record['script_sha256']
    for p,h in record['input_sha256'].items():assert m.digest(Path(p))==h
    checks=[];hashes={}
    for variant in record['variants']:
        name=variant['label'];folder=root/name
        assert m.digest(folder/'graph.xml')==variant['graph_sha256']
        staged=next((REPO.parent/'x14'/name).glob('*.SAFE'))
        ann=next((staged/'annotation').glob('*.xml'));tiff=next((staged/'measurement').glob('*.tiff'))
        for p,h in ((staged/'manifest.safe',variant['manifest_sha256']),(ann,variant['annotation_sha256']),(tiff,variant['measurement_sha256'])):assert m.digest(p)==h
        for target,ref in (('original_cdse',REPO/'work/ct14/4/deramped.data'),('original_asf',REPO/'work/cpd14/deramped.data')):
            for band,expected in variant['comparisons'][target].items():
                p=folder/'deramped.data'/(band+'.img');q=ref/(band+'.img')
                a,_=_envi(p,allow_float32=True);b,_=_envi(q,allow_float32=True)
                count=int(np.count_nonzero(a!=b));assert count==expected['exact_mismatches']
                if name=='time_only' and target=='original_cdse':assert count==0
                if name in ('dc_only','both') and target=='original_asf':assert count==0
                hashes[str(p)]=m.digest(p);hashes[str(q)]=m.digest(q)
        checks.append(name)
    esd=json.loads((REPO/'work/ce14/execution.json').read_text());assembly=json.loads((REPO/'work/cb14/execution.json').read_text());phase=json.loads((REPO/'work/cf14/execution.json').read_text())
    for p,h in esd['input_sha256'].items():assert m.digest(Path(p))==h
    assert m.digest(REPO/'work/ce14/esd.xml')==esd['graph_sha256']
    assert m.digest(REPO/'work/ce14/esd-stack.dim')==esd['output_dimap_sha256']
    assert m.digest(REPO/'work/cf14/ifg.xml')==phase['graph_sha256']
    for p,h in phase['input_sha256'].items():assert m.digest(Path(p))==h
    assert m.digest(REPO/'work/cf14/corrected-ifg.dim')==phase['output_sha256']
    sources=[]
    for epoch in assembly['epochs']:
        safe=Path(epoch['safe']);manifest=safe/'manifest.safe'
        assert str(manifest) in esd['input_sha256']
        annotation=ET.parse(next((safe/'annotation').glob('*.xml'))).getroot()
        sources.append(dict(date=epoch['date'],canonical_safe=str(safe),burst_count=len(annotation.findall('swathTiming/burstList/burst')),
            dc_times=[e.findtext('azimuthTime') for e in annotation.findall('dopplerCentroid/dcEstimateList/dcEstimate')],
            parent_metadata_sha256=epoch['parent_metadata_sha256']))
    before_xml=ET.parse(REPO/'work/cg14/read1.xml')
    before_source=before_xml.findtext("node[@id='Read']/parameters/file")
    assert 'work\\ct14\\4\\' in before_source
    result=dict(status='DC_TABLE_INTERVENTION_CAUSAL_FOR_TESTED_PAIR_AND_DEPENDENCY_TRACE_VERIFIED',scientific_readiness='NOT_VALIDATED',
        checked_variants=checks,network_requests=0,
        finding='Changing acquisition start/stop alone leaves native output exactly CDSE. Changing DC list alone reproduces ASF exactly. Both changes also reproduce ASF. This isolates DC-list composition for this retained burst/native operator.',
        affected=['Direct original single-burst TOPS deramp phase comparisons in ct14/cpd14.','cg14 geometry-only before-control originates from original CDSE SAFE; do not attribute before/after phase differences solely to ESD.'],
        dependency_scope=['ce14 ESD reads canonical cb14 SAFEs assembled from original parent metadata, not ct14 deramped rasters.','cf14 reads ce14 ESD stack.','cr14b after-estimates use amplitudes of ce14; estimator sensitivity/physical independence limits remain.'],
        canonical_esd_sources=sources,before_control_source=before_source,
        limitations=['One burst and installed SNAP diagnostic; no claim about other versions or ISCE2 implementation.','This isolates a metadata representation effect, not physical phase correctness.','Canonical dependency provenance does not independently validate geometry, ESD residual or geodetic accuracy.'],
        evidence_sha256={**hashes,**{str(p):m.digest(p) for p in (root/'metadata-isolation.json',REPO/'scripts/audit_calern_metadata_impact.py',REPO/'work/ce14/execution.json',REPO/'work/cf14/execution.json',REPO/'work/cb14/execution.json')}})
    (root/'impact-audit.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],canonical_esd_sources=sources)))

if __name__=='__main__':main()

"""Audit retained real provider/residual diagnostics and capture metadata boundary."""
from pathlib import Path
from zipfile import ZipFile
import json,sys
import xml.etree.ElementTree as ET
import numpy as np
REPO=Path(__file__).resolve().parents[1];sys.path.insert(0,str(REPO/'scripts'))
import check_calern_residual_registration as r
from insar_monitor.sample_equality import _envi
BASE=REPO/'work/paris-validation/calern-metadata-search'

def semantic(node):
    return [node.tag,(node.text or '').strip(),dict(node.attrib),[semantic(c) for c in node]]

def main():
    raw=json.loads((REPO/'work/cp14/provider-phase-equivalence.json').read_text())
    residual=json.loads((REPO/'work/cr14b/residual-registration.json').read_text())
    canonical=json.loads((REPO/'work/cpc14/canonical-provider-phase.json').read_text())
    assert raw['status']=='EXACT_SAME_BURST_PROVIDER_IQ_AND_PHASE_EQUIVALENCE'
    assert canonical['status']=='CANONICAL_BURST2SAFE_PROVIDER_DERAMP_EXACT_EQUIVALENCE'
    assert r.digest(REPO/'scripts/compare_calern_provider_phase.py')==raw['script_sha256']
    assert r.digest(REPO/'scripts/check_calern_residual_registration.py')==residual['script_sha256']
    for p,digest in residual['input_sha256'].items():assert r.digest(Path(p))==digest
    annotations=[]
    for p in raw['inputs']:
        path=Path(p['archive_path']);assert r.digest(path)==p['archive_sha256']
        with ZipFile(path) as z:annotations.append(ET.fromstring(z.read(p['annotation_member'])))
    tables={}
    for path in ('generalAnnotation/azimuthFmRateList','dopplerCentroid/dcEstimateList','generalAnnotation/orbitList'):
        nodes=[a.find(path) for a in annotations];key='time' if path.endswith('orbitList') else 'azimuthTime'
        rows=[{e.findtext(key):semantic(e) for e in n} for n in nodes]
        common=rows[0].keys()&rows[1].keys()
        tables[path]=dict(cdse_records=len(nodes[0]),asf_records=len(nodes[1]),common_timestamp_records=len(common),
                          differing_common_records=sum(rows[0][k]!=rows[1][k] for k in common),
                          asf_timestamps_subset_of_cdse=set(rows[1])<=set(rows[0]))
    for entry in canonical['providers']:
        label=entry['provider'];folder=REPO/'work/cpc14'/label
        assert r.digest(Path(entry['source_tiff']))==entry['source_tiff_sha256']
        assert r.digest(folder/'deramped.dim')==entry['output_dimap_sha256']
        for band,expected in entry['bands'].items():
            p=folder/'deramped.data'/(band+'.img');assert r.digest(p)==expected['sha256'] and r.digest(p.with_suffix('.hdr'))==expected['header_sha256']
    actual={}
    for name in ('i_IW1_VV','q_IW1_VV','derampDemodPhase'):
        aa,_=_envi(REPO/'work/cpc14/CDSE/deramped.data'/(name+'.img'),allow_float32=True)
        bb,_=_envi(REPO/'work/cpc14/ASF/deramped.data'/(name+'.img'),allow_float32=True)
        assert np.array_equal(aa,bb)
        prior,_=_envi(REPO/'work/ct14/4/deramped.data'/(name+'.img'),allow_float32=True)
        actual[name]=dict(canonical_provider_exact_mismatches=0,canonical_vs_original_cdse_native_mismatches=int(np.count_nonzero(aa!=prior)))
    native_times={}
    for label,path in (('original_cdse',REPO/'work/ct14/4/deramped.dim'),('original_asf',REPO/'work/cpd14/deramped.dim'),('canonical_cdse',REPO/'work/cpc14/CDSE/deramped.dim'),('canonical_asf',REPO/'work/cpc14/ASF/deramped.dim')):
        # Preserve both abstract and nested source values, rather than conflating them.
        native_times[label]=[e.text for e in ET.parse(path).iter('MDATTR') if e.attrib.get('name')=='first_line_time']
    evidence=[REPO/p for p in ('work/cp14/provider-phase-equivalence.json','work/cpd14/provider-deramp.json','work/cpc14/canonical-provider-phase.json','work/cr14b/residual-registration.json','work/cr14b/audit.json',
        'scripts/check_calern_residual_registration.py','scripts/compare_calern_provider_phase.py','scripts/check_calern_provider_deramp.py','scripts/check_calern_canonical_provider_phase.py','scripts/audit_calern_phase_residual_closeout.py')]
    acquisition=BASE/'downloads/asf-calern-phase-2019-08-22-burst-187128/receipt.json';receipt=json.loads(acquisition.read_text());assert receipt['actual_response_body_bytes']==132429604<=160000000
    result=dict(status='BOUNDED_PROVIDER_EQUIVALENCE_AND_RESIDUAL_DIAGNOSTIC_AUDITED_NOT_SCIENTIFICALLY_ACCEPTED',scientific_readiness='NOT_VALIDATED',
        gates=dict(raw_provider_phase='EXACT_FOR_20190822_IW1_VV_187128',canonical_burst2safe_deramp='EXACT_FOR_800_BY_1498_SAME_BURST_CROP',direct_original_safe_native_deramp='FAILED_EQUIVALENCE',independent_phase_accuracy='NOT_VALIDATED',amplitude_residual_estimator='EXECUTED_SPATIAL_AND_WINDOW_SENSITIVITY_RETAINED'),
        metadata_tables=tables,native_first_line_time_fields=native_times,canonical_band_audit=actual,
        acquired_response_bytes=receipt['actual_response_body_bytes'],residual_summaries=residual['summaries'],
        evidence_sha256={str(p):r.digest(p) for p in evidence+[acquisition]},
        limitations=['Exact provider agreement is conditional on this parent/burst and metadata path.','The observed native first-line-time and Doppler-table differences are evidence of context differences; no single-field causal isolation was performed.',
        'Canonical metadata makes the two provider paths identical, but agreement is not proof of physically correct common phase or geodetic accuracy.',
        'Amplitude estimator is independent of ESD fitting/statistic, shares source data and processing; it is not independent physical truth.',
        'The residual spatial/window spread cannot be treated as a confidence interval or ignored in favour of a small median.'])
    (BASE/'calern-phase-residual-closeout-20261014.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],gates=result['gates'],metadata_tables=tables)))

if __name__=='__main__':main()

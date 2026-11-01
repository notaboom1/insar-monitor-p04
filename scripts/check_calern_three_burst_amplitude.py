"""Separate amplitude-only registration estimates on each retained output burst."""
from pathlib import Path
import json,sys
import numpy as np
import check_calern_residual_registration as m
REPO=Path(__file__).resolve().parents[1]

def main():
    sys.addaudithook(m.deny)
    out=REPO/'work/ca314';out.mkdir(exist_ok=False)
    folder=REPO/'work/ce314/esd-stack.data';arrays=[];paths=[]
    for suffix in ('mst_10Aug2019','slv1_22Aug2019'):
        a,p=m.amplitude(folder,suffix);assert a.shape==(4494,800);arrays.append(a);paths+=p
    hashes={str(p):m.digest(p) for p in paths};records=[]
    for burst in range(3):
        for row in (300,1050,1200):
            for col in (150,400,650):
                rr=1498*burst+row;sl=np.s_[rr-64:rr+65,col-64:col+65];a,b=[x[sl] for x in arrays]
                valid=np.isfinite(a)&np.isfinite(b)&(a>0)&(b>0)
                entry=dict(burst_id=187127+burst,local_center_row_col=[row,col],window_pixels=129,valid_pixels=int(valid.sum()),total_pixels=int(valid.size))
                if not np.isfinite(a).all() or not np.isfinite(b).all() or valid.sum()<valid.size//2:
                    entry['status']='REJECTED_NONFINITE_OR_LESS_THAN_HALF_SUPPORT';records.append(entry);continue
                entry.update(status='ESTIMATED_NOT_ACCURACY_ACCEPTED',signals={})
                for signal,transform in (('amplitude',lambda x:x),('log1p_power',lambda x:np.log1p(x*x))):
                    entry['signals'][signal]=m.estimate(transform(a),transform(b),maska=valid,maskb=valid)
                records.append(entry)
    summaries={}
    for burst in range(3):
        bid=187127+burst;summaries[str(bid)]={}
        for signal in ('amplitude','log1p_power'):
            candidates=[e['signals'][signal] for e in records if e['burst_id']==bid and e['status']=='ESTIMATED_NOT_ACCURACY_ACCEPTED']
            values=[e['shift_to_apply_secondary_row_col_pixels'] for e in candidates if not e['search_or_refinement_boundary']]
            a=np.asarray(values)
            summaries[str(bid)][signal]=dict(estimated_patches=len(candidates),non_boundary_patches=len(values),median_signed_row_col_pixels=None if not len(values) else np.median(a,axis=0).tolist(),
                range_signed_row_col_pixels=None if not len(values) else [a.min(axis=0).tolist(),a.max(axis=0).tolist()])
    assert hashes=={str(p):m.digest(p) for p in paths}
    result=dict(status='THREE_BURST_HELD_OUT_AMPLITUDE_ESTIMATES_COMPLETED_NOT_PHASE_ACCEPTANCE',scientific_readiness='NOT_VALIDATED',network_requests=0,records=records,summaries=summaries,input_sha256=hashes,
        estimator_module_sha256=m.digest(Path(m.__file__)),script_sha256=m.digest(Path(__file__)),
        interpretation='Translation to apply secondary to reference, row/down and column/right in output pixels. Fixed interior support outside azimuth-overlap estimation, different amplitude-only statistic; same data/geometry.',
        limitations=['No independent physical phase truth; temporal texture changes affect amplitude registration.','0.01-pixel search grid is not demonstrated accuracy.','No correlation threshold or scientific acceptance bound is chosen after viewing results.','A native zero range-shift field is not automatically NoData or a valid zero; this method supplies a separate descriptive check, not its acceptance decision.'])
    (out/'amplitude-by-burst.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],summaries=summaries)))

if __name__=='__main__':main()

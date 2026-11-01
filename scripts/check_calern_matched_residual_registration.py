"""Offline held-out amplitude cross-correlation; independent estimator, shared data."""
from pathlib import Path
import json,sys,hashlib
import numpy as np
from scipy.fft import fft2, ifft2, fftfreq
from scipy.signal.windows import tukey
REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO/'src'))
from insar_monitor.sample_equality import _envi

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1024**2),b''):h.update(chunk)
    return h.hexdigest()

def deny(event,args):
    if event in ('socket.connect','socket.getaddrinfo','socket.bind'):raise RuntimeError('Offline only')

def estimate(a,b,*,window=True,radius=3,maska=None,maskb=None):
    assert a.shape==b.shape and a.ndim==2 and np.isfinite(a).all() and np.isfinite(b).all()
    if maska is None:maska=np.ones(a.shape,bool)
    if maskb is None:maskb=np.ones(b.shape,bool)
    a=a-a[maska].mean();b=b-b[maskb].mean()
    w=np.outer(tukey(a.shape[0],.25),tukey(a.shape[1],.25)) if window else np.ones(a.shape)
    wa=w*maska;wb=w*maskb
    shape=tuple(2*n for n in a.shape)
    aa=[fft2(x,s=shape) for x in (wa,wa*a,wa*a*a)]
    bb=[fft2(x,s=shape) for x in (wb,wb*b,wb*b*b)]
    spectra=[aa[i]*np.conj(bb[j]) for i,j in ((0,0),(1,0),(0,1),(2,0),(0,2),(1,1))]
    def ncc(moments):
        count,sa,sb,saa,sbb,sab=moments
        count=np.maximum(count,1e-12)
        variance_a=saa-sa*sa/count;variance_b=sbb-sb*sb/count
        denominator=np.sqrt(np.maximum(variance_a,0)*np.maximum(variance_b,0))
        return np.divide(sab-sa*sb/count,denominator,out=np.full_like(count,-np.inf),where=denominator>1e-12)
    surface=ncc([ifft2(s).real for s in spectra])
    shifts=np.arange(-radius,radius+1)
    coarse=surface[np.ix_(shifts%shape[0],shifts%shape[1])]
    peak=np.unravel_index(np.argmax(coarse),coarse.shape);integer=shifts[list(peak)]
    boundary=bool(np.any(abs(integer)==radius))
    # Evaluate the unnormalised Fourier cross-correlation on a local 0.01-pixel grid.
    # Mean-removed, tapered amplitude input; never radar complex phase.
    rows=integer[0]+np.arange(-50,51)*.01;cols=integer[1]+np.arange(-50,51)*.01
    er=np.exp(2j*np.pi*np.outer(rows,fftfreq(shape[0])))
    ec=np.exp(2j*np.pi*np.outer(cols,fftfreq(shape[1])))
    fine=ncc([(er@s@ec.T).real/np.prod(shape) for s in spectra])
    k=np.unravel_index(np.argmax(fine),fine.shape)
    refined=[float(rows[k[0]]),float(cols[k[1]])]
    edge=boundary or any(v in (0,100) for v in k)
    return dict(shift_to_apply_secondary_row_col_pixels=refined,integer_shift=integer.tolist(),search_or_refinement_boundary=edge,
                zero_shift_windowed_correlation=float(surface[0,0]),best_windowed_correlation=float(fine[k]),
                grid_step_pixels=.01)

def amplitude(folder,suffix):
    files=[folder/f'{c}_IW1_VV_{suffix}.img' for c in ('i','q')]
    a=[_envi(p,allow_float32=True)[0].astype(float) for p in files]
    return np.hypot(*a),files+[p.with_suffix('.hdr') for p in files]

def main():
    sys.addaudithook(deny)
    root=REPO/'work/cr14c';root.mkdir(exist_ok=False)
    sources=[]
    before=[];after=[]
    for suffix in ('mst_10Aug2019','slv1_22Aug2019'):
        a,p=amplitude(REPO/'work/cmg14/geometry-stack.data',suffix);before.append(a[1498:2996]);sources+=p
        a,p=amplitude(REPO/'work/ce14/esd-stack.data',suffix);after.append(a[1498:2996]);sources+=p
    assert np.array_equal(before[0],after[0])
    hashes={str(p):digest(p) for p in sources}
    # Explicit numerical test only: known integer shifts in an asymmetric analytic chip.
    yy,xx=np.mgrid[:65,:65]
    test=np.zeros((65,65));test[25,38]=1;test[43,19]=-1
    cases=[]
    for displacement in ((1,-2),(-2,1),(0,0)):
        measured=estimate(test,np.roll(test,displacement,(0,1)),window=False)
        expected=[-v for v in displacement]
        assert np.allclose(measured['shift_to_apply_secondary_row_col_pixels'],expected,atol=.011)
        cases.append(dict(type='EXPLICIT_SYNTHETIC_NUMERICAL_TEST_NOT_SAR_SCENE',imposed_row_col=displacement,expected_correction=expected,measured=measured))
    # Smooth finite-window response is a sensitivity probe, not an exact shift fixture.
    smooth=lambda dy,dx:np.exp(-((yy-25-dy)**2/17+(xx-38-dx)**2/31))+0.4*np.exp(-((yy-43-dy)**2/5+(xx-19-dx)**2/13))
    sensitivity=[]
    for displacement in ((1,-2),(-2,1),(.25,-.4),(.0057,.109375)):
        measured=estimate(smooth(0,0),smooth(*displacement),window=False)
        error=np.array(measured['shift_to_apply_secondary_row_col_pixels'])+displacement
        sensitivity.append(dict(type='EXPLICIT_ANALYTIC_WINDOW_SENSITIVITY_NOT_REAL_SAR_ACCURACY',imposed_row_col=displacement,measured=measured,error_row_col_pixels=error.tolist()))
    records=[]
    # Fixed before seeing output; all patches inside central burst, excluding its overlap ends.
    centers=[(r,c) for r in (300,1050,1200) for c in (150,400,650)]
    centers.append((671,368)) # independently retained GRCC reference peak (raw range 11968 minus crop 11600)
    for center in centers:
        for size in (65,129,193):
            half=size//2;r,c=center;sl=np.s_[r-half:r+half+1,c-half:c+half+1]
            record=dict(center_central_burst_row_col=list(center),window_pixels=size,target='GRCC_REFERENCE_PEAK' if center==(671,368) else 'FIXED_INTERIOR_TEXTURE_GRID')
            arrays=[x[sl] for x in (*before,*after)]
            if not all(np.isfinite(x).all() and x.shape==(size,size) for x in arrays):
                record.update(status='REJECTED_NONFINITE_OR_ZERO_OR_INCOMPLETE_SUPPORT');records.append(record);continue
            mask=np.logical_and.reduce([x>0 for x in arrays])
            record.update(common_finite_nonzero_pixels=int(mask.sum()),excluded_zero_pixels=int(mask.size-mask.sum()))
            if mask.sum()<size*size//2:
                record.update(status='REJECTED_LESS_THAN_HALF_COMMON_SUPPORT');records.append(record);continue
            record['status']='ESTIMATED_NOT_ACCURACY_ACCEPTED';record['signals']={}
            for name,transform in (('amplitude',lambda x:x),('log1p_power',lambda x:np.log1p(x*x))):
                a,b,u,v=[transform(x) for x in arrays]
                record['signals'][name]=dict(before=estimate(a,b,maska=mask,maskb=mask),after=estimate(u,v,maska=mask,maskb=mask))
            records.append(record)
    summaries={}
    for signal in ('amplitude','log1p_power'):
        entries=[r['signals'][signal]['after'] for r in records if r['status']=='ESTIMATED_NOT_ACCURACY_ACCEPTED' and r['target']=='FIXED_INTERIOR_TEXTURE_GRID']
        usable=[e for e in entries if not e['search_or_refinement_boundary']]
        shifts=np.array([e['shift_to_apply_secondary_row_col_pixels'] for e in usable])
        summaries[signal]=dict(entries=len(entries),non_boundary_entries=len(usable),median_signed_row_col_pixels=np.median(shifts,axis=0).tolist(),
                               range_signed_row_col_pixels=[shifts.min(axis=0).tolist(),shifts.max(axis=0).tolist()]) if usable else dict(entries=len(entries),non_boundary_entries=0)
    assert hashes=={str(p):digest(p) for p in sources}
    result=dict(status='MATCHED_METADATA_HELD_OUT_AMPLITUDE_RESIDUAL_ESTIMATOR_EXECUTED_NOT_PHASE_ACCURACY_ACCEPTED',scientific_readiness='NOT_VALIDATED',network_requests=0,
        independence='Different amplitude-only estimator; fixed interior support outside ESD azimuth overlap. Shared SAR data/geometry/resampling; not independent physical truth.',
        shift_convention='Translation applied to secondary to align reference; positive row/down, positive column/right. Units are retained output pixels.',
        method='Masked normalised amplitude/log-power correlation via six Fourier cross-moments (weight count, sums, squares and cross product), Tukey(0.25) weights, twice-chip zero padding, +/-3 integer then +/-0.5 at 0.01 pixel grid. Moments are Fourier-interpolated; no phase-normalised spectrum or radar phase. Common zero exclusions retain the mask rather than rejecting a whole chip.',
        numerical_tests=cases,analytic_window_sensitivity=sensitivity,records=records,summaries=summaries,input_sha256=hashes,script_sha256=digest(Path(__file__)),
        limitations=['0.01 pixel grid is calculation spacing, not proven measurement accuracy.','Patch/window/signal sensitivity is descriptive, not uncertainty or confidence interval.',
        'Two dates can decorrelate or change surface texture; amplitude registration does not measure phase/displacement accuracy.','Matched canonical geometry graph omits only ESD; shared geometry and SAR data do not supply independent physical truth.',
        'Held out from azimuth-overlap estimation, not guaranteed disjoint from native range estimator support.','No absolute acceptance threshold or surveyed phase truth is supplied.'])
    result['matched_before_control_execution_sha256']=digest(REPO/'work/cmg14/execution.json')
    result['before_after_medians']={}
    for signal in ('amplitude','log1p_power'):
        by_stage={}
        for stage in ('before','after'):
            values=[v['signals'][signal][stage]['shift_to_apply_secondary_row_col_pixels'] for v in records if v['status']=='ESTIMATED_NOT_ACCURACY_ACCEPTED' and v['target']=='FIXED_INTERIOR_TEXTURE_GRID' and not v['signals'][signal][stage]['search_or_refinement_boundary']]
            by_stage[stage]=np.median(np.asarray(values),axis=0).tolist()
        result['before_after_medians'][signal]=by_stage
    (root/'residual-registration.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],summaries=summaries,numerical_tests=len(cases),patches=len(records))))

if __name__=='__main__':main()

"""Independent complex arithmetic, descriptive phase statistics; no accuracy claim."""
from pathlib import Path
import hashlib,json,re,sys
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def stats(a,b):
    good=np.isfinite(a)&np.isfinite(b)&(abs(a)>0)&(abs(b)>0)
    a=a[good];b=b[good]
    if not len(a):return dict(valid_pixels=0,status='NO_VALID_SUPPORT')
    z=a*np.conj(b);unit=z/abs(z);mean=unit.mean();mu=float(np.angle(mean))
    residual=np.angle(unit*np.exp(-1j*mu))
    coherence=float(abs(z.sum())/np.sqrt(np.sum(abs(a)**2)*np.sum(abs(b)**2)))
    return dict(valid_pixels=len(a),complex_coherence=coherence,circular_resultant=float(abs(mean)),
        circular_mean_phase_rad=mu,wrapped_about_circular_mean_rms_rad=float(np.sqrt(np.mean(residual**2))),
        absolute_wrapped_deviation_quantiles_rad=np.quantile(abs(residual),[.5,.9,.95]).tolist())
def load(folder,name):
    hdr=folder/(name+'.hdr');img=folder/(name+'.img');s=hdr.read_text()
    field=lambda key:int(re.search(r'^'+re.escape(key)+r'\s*=\s*(\d+)',s,re.M).group(1))
    assert field('bands')==1 and field('header offset')==0
    typ={2:'i2',4:'f4'}[field('data type')];end='>' if field('byte order') else '<'
    return np.memmap(img,dtype=end+typ,mode='r',shape=(field('lines'),field('samples'))),[hdr,img]
def main():
    def offline(event,args):
        if event in ('socket.connect','socket.getaddrinfo'):raise RuntimeError('Offline diagnostic')
    sys.addaudithook(offline)
    # Deterministic arithmetic tests, not simulated science data.
    x=np.array([1+2j,3-4j,-2+1j,5+1j]);p=.37
    check=stats(x,x*np.exp(1j*p));assert abs(check['circular_mean_phase_rad']+p)<1e-12
    assert abs(check['complex_coherence']-1)<1e-12 and check['wrapped_about_circular_mean_rms_rad']<1e-12
    assert stats(np.zeros(3,dtype=complex),np.ones(3,dtype=complex))['valid_pixels']==0
    folder=ROOT/'work/ce314/esd-stack.data';arrays=[];paths=[]
    for suffix in ('mst_10Aug2019','slv1_22Aug2019'):
        iq=[]
        for channel in ('i','q'):
            ar,pp=load(folder,f'{channel}_IW1_VV_{suffix}');iq.append(ar);paths+=pp
        arrays.append(iq)
    hashes={str(p):sha(p) for p in paths};records=[]
    for burst in range(3):
        for row in (300,1050,1200):
            for col in (150,400,650):
                rr=burst*1498+row;sl=np.s_[rr-16:rr+17,col-16:col+17]
                a,b=[v[0][sl].astype(float)+1j*v[1][sl].astype(float) for v in arrays]
                result=stats(a,b)
                # Cross-check a second, angle-subtraction formulation on real data.
                good=(abs(a)>0)&(abs(b)>0)&np.isfinite(a)&np.isfinite(b)
                if good.any():assert np.max(abs(np.exp(1j*(np.angle(a[good])-np.angle(b[good])))-(a[good]*np.conj(b[good]))/abs(a[good]*np.conj(b[good]))))<1e-12
                records.append(dict(burst_id=187127+burst,center_row_col=[row,col],window=33,**result))
    assert hashes=={str(p):sha(p) for p in paths}
    out=ROOT/'work/cphase14';out.mkdir(exist_ok=False)
    result=dict(status='INDEPENDENT_COMPLEX_ARITHMETIC_CHECKED_PHYSICAL_PHASE_ACCURACY_UNVALIDATED',scientific_readiness='NOT_VALIDATED',network_requests=0,
        numerical_tests_passed=3,input_sha256=hashes,script_sha256=sha(Path(__file__)),records=records,
        phase_convention='arg(master * conjugate(secondary)), radians',
        limitations=['Same SNAP-resampled I/Q and ESD-fitted geometry; independent arithmetic is not an independent processor or physical reference.',
        'Raw interferometric phase includes flat Earth, terrain, motion, atmospheric, scattering and processing effects; spatial dispersion is NOT phase error or noise alone.',
        'No detrending, fitted phase subtraction, coherence rejection threshold, effective independent looks, uncertainty interval or millimetre conversion.',
        'No third independent epoch for temporal closure. Even closure alone would not establish physical accuracy.',
        'External validation needs spatially and temporally matched reflector calibration or reference LOS displacement with datum, uncertainty and atmospheric/topographic treatment.'])
    (out/'phase-statistics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(status=result['status'],patches=len(records),valid_patches=sum(v['valid_pixels']>0 for v in records))))
if __name__=='__main__':main()

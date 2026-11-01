"""Offline exact ASF/CDSE same-parent/same-burst I/Q and phase comparison."""
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree as ET
import hashlib,json,sys
import numpy as np
import tifffile
REPO=Path(__file__).resolve().parents[1]
BASE=REPO/'work/paris-validation/calern-metadata-search'

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1024**2),b''):h.update(chunk)
    return h.hexdigest()

def load(path):
    with ZipFile(path) as z:
        xmls=[n for n in z.namelist() if '/annotation/' in n and '/calibration/' not in n and n.endswith('.xml')]
        tiffs=[n for n in z.namelist() if '/measurement/' in n and n.endswith(('.tiff','.tif'))]
        assert len(xmls)==len(tiffs)==1
        x=ET.fromstring(z.read(xmls[0]));bursts=x.findall('swathTiming/burstList/burst');assert len(bursts)==1
        values={k:x.findtext(p) for k,p in {
            'mission':'adsHeader/missionId','swath':'adsHeader/swath','polarisation':'adsHeader/polarisation','orbit':'adsHeader/absoluteOrbitNumber','datatake':'adsHeader/missionDataTakeId',
            'azimuth_interval':'imageAnnotation/imageInformation/azimuthTimeInterval','range_sampling_rate':'generalAnnotation/productInformation/rangeSamplingRate',
            'slant_range_time':'imageAnnotation/imageInformation/slantRangeTime','lines_per_burst':'swathTiming/linesPerBurst','samples_per_burst':'swathTiming/samplesPerBurst'}.items()}
        values.update({k:bursts[0].findtext(k) for k in ('azimuthTime','sensingTime','firstValidSample','lastValidSample')})
        with z.open(tiffs[0]) as f,tifffile.TiffFile(f) as t:array=t.pages[0].asarray()
        assert np.iscomplexobj(array) and array.shape==(int(values['lines_per_burst']),int(values['samples_per_burst']))
    return array,values,dict(archive_path=str(path),archive_sha256=digest(path),measurement_member=tiffs[0],annotation_member=xmls[0])

def main():
    def deny(event,args):
        if event in ('socket.connect','socket.getaddrinfo','socket.bind'):raise RuntimeError('Offline only')
    sys.addaudithook(deny)
    out=REPO/'work/cp14';out.mkdir(exist_ok=False)
    cdse=BASE/'downloads/cdse-calern-burst-pair-2019-08/2019-08-22-burst-187128-IW1-VV.zip'
    asf=BASE/'downloads/asf-calern-phase-2019-08-22-burst-187128/2019-08-22-burst-187128-IW1-VV.zip'
    a,ma,pa=load(cdse);b,mb,pb=load(asf)
    assert a.shape==b.shape
    metadata={k:dict(cdse=ma[k],asf=mb[k],exact_equal=ma[k]==mb[k]) for k in ma}
    # No fitting, phase ramp removal, resampling, gain or integer alignment is allowed here.
    required=all(v['exact_equal'] and v['cdse'] is not None for v in metadata.values())
    valid=np.zeros(a.shape,bool)
    for row,(first,last) in enumerate(zip(np.fromstring(ma['firstValidSample'],sep=' ',dtype=int),np.fromstring(ma['lastValidSample'],sep=' ',dtype=int))):
        if first>=0 and last>=first:valid[row,first:last+1]=True
    mismatch=(a.real!=b.real)|(a.imag!=b.imag)
    finite=np.isfinite(a)&np.isfinite(b)
    phase_support=valid&finite&(np.abs(a)>0)&(np.abs(b)>0)
    # Stream phase reductions in rows to limit memory and retain signed phase difference.
    phase_sum=0j;max_phase=0.;sum_sq=0.;count=0;max_complex=0.
    for row in range(a.shape[0]):
        x=a[row].astype(np.complex128);y=b[row].astype(np.complex128);mask=phase_support[row]
        d=np.angle(y[mask]*np.conj(x[mask]));phase_sum+=np.exp(1j*d).sum();sum_sq+=float(np.dot(d,d));count+=len(d)
        if len(d):max_phase=max(max_phase,float(np.max(abs(d))))
        max_complex=max(max_complex,float(np.max(abs(y-x))))
    bad=np.argwhere(mismatch)
    result=dict(status='EXACT_SAME_BURST_PROVIDER_IQ_AND_PHASE_EQUIVALENCE' if required and not mismatch.any() else 'SAME_BURST_PROVIDER_EQUIVALENCE_NOT_ESTABLISHED',
        scientific_readiness='NOT_VALIDATED',network_requests=0,shape=list(a.shape),all_stored_complex_samples=int(a.size),mismatching_stored_complex_samples=int(mismatch.sum()),
        valid_annotation_complex_samples=int(valid.sum()),mismatching_valid_complex_samples=int((mismatch&valid).sum()),phase_supported_samples=count,
        first_mismatch_zero_based=None if not len(bad) else bad[0].tolist(),max_absolute_complex_difference=max_complex,
        signed_phase_convention='arg(ASF * conjugate(CDSE)), radians; finite nonzero samples within original annotation valid support',
        phase_circular_mean_radians=float(np.angle(phase_sum)),phase_phasor_concentration=float(abs(phase_sum)/count),phase_rms_radians=float(np.sqrt(sum_sq/count)),max_absolute_wrapped_phase_difference_radians=max_phase,
        metadata_identity_equal=required,metadata_comparison=metadata,inputs=[pa,pb],script_sha256=digest(Path(__file__)),
        limitations=['One exact parent and burst on 2019-08-22 only; not all providers, epochs or extraction versions.',
        'Exact I/Q equality closes phase convention compatibility for this extraction pair, not post-coregistration phase accuracy or geodetic displacement acceptance.',
        'Parent metadata identity is checked; these burst arrays alone do not validate the full original parent SLC.'])
    for p,evidence in ((cdse,pa),(asf,pb)):assert digest(p)==evidence['archive_sha256']
    (out/'provider-phase-equivalence.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:result[k] for k in ('status','all_stored_complex_samples','mismatching_stored_complex_samples','phase_supported_samples','metadata_identity_equal','max_absolute_wrapped_phase_difference_radians')}))

if __name__=='__main__':main()

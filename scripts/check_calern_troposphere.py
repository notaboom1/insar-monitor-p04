"""Observed GNSS zenith delays at SAR epochs; approximate LOS sensitivity only."""
from pathlib import Path
from datetime import datetime,timezone
import hashlib,json,zipfile,gzip
import numpy as np
R=Path(__file__).resolve().parents[1];D=R/'work/catmo14'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def parse(text,doy):
    segment=text.split('+TROP/SOLUTION\n')[1].split('-TROP/SOLUTION')[0];rows=[]
    for line in segment.splitlines():
        if line.startswith('*') or not line.strip():continue
        v=line.split()
        if v[0]!='GRAS' or len(v)!=12:raise ValueError('Unexpected SINEX troposphere station row')
        y,day,seconds=map(int,v[1].split(':'))
        if y!=19 or day!=doy:raise ValueError('SINEX troposphere row date does not match the requested day')
        rows.append([seconds,*map(float,v[2:])])
    a=np.array(rows)
    if a.shape!=(288,11) or not np.all(np.isfinite(a)) or not np.all(np.diff(a[:,0])==300):
        raise ValueError('SINEX troposphere series must contain 288 five-minute records')
    return a
def main():
    receipt=json.loads((D/'receipt.json').read_text());p=D/'GRAS.2019.trop.zip'
    if sha(p)!=receipt['sha256']:raise ValueError('GNSS troposphere archive checksum mismatch')
    budgetpath=R/'work/cbudget14/phase-reference-budget.json';budget=json.loads(budgetpath.read_text());results=[]
    with zipfile.ZipFile(p) as z:
        for doy,look in zip((222,234),budget['look_vectors']):
            name=f'GRAS.2019.{doy:03d}.trop.gz';data=gzip.decompress(z.read(name))
            if len(data)>=1000000:raise ValueError('Compressed troposphere member exceeds its size limit')
            retained=D/name[:-3]
            if retained.read_bytes()!=data:raise ValueError('Retained troposphere member differs from archive bytes')
            a=parse(data.decode(),doy);stamp=look['zero_doppler_timestamp_utc'];t=datetime.fromtimestamp(stamp,timezone.utc)
            seconds=t.hour*3600+t.minute*60+t.second+t.microsecond/1e6;scenarios=[]
            for offset in (0,18):
                s=seconds+offset;j=int(np.searchsorted(a[:,0],s))
                if not 0<j<len(a):raise ValueError('SAR epoch is outside the GNSS interpolation interval')
                lo,hi=a[j-1],a[j];w=(s-lo[0])/(hi[0]-lo[0]);value=lo*(1-w)+hi*w
                # Do not assume unreported covariance between neighboring estimates.
                scenarios.append(dict(assumed_label_offset_from_utc_seconds=offset,query_seconds_of_day=s,bracket_seconds=[lo[0],hi[0]],
                    interpolated_zenith_total_delay_mm=value[1],endpoint_formal_sigma_mm=[lo[2],hi[2]],
                    interpolated_wet_delay_mm=value[3],interpolated_east_north_gradients_mm=[value[4],value[6]],
                    approximate_slant_total_delay_mm=value[1]/look['ground_to_satellite_enu'][2]))
            results.append(dict(date=look['date'],source_member=name,source_member_sha256=hashlib.sha256(z.read(name)).hexdigest(),uncompressed_sha256=sha(retained),records=288,
                sar_zero_doppler_utc=t.isoformat(),scenarios=scenarios))
    differences=[]
    for j in range(2):
        v0,v1=[v['scenarios'][j] for v in results]
        differences.append(dict(assumed_label_offset_from_utc_seconds=v0['assumed_label_offset_from_utc_seconds'],
            delta_zenith_total_delay_mm=v1['interpolated_zenith_total_delay_mm']-v0['interpolated_zenith_total_delay_mm'],
            approximate_delta_slant_delay_mm=v1['approximate_slant_total_delay_mm']-v0['approximate_slant_total_delay_mm']))
    result=dict(status='OBSERVED_GNSS_ZENITH_DELAY_INTERPOLATION_NOT_APPLIED_TO_SAR',scientific_readiness='NOT_VALIDATED',dates=results,differences=differences,
        source_url=receipt['url'],units_source='https://files.igs.org/pub/data/format/sinex_tropo.txt: TROTOT and TROWET in mm',
        input_sha256={str(p):sha(p) for p in [p,D/'receipt.json',D/'sinex_tropo.txt',budgetpath,Path(__file__)]},
        limitations=['Time scale not explicitly identified in retained NGL header; UTC and UTC+18-second label scenarios retained, not silently selected.',
        'Simple total-delay secant mapping is sensitivity only; actual dry/wet VMF1 mapping, gradients, height and spatial transfer to GRCC are not applied.',
        'Station zenith delay is not differential atmospheric delay between the target and a phase-reference scatterer.',
        'Formal endpoint sigma is not interpolation/transfer uncertainty and correlations are unavailable.',
        'No ionospheric correction, phase reference calibration or SAR-minus-GNSS residual; readiness remains NOT_VALIDATED.'])
    (D/'troposphere-at-sar-epochs.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(differences))
if __name__=='__main__':main()

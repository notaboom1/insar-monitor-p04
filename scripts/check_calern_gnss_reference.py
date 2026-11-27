"""Prepare external GRAS daily displacement; not SAR phase validation."""
from pathlib import Path
import json,hashlib
import numpy as np
R=Path(__file__).resolve().parents[1];D=R/'work/cphase14'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def parse_station_row(tokens, date):
    if len(tokens)!=23 or tokens[0]!='GRAS' or tokens[1]!=date:
        raise ValueError('GNSS daily row has an unexpected station, date or field count')
    values=[float(value) for value in tokens[7:23]]
    if not np.all(np.isfinite(values)):
        raise ValueError('GNSS daily row contains nonfinite position or covariance fields')
    if (any(value<0 for value in values[7:10])
            or any(not -1<=value<=1 for value in values[10:13])
            or not -90<=values[13]<=90 or not -180<=values[14]<=180):
        raise ValueError('GNSS uncertainties, correlations or geodetic coordinates are out of range')
    return tokens
def main():
    receipt=json.loads((D/'gnss-source-receipt.json').read_text())
    for item in receipt:
        p=D/item['url'].rsplit('/',1)[1]
        if sha(p)!=item['sha256']:raise ValueError('GNSS source checksum mismatch')
    lines=(D/'GRAS.tenv3').read_text().splitlines();rows=[]
    for date in ('19AUG10','19AUG22'):
        found=[s.split() for s in lines[1:] if len(s.split())>1 and s.split()[1]==date]
        if len(found)!=1:raise ValueError('Expected exactly one GNSS daily row for each requested date')
        v=parse_station_row(found[0],date)
        position=np.array([float(v[7])+float(v[8]),float(v[9])+float(v[10]),float(v[11])+float(v[12])])
        sigma=np.array([float(v[i]) for i in (14,15,16)])
        if not np.all(np.isfinite(sigma)) or np.any(sigma<0):
            raise ValueError('GNSS formal standard deviations must be finite and nonnegative')
        correlation=np.eye(3)
        for (i,j),k in zip(((0,1),(0,2),(1,2)),(17,18,19)):correlation[i,j]=correlation[j,i]=float(v[k])
        covariance=correlation*np.outer(sigma,sigma)
        if np.linalg.eigvalsh(covariance).min()<=0:raise ValueError('GNSS covariance matrix is not positive definite')
        rows.append(dict(date=date,position_enu_graticule_m=position.tolist(),covariance_m2=covariance.tolist(),antenna_height_m=float(v[13]),source_row=' '.join(v)))
    if len(rows)!=2 or rows[0]['antenna_height_m']!=rows[1]['antenna_height_m']:
        raise ValueError('GNSS antenna height changed between the selected daily rows')
    delta=np.array(rows[1]['position_enu_graticule_m'])-rows[0]['position_enu_graticule_m']
    cov=sum(np.array(v['covariance_m2']) for v in rows)
    result=dict(status='EXTERNAL_DAILY_GNSS_REFERENCE_ACQUIRED_NOT_SAR_VALIDATION',scientific_readiness='NOT_VALIDATED',station='GRAS',frame='IGS20',rows=rows,
        delta_secondary_minus_reference_enu_m=delta.tolist(),delta_covariance_zero_cross_epoch_assumption_m2=cov.tolist(),
        formal_sigma_enu_m_zero_cross_epoch_assumption=np.sqrt(np.diag(cov)).tolist(),
        input_sha256={str(D/name):sha(D/name) for name in ('GRAS.tenv3','README_tenv3.txt','gnss-source-receipt.json')},script_sha256=sha(Path(__file__)),
        limitations=['Daily GNSS estimates are not acquisition-instant observations. Cross-epoch covariance unavailable; summed covariance is an assumption, not total accuracy.',
        'GNSS monument GRAS is not reflector GRCC; local tie stability and epoch-specific motion transfer require verification.',
        'No comparison against SAR has been made. Need valid geolocated scatterer, LOS projection from retained orbit, consistent reference and phase sign, differential geometry/topography/atmosphere and phase ambiguity treatment.',
        'No phase-to-mm accuracy or physical acceptance is inferred from this reference preparation.'])
    (D/'external-gnss-reference.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))
if __name__=='__main__':main()

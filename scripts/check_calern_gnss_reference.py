"""Prepare external GRAS daily displacement; not SAR phase validation."""
from pathlib import Path
import json,hashlib
import numpy as np
R=Path(__file__).resolve().parents[1];D=R/'work/cphase14'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    receipt=json.loads((D/'gnss-source-receipt.json').read_text())
    for item in receipt:
        p=D/item['url'].rsplit('/',1)[1];assert sha(p)==item['sha256']
    lines=(D/'GRAS.tenv3').read_text().splitlines();rows=[]
    for date in ('19AUG10','19AUG22'):
        found=[s.split() for s in lines[1:] if s.split()[1]==date];assert len(found)==1
        v=found[0];assert v[0]=='GRAS' and len(v)==23
        position=np.array([float(v[7])+float(v[8]),float(v[9])+float(v[10]),float(v[11])+float(v[12])])
        sigma=np.array([float(v[i]) for i in (14,15,16)])
        correlation=np.eye(3)
        for (i,j),k in zip(((0,1),(0,2),(1,2)),(17,18,19)):correlation[i,j]=correlation[j,i]=float(v[k])
        covariance=correlation*np.outer(sigma,sigma);assert np.linalg.eigvalsh(covariance).min()>0
        rows.append(dict(date=date,position_enu_graticule_m=position.tolist(),covariance_m2=covariance.tolist(),antenna_height_m=float(v[13]),source_row=' '.join(v)))
    assert rows[0]['antenna_height_m']==rows[1]['antenna_height_m']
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

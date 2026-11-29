"""External LOS reference budget and corrected target phase sensitivity, no residual claim."""
from pathlib import Path
import sys,json,hashlib,math
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
from review_time_contracts import utc_epoch_seconds
import check_calern_complex_phase as phase
R=Path(__file__).resolve().parents[1];B=R/'work/paris-validation/calern-metadata-search'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def require_hash(path,expected):
    if sha(Path(path))!=expected:raise ValueError(f'Input checksum mismatch: {path}')
def main():
    # This script is also imported by lightweight unit tests.  The orbit
    # helper lives in the ignored, data-backed work tree, so load it only when
    # the full external-reference analysis is actually run.
    sys.path.insert(0,str(B))
    import derive_calern_reflector_orientation as orbit
    src=R/'work/cphase14/external-gnss-reference.json';g=json.loads(src.read_text())
    for p,h in g['input_sha256'].items():require_hash(p,h)
    raw=g['rows'][0]['source_row'].split();lat=math.radians(float(raw[20]));lon=math.radians(float(raw[21]));h=float(raw[22])
    a=6378137.;e2=6.6943799901413165e-3;n=a/math.sqrt(1-e2*math.sin(lat)**2)
    xyz=((n+h)*math.cos(lat)*math.cos(lon),(n+h)*math.cos(lat)*math.sin(lon),(n*(1-e2)+h)*math.sin(lat))
    orbit.APEX=xyz;orbit.LAT=lat;orbit.LON=lon
    paths=[src,Path(orbit.__file__),Path(__file__)];looks=[]
    for date,guess,name in orbit.SCENES:
        p=B/'orbits'/name;paths.append(p)
        stamp,look=orbit.zero_doppler_state(orbit.parse_orbit(p),utc_epoch_seconds(guess))
        if abs(np.linalg.norm(look)-1)>=1e-12:raise ValueError('Orbit look vector is not a finite unit vector')
        looks.append(dict(date=date,zero_doppler_timestamp_utc=stamp,ground_to_satellite_enu=list(look)))
    # Fixed secondary-date LOS basis: avoids projecting absolute ENU coordinate offsets.
    u=np.array(looks[1]['ground_to_satellite_enu']);delta=np.array(g['delta_secondary_minus_reference_enu_m'])
    cov=np.array(g['delta_covariance_zero_cross_epoch_assumption_m2']);los=float(u@delta);sigma=float(np.sqrt(u@cov@u))
    freq=5405000454.33435;wave=299792458/freq
    folder=R/'work/cf14/corrected-ifg.data';bands=[]
    for ch in ('i','q'):
        ar,pp=phase.load(folder,f'{ch}_ifg_IW1_VV_10Aug2019_22Aug2019');bands.append(ar);paths+=pp
    # Verify source rasters against retained output audit before interpreting target.
    audit_path=R/'work/cf14/output-check.json';audit=json.loads(audit_path.read_text());paths.append(audit_path)
    for p in paths:
        if p.suffix=='.img':require_hash(p,audit['bands'][p.name]['sha256'])
    row,col=1498+671,11968-11600;records=[]
    for dr in (-1,0,1):
        for dc in (-1,0,1):
            for width in (1,3,5,7,11):
                half=width//2;sl=np.s_[row+dr-half:row+dr+half+1,col+dc-half:col+dc+half+1]
                z=bands[0][sl].astype(float)+1j*bands[1][sl].astype(float)
                valid=np.isfinite(z)&(abs(z)>0);z=z[valid];s=z.sum()
                records.append(dict(center_offset_row_col=[dr,dc],width=width,valid_pixels=len(z),
                    phase_of_complex_sum_rad=None if not len(z) or abs(s)==0 else float(np.angle(s)),
                    complex_sum_magnitude=float(abs(s))))
    central=[v for v in records if v['center_offset_row_col']==[0,0]]
    angles=np.array([v['phase_of_complex_sum_rad'] for v in central]);difference=np.angle(np.exp(1j*(angles-angles[0])))
    out=R/'work/cbudget14';out.mkdir(exist_ok=False)
    result=dict(status='EXTERNAL_LOS_BUDGET_AND_TARGET_PHASE_SENSITIVITY_NOT_ACCURACY_ACCEPTANCE',scientific_readiness='NOT_VALIDATED',network_requests=0,
        gnss_station='GRAS',gnss_position_wgs84_ecef_m=xyz,look_vectors=looks,los_basis='Fixed secondary epoch ground-to-satellite LOS at GRAS; positive toward satellite',
        external_daily_delta_los_m=los,formal_sigma_los_m_zero_cross_epoch_covariance=sigma,
        wavelength_m=wave,phase_per_meter_magnitude_rad=4*math.pi/wave,
        equivalent_formal_phase_sigma_rad=sigma*4*math.pi/wave,
        target_center_row_col=[row,col],target_center_provenance='Prior master peak burst 187128 row 671 sample 11968; mapped by concatenation and crop origin, not reoptimized against GNSS',
        target_phase_window_records=records,central_window_phase_difference_from_1px_rad=difference.tolist(),
        input_sha256={str(p):sha(p) for p in paths},
        limitations=['No SAR-minus-GNSS residual computed: arbitrary phase reference, atmosphere, phase-center and epoch-specific local tie remain unresolved.',
        'LOS uncertainty is formal GNSS projection under zero cross-epoch covariance; excludes temporal sampling, monument-transfer and atmosphere uncertainty.',
        'GRAS daily coordinates are not the GRCC reflector instantaneous coordinates. Shared orbit geometry does not make GNSS a phase calibration.',
        'Corrected cf14 is retained two-burst Periodogram output; target window variation probes extraction sensitivity, not physical precision.',
        'Interferogram flat-earth/topography corrections use a DEM, not surveyed reflector height. Residual height/baseline phase has not been externally calibrated.',
        'No scientific tolerance or absolute phase sign-to-displacement calibration is inferred. Phase sigma uses magnitude conversion only.'])
    (out/'phase-reference-budget.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:result[k] for k in ('external_daily_delta_los_m','formal_sigma_los_m_zero_cross_epoch_covariance','equivalent_formal_phase_sigma_rad','central_window_phase_difference_from_1px_rad')}))
if __name__=='__main__':main()

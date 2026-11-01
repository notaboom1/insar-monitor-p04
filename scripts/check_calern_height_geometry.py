"""Survey/DEM height and geometric phase sensitivity; no SAR correction."""
from pathlib import Path
from datetime import datetime
import sys,json,hashlib,zipfile,math
import numpy as np
import tifffile
R=Path(__file__).resolve().parents[1];B=R/'work/paris-validation/calern-metadata-search'
sys.path.insert(0,str(B));import derive_calern_reflector_orientation as o
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def geo(xyz):
    lat,lon=o.ecef_to_geodetic(*xyz);a=6378137.;e2=6.6943799901413165e-3;n=a/math.sqrt(1-e2*math.sin(lat)**2)
    h=math.hypot(xyz[0],xyz[1])/math.cos(lat)-n;return lat,lon,h
def ecef(lat,lon,h):
    a=6378137.;e2=6.6943799901413165e-3;n=a/math.sqrt(1-e2*math.sin(lat)**2)
    return ((n+h)*math.cos(lat)*math.cos(lon),(n+h)*math.cos(lat)*math.sin(lon),(n*(1-e2)+h)*math.sin(lat))
def bilinear(grid,row,col):
    i,j=int(np.floor(row)),int(np.floor(col));assert 0<=i<grid.shape[0]-1 and 0<=j<grid.shape[1]-1
    a,b=row-i,col-j;v=grid[i:i+2,j:j+2].astype(float);assert np.all(v!=-32768)
    return float((1-a)*((1-b)*v[0,0]+b*v[0,1])+a*((1-b)*v[1,0]+b*v[1,1]))
def main():
    prior=B/'calern-control-epoch-propagation.json';control=json.loads(prior.read_text());xyz=control['dates'][0]['propagated_apex_xyz_m']
    lat,lon,h=geo(xyz);assert np.max(abs(np.array(ecef(lat,lon,h))-xyz))<1e-6
    dem=B/'terrain-20261014-approved/srtm_38_04.tif';grid=tifffile.memmap(dem)
    # GeoTIFF pixel-is-area: interpolate pixel centers, explicitly half-pixel shifted.
    with tifffile.TiffFile(dem) as t:
        scale=t.pages[0].tags['ModelPixelScaleTag'].value;tie=t.pages[0].tags['ModelTiepointTag'].value
    row=(tie[4]-math.degrees(lat))/scale[1]-.5;col=(math.degrees(lon)-tie[3])/scale[0]-.5
    H=bilinear(grid,row,col)
    gp=B/'tops-deramp-20261014/snap-home/.snap/auxdata/dem/egm96/ww15mgh_b.zip'
    with zipfile.ZipFile(gp) as z:v=np.fromstring(z.read('ww15mgh_b.grd').decode(),sep=' ')
    assert np.allclose(v[:6],[-90,90,0,360,.25,.25]);g=v[6:].reshape(721,1441)
    assert np.ptp(g[0])<1e-9 and np.ptp(g[-1])<1e-9 and np.max(abs(g[:,0]-g[:,-1]))<1e-9
    N=bilinear(g,(90-math.degrees(lat))/.25,(math.degrees(lon)%360)/.25);demh=H+N
    paths=[prior,dem,gp,Path(o.__file__),Path(__file__)];states=[]
    for date,guess,name in o.SCENES:
        p=B/'orbits'/name;paths.append(p);states.append((o.parse_orbit(p),datetime.fromisoformat(guess).timestamp()))
    o.LAT=lat;o.LON=lon
    def differential(height):
        o.APEX=ecef(lat,lon,height);ranges=[]
        for st,guess in states:
            stamp,_=o.zero_doppler_state(st,guess);sat,_=o.interpolate_state(st,stamp);ranges.append(float(np.linalg.norm(np.array(sat)-o.APEX)))
        return ranges[1]-ranges[0]
    factor=4*math.pi/(299792458/5405000454.33435);differences={str(height):differential(height) for height in (h,demh,h-1,h+1,h-10,h+10)}
    derivative1=(differences[str(h+1)]-differences[str(h-1)])/2*factor
    derivative10=(differences[str(h+10)]-differences[str(h-10)])/20*factor
    assert abs(derivative1-derivative10)<1e-5
    result=dict(status='SURVEY_DEM_HEIGHT_AND_ZERO_DOPPLER_GEOMETRIC_SENSITIVITY_NOT_APPLIED',scientific_readiness='NOT_VALIDATED',network_requests=0,
        latitude_longitude_deg=[math.degrees(lat),math.degrees(lon)],survey_apex_ellipsoidal_height_m=h,srtm_bilinear_orthometric_height_m=H,
        egm96_bilinear_geoid_m=N,srtm_bilinear_ellipsoidal_height_m=demh,apex_minus_dem_height_m=h-demh,
        differential_slant_range_secondary_minus_master_m_by_height=differences,
        geometric_phase_magnitude_factor_rad_per_m=factor,differential_phase_height_derivative_rad_per_m=derivative1,
        signed_phase_factor_times_survey_minus_dem_differential_range_rad=(differences[str(h)]-differences[str(demh)])*factor,
        input_sha256={str(p):sha(p) for p in paths},
        limitations=['2019 apex uses retained 2023 survey plus assumed common GRAS velocity; not an independent 2019 measurement.',
        'Bilinear SRTM/EGM96 diagnostic differs from SNAP bicubic implementation; not a reconstruction of native topo-band correction.',
        'Fixed latitude/longitude with height changes and separately solved zero-Doppler epochs; not a same-SAR-pixel height inversion.',
        'Phase factor sign is defined by differential geometric range only, not calibrated to native interferogram convention; no correction applied.',
        'No antenna phase-center calibration, atmospheric transfer or external accuracy acceptance.'])
    out=R/'work/chgeo14';out.mkdir(exist_ok=False);(out/'height-geometry.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps({k:result[k] for k in ('survey_apex_ellipsoidal_height_m','srtm_bilinear_ellipsoidal_height_m','apex_minus_dem_height_m','differential_phase_height_derivative_rad_per_m','signed_phase_factor_times_survey_minus_dem_differential_range_rad')}))
if __name__=='__main__':main()

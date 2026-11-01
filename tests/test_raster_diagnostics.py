import json
import numpy as np
import pytest

from insar_monitor.raster_diagnostics import inspect_raster_aoi_support
from insar_monitor.transfer import IntegrityError


def inputs(tmp_path, signal=None, phase=None):
    def band(name,values):
        path=tmp_path/(name+'.img')
        values=np.asarray(values,dtype='<f4');values.tofile(path)
        path.with_suffix('.hdr').write_text(f'ENVI\nlines = {values.shape[0]}\nsamples = {values.shape[1]}\nbands = 1\ndata type = 4\ninterleave = bsq\nheader offset = 0\nbyte order = 0\n')
        return path
    grid=tmp_path/'grid.json'
    grid.write_text(json.dumps(dict(aoi={'type':'Polygon','coordinates':[[[0,0],[.01,0],[.01,.02],[0,.02],[0,0]]]},
                                   crs=4326,geotransform=[0,.01,0,0,0,.01])))
    return band('signal',[[1,1],[0,1]] if signal is None else signal),grid,band('phase',[[0,3],[2,4]] if phase is None else phase)


def test_numeric_zero_phase_is_preserved_and_zero_amplitude_is_separate(tmp_path):
    signal,grid,phase=inputs(tmp_path)
    result=inspect_raster_aoi_support(signal,grid,phase_band=phase)
    assert result['aoi_pixel_centres']==2
    assert result['outside_aoi_pixel_centres']==2
    assert result['inside_signal_present']==1
    assert result['inside_zero_complex_amplitude']==1
    assert result['phase_numeric_support']==dict(signal_present_finite=1,signal_present_nonfinite=0,
        signal_present_numeric_zero=1,zero_amplitude_finite_phase=1,
        signal_present_nodata=0,signal_present_usable_numeric=1)
    assert result['scientific_validation']=='NOT_VALIDATED'
    assert len(result['evidence_sha256'])==5


@pytest.mark.parametrize('value',[float('nan'),-1,255,.5])
def test_undefined_flag_is_not_treated_as_valid_or_zero(tmp_path,value):
    signal,grid,_=inputs(tmp_path,signal=[[value,1],[0,1]])
    with pytest.raises(IntegrityError,match='binary'):
        inspect_raster_aoi_support(signal,grid)


def test_supported_nonfinite_phase_counted_without_scientific_promotion(tmp_path):
    signal,grid,phase=inputs(tmp_path,phase=[[float('nan'),0],[0,0]])
    report=inspect_raster_aoi_support(signal,grid,phase_band=phase)
    assert report['phase_numeric_support']['signal_present_nonfinite']==1


def test_shape_mismatch_rejected(tmp_path):
    signal,grid,phase=inputs(tmp_path,phase=[[1,2]])
    with pytest.raises(IntegrityError,match='dimensions'):
        inspect_raster_aoi_support(signal,grid,phase_band=phase)


def test_unknown_grid_fields_rejected(tmp_path):
    signal,grid,_=inputs(tmp_path)
    document=json.loads(grid.read_text());document['assume_valid']=True
    grid.write_text(json.dumps(document))
    with pytest.raises(IntegrityError,match='exactly'):
        inspect_raster_aoi_support(signal,grid)


def test_cli_writes_real_diagnostic_report(tmp_path,monkeypatch):
    from insar_monitor.cli import main
    signal,grid,phase=inputs(tmp_path);output=tmp_path/'report.json'
    monkeypatch.setattr('sys.argv',['insar-monitor','inspect-raster-aoi-support',str(signal),str(grid),
                                  '--phase-band',str(phase),'--output',str(output)])
    main()
    assert json.loads(output.read_text())['inside_signal_present']==1


def georeference(signal,grid,phase):
    from pyproj import CRS
    document=json.loads(grid.read_text())
    document.update(crs='EPSG:32636',geotransform=[342000.,10.,0.,5580000.,0.,-10.])
    grid.write_text(json.dumps(document))
    # Fractional, one-based reference pixel; same top-left origin as declaration.
    text='\nmap info = {UTM,2.5,3.0,342015,5579980,10,10,36,North,World Geodetic System 1984,units=Meters}\n'
    text+='coordinate system string = {'+CRS.from_epsg(32636).to_wkt()+'}\n'
    for p in (signal,phase):
        h=p.with_suffix('.hdr');h.write_text(h.read_text(encoding='utf-8')+text,encoding='utf-8')


def test_fractional_tiepoint_matches_declared_origin(tmp_path):
    signal,grid,phase=inputs(tmp_path);georeference(signal,grid,phase)
    report=inspect_raster_aoi_support(signal,grid,phase_band=phase,require_georeferencing=True)
    assert report['grid_alignment']=='ENVI_HEADER_GRIDS_MATCH_DECLARATION'


@pytest.mark.parametrize('defect',['pixel_shift','half_pixel_shift','crs','rotation','missing_phase','bad_zone','duplicate','nonfinite'])
def test_same_dimensions_cannot_hide_bad_georeferencing(tmp_path,defect):
    signal,grid,phase=inputs(tmp_path);georeference(signal,grid,phase)
    h=phase.with_suffix('.hdr');text=h.read_text(encoding='utf-8')
    if defect=='pixel_shift':text=text.replace('342015','342025')
    elif defect=='half_pixel_shift':text=text.replace('342015','342020')
    elif defect=='crs':
        document=json.loads(grid.read_text());document['crs']='EPSG:32635';grid.write_text(json.dumps(document))
    elif defect=='rotation':text=text.replace('units=Meters}','units=Meters,rotation=1}')
    elif defect=='missing_phase':text=text.split('map info =')[0]
    elif defect=='bad_zone':text=text.replace(',36,North',',35,North')
    elif defect=='duplicate':text+='map info = {UTM,1,1,0,0,10,10,36,North,World Geodetic System 1984,units=Meters}\n'
    else:text=text.replace('342015','nan')
    h.write_text(text,encoding='utf-8')
    with pytest.raises(IntegrityError):
        inspect_raster_aoi_support(signal,grid,phase_band=phase,require_georeferencing=True)


def test_declared_only_legacy_mode_is_explicit_and_strict_mode_refuses(tmp_path):
    signal,grid,phase=inputs(tmp_path)
    assert inspect_raster_aoi_support(signal,grid)['grid_alignment']=='CALLER_DECLARED_NOT_VERIFIED'
    with pytest.raises(IntegrityError,match='required'):
        inspect_raster_aoi_support(signal,grid,require_georeferencing=True)


@pytest.mark.parametrize('sentinel',[-1,255,float('nan')])
def test_explicit_nodata_is_separate_from_zero_amplitude(tmp_path,sentinel):
    signal,grid,_=inputs(tmp_path,signal=[[sentinel,1],[0,sentinel]])
    report=inspect_raster_aoi_support(signal,grid,signal_nodata=sentinel)
    assert report['inside_signal_nodata']==1
    assert report['outside_signal_nodata']==1
    assert report['inside_zero_complex_amplitude']==1
    assert report['inside_signal_present']==0
    assert 'INCOMPLETE' in report['status']
    json.dumps(report,allow_nan=False)


def test_header_nodata_is_honoured(tmp_path):
    signal,grid,_=inputs(tmp_path,signal=[[-9999,1],[0,1]])
    h=signal.with_suffix('.hdr');h.write_text(h.read_text()+'data ignore value = -9999\n')
    assert inspect_raster_aoi_support(signal,grid)['inside_signal_nodata']==1
    with pytest.raises(IntegrityError,match='conflicting'):
        inspect_raster_aoi_support(signal,grid,signal_nodata=-1)


@pytest.mark.parametrize('nodata',[0,1,float('inf'),True])
def test_signal_nodata_cannot_overload_binary_meaning(tmp_path,nodata):
    signal,grid,_=inputs(tmp_path)
    with pytest.raises(IntegrityError,match='NoData'):
        inspect_raster_aoi_support(signal,grid,signal_nodata=nodata)


def test_finite_phase_sentinel_does_not_become_usable_phase(tmp_path):
    signal,grid,phase=inputs(tmp_path,phase=[[-9999,0],[0,0]])
    result=inspect_raster_aoi_support(signal,grid,phase_band=phase,phase_nodata=-9999)
    assert result['phase_numeric_support']['signal_present_finite']==1
    assert result['phase_numeric_support']['signal_present_nodata']==1
    assert result['phase_numeric_support']['signal_present_usable_numeric']==0


def test_zero_phase_nodata_requires_explicit_declaration(tmp_path):
    signal,grid,phase=inputs(tmp_path)
    default=inspect_raster_aoi_support(signal,grid,phase_band=phase)
    explicit=inspect_raster_aoi_support(signal,grid,phase_band=phase,phase_nodata=0)
    assert default['phase_numeric_support']['signal_present_numeric_zero']==1
    assert explicit['phase_numeric_support']['signal_present_numeric_zero']==0
    assert explicit['phase_numeric_support']['signal_present_nodata']==1


def test_gdal_wgs84_map_info_without_units_uses_verified_metric_crs(tmp_path):
    signal,grid,phase=inputs(tmp_path);georeference(signal,grid,phase)
    for p in (signal,phase):
        h=p.with_suffix('.hdr');text=h.read_text(encoding='utf-8')
        h.write_text(text.replace('World Geodetic System 1984,units=Meters','WGS-84'),encoding='utf-8')
    assert inspect_raster_aoi_support(signal,grid,phase_band=phase,require_georeferencing=True)['grid_alignment']=='ENVI_HEADER_GRIDS_MATCH_DECLARATION'


def test_nan_header_nodata_serializes_as_string(tmp_path):
    signal,grid,_=inputs(tmp_path,signal=[[float('nan'),1],[0,1]])
    h=signal.with_suffix('.hdr');h.write_text(h.read_text()+'data ignore value = nan\n')
    report=inspect_raster_aoi_support(signal,grid)
    assert report['signal_nodata']=='NaN'
    assert report['inside_signal_nodata']==1
    json.dumps(report,allow_nan=False)

"""Executable local correction manifests, explicit synthetic fixtures only."""
from io import BytesIO
import hashlib
import json
from pathlib import Path
import zipfile

import numpy as np
import pytest

from insar_monitor.processing import native_sbas_corrections as c
from insar_monitor.processing import native_sbas_corrections_cli as cli
from insar_monitor.processing import native_sbas_io as io

h5py = pytest.importorskip("h5py")
DATES = ("2020-01-01","2020-02-01","2020-03-01")
PAIRS = np.array([[0,1],[0,2],[1,2]])


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def setup(tmp_path, arrays, *, observations=None, dates=DATES, pairs=PAIRS, method="import-los-delay", **overrides):
    if observations is None:
        observations = np.arange(len(pairs)*6,dtype=float).reshape(len(pairs),2,3)/100
    target = io.create_native_stack(tmp_path/"target.h5",dates,pairs,observations,
        np.ones(observations.shape,bool),time_basis="UTC_DATE")
    source = tmp_path/"source.npz"
    np.savez(source,dates=np.array(dates,dtype="S40"),**arrays)
    document = dict(schema=cli.BUILD_SCHEMA,method=method,target_stack=target.name,
        target_stack_sha256=sha(target),input_file=source.name,input_sha256=sha(source),
        grid_binding="exact_target_grid",model="explicit_synthetic_test_model",effect_id="troposphere-total",
        uncertainty="unknown",input_format="npz",domain="epoch",kind="troposphere",
        los_positive="toward_satellite",value_role="contamination_to_subtract")
    document.update(overrides)
    path = tmp_path/"manifest.json"
    path.write_text(json.dumps(document))
    return path,target,source,document


def test_import_builder_and_command_create_bound_correction(tmp_path,capsys):
    values = -np.arange(18,dtype=float).reshape(3,2,3)/100
    manifest,target,source,document = setup(tmp_path,dict(values_m=values,valid=np.ones(values.shape,bool)))
    output = tmp_path/"result.h5"
    assert cli.main([str(manifest),str(output)]) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["status"] == "CORRECTION_FIELD_CREATED"
    assert receipt["scientific_validation"] is False
    assert receipt["sha256"] == sha(output)
    with io.StackReader(target) as base,c.CorrectionReader(output,dates=base.dates,pairs=base.pairs,
            shape=base.shape,target_stack_sha256=sha(target),grid_id=c.correction_grid_id(sha(target),base.shape)) as field:
        tile = field.read_tile(0,2,(0,0))
        expected = np.stack([(values[j]-values[i])-(values[j,0,0]-values[i,0,0]) for i,j in PAIRS])
        np.testing.assert_allclose(tile["correction_ifg_m"],expected,atol=2e-16)
        assert field.source_sha256 == sha(source)


def test_zenith_builder_maps_actual_supplied_field_and_variance(tmp_path):
    delay = np.full((3,2,3),2.)
    manifest,target,source,document = setup(tmp_path,dict(zenith_delay_m=delay,incidence_rad=np.full((2,3),np.pi/3),
        variance_m2=np.full(delay.shape,.04),valid=np.ones(delay.shape,bool)),method="zenith",
        uncertainty="independent_external_variance")
    result = cli.build_correction_from_manifest(manifest,tmp_path/"zenith.h5")
    with h5py.File(result["output"]) as field:
        np.testing.assert_allclose(field["correction"][:],-4)
        np.testing.assert_allclose(field["variance"][:],.16)


def test_ionosphere_builder_requires_actual_subbands_and_uncertainty_scope(tmp_path):
    fl,fh,f0 = 1.2e9,1.3e9,1.25e9
    low = np.full((3,2,3),2e-9*fl+4e9/fl)
    high = np.full(low.shape,2e-9*fh+4e9/fh)
    manifest,_,_,_ = setup(tmp_path,dict(low_phase_rad=low,high_phase_rad=high,pairs=PAIRS,valid=np.ones(low.shape,bool)),
        method="ionosphere",domain="ifgram",uncertainty="estimated_from_observations",effect_id="ionosphere",
        parameters=dict(low_frequency_hz=fl,high_frequency_hz=fh,center_frequency_hz=f0,
            phase_convention="isce-reference-times-conjugate-secondary",ambiguity_status="common_unwrapped_cycles_verified",
            max_amplification=100))
    receipt = cli.build_correction_from_manifest(manifest,tmp_path/"ionosphere.h5")
    with h5py.File(receipt["output"]) as field:
        np.testing.assert_allclose(field["correction"][:],-299792458/(4*np.pi*f0)*4e9/f0,atol=1e-14)
        assert field.attrs["UNCERTAINTY"] == "estimated_from_observations"


def test_dem_builder_fits_target_observations_and_preserves_reference(tmp_path):
    dates = (*DATES,"2020-04-01")
    pairs = np.array([[0,1],[0,2],[0,3],[1,2],[1,3],[2,3]])
    baseline = np.array([0.,100.,-50.,80.])
    time = np.array([0.,1.,2.,3.])
    g = (baseline[pairs[:,1]]-baseline[pairs[:,0]])/800000/np.sin(.6)
    dt = time[pairs[:,1]]-time[pairs[:,0]]
    height_error = np.arange(6).reshape(2,3)*10.
    velocity = np.arange(6).reshape(2,3)*.001
    data = g[:,None,None]*height_error + dt[:,None,None]*velocity + .02
    manifest,_,_,_ = setup(tmp_path,dict(perpendicular_baseline_m=baseline,slant_range_m=np.array(800000.),
        incidence_rad=np.array(.6),deformation_design=time[:,None]),observations=data,dates=dates,pairs=pairs,
        method="dem-error",domain="ifgram",uncertainty="estimated_from_observations",effect_id="dem_error",
        spatial_reference_pixel=[0,0],parameters=dict(baseline_convention="g_equals_positive_bperp_over_range_sin_incidence"))
    receipt = cli.build_correction_from_manifest(manifest,tmp_path/"dem.h5")
    with h5py.File(receipt["output"]) as field:
        np.testing.assert_allclose(field["correction"][:],g[:,None,None]*height_error,atol=1e-15)
        assert np.all(field["valid"][:])
        assert field.attrs["REF_X"] == 0
    assert receipt["diagnostics"]["fit_status_counts"] == {"SOLVED":5}


def test_orbital_builder_uses_explicit_stable_mask_in_target_stack(tmp_path):
    y,x = np.mgrid[0:4,0:5]
    plane = x*.01-y*.02
    data = np.stack([plane*.5+.1,plane+.2,plane*.5+.1])
    manifest,_,_,_ = setup(tmp_path,dict(x_m=x*100.,y_m=y*100.,stable_mask=np.ones(x.shape,bool)),
        observations=data,method="orbital-ramp",domain="ifgram",uncertainty="estimated_from_observations",
        effect_id="orbital_ramp",spatial_reference_pixel=[0,0],parameters=dict(order=1))
    receipt = cli.build_correction_from_manifest(manifest,tmp_path/"ramp.h5")
    with h5py.File(receipt["output"]) as field:
        np.testing.assert_allclose(field["correction"][:],np.stack([plane*.5,plane,plane*.5]),atol=1e-14)


def test_actual_los_hdf5_import_requires_exact_dates_crop_and_explicit_sign(tmp_path):
    manifest,target,source,document = setup(tmp_path,dict(values_m=np.zeros((3,2,3)),valid=np.ones((3,2,3),bool)))
    weather = tmp_path/"actual-format.h5"
    values = -3-np.arange(3*4*6).reshape(3,4,6)/1000
    with h5py.File(weather,"w") as out:
        out.attrs["UNIT"]="m"
        out["date"] = np.array(["20200101","20200201","20200301"],dtype="S8")
        out["timeseries"] = values
    document.update(input_file=weather.name,input_sha256=sha(weather),input_format="mintpy_los_h5",source_crop_yx=[1,3,2,5])
    manifest.write_text(json.dumps(document))
    receipt = cli.build_correction_from_manifest(manifest,tmp_path/"import.h5")
    with h5py.File(receipt["output"]) as field:
        np.testing.assert_array_equal(field["correction"][:],values[:,1:3,2:5])
    document.pop("los_positive")
    manifest.write_text(json.dumps(document))
    with pytest.raises(c.CorrectionError,match="CORRECTION_SIGN_REQUIRED"):
        cli.build_correction_from_manifest(manifest,tmp_path/"bad.h5")


@pytest.mark.parametrize("key,value,code",[("input_sha256","0"*64,"HASH_MISMATCH"),
    ("target_stack_sha256","0"*64,"HASH_MISMATCH"),("grid_binding","auto","GRID_DECLARATION")])
def test_builder_cannot_infer_or_override_bindings(tmp_path,key,value,code):
    manifest,_,_,document = setup(tmp_path,dict(values_m=np.zeros((3,2,3)),valid=np.ones((3,2,3),bool)))
    document[key]=value
    manifest.write_text(json.dumps(document))
    with pytest.raises(c.CorrectionError,match=code):
        cli.build_correction_from_manifest(manifest,tmp_path/"bad.h5")
    assert not (tmp_path/"bad.h5").exists()


def test_malicious_npy_shape_rejected_before_array_allocation(tmp_path):
    manifest,_,source,document = setup(tmp_path,dict(values_m=np.zeros((3,2,3)),valid=np.ones((3,2,3),bool)))
    header = BytesIO()
    np.lib.format.write_array_header_1_0(header,dict(descr="<f8",fortran_order=False,shape=(10**12,)))
    with zipfile.ZipFile(source,"w") as z:
        z.writestr("values_m.npy",header.getvalue())
    document["input_sha256"]=sha(source)
    manifest.write_text(json.dumps(document))
    with pytest.raises(c.CorrectionError,match="CORRECTION_NPZ_BYTE_LIMIT"):
        cli.build_correction_from_manifest(manifest,tmp_path/"bad.h5")


def test_builder_reports_missing_data_as_blocked_not_zero_correction(tmp_path,capsys):
    manifest,_,_,_ = setup(tmp_path,dict(valid=np.ones((3,2,3),bool)),method="zenith")
    assert cli.main([str(manifest),str(tmp_path/"bad.h5")]) == 2
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["status"] == "BLOCKED"
    assert receipt["reason_code"] == "CORRECTION_INPUT_MISSING"
    assert not (tmp_path/"bad.h5").exists()

"""Independent pipeline review using explicitly synthetic local SAFE fixtures."""
from pathlib import Path
import json

import numpy as np
import pytest

from isce2_s1.errors import CancelledError, ProcessingError
from isce2_s1.geometry import RegularDEM
from isce2_s1.pipeline import PairConfig, process_pair
from isce2_s1.runtime import CancellationToken

from fixtures import DEFAULT_TIME, make_safe


@pytest.fixture
def pair_inputs(tmp_path):
    reference = make_safe(tmp_path/'reference', start_time=DEFAULT_TIME)
    secondary = make_safe(tmp_path/'secondary', start_time=DEFAULT_TIME+12*86400)
    coordinate = np.linspace(-10, 10, 81)
    dem = RegularDEM(coordinate, coordinate, np.zeros((81, 81)))
    return reference, secondary, dem


def _config(**kwargs):
    return PairConfig(coregistration='geometry', looks=(1, 1), tile_rows=16,
                      unwrap=True, **kwargs)


def test_synthetic_twelve_day_pair_has_explicit_scientific_boundary(pair_inputs, tmp_path):
    result = process_pair(*pair_inputs, tmp_path/'result', config=_config())
    assert result['status'] == 'COMPLETED'
    assert result['reference_date'] == '20240101'
    assert result['secondary_date'] == '20240113'
    assert result['scientific_acceptance'] is False
    assert result['scientific_readiness'] == 'NOT_QUALIFIED'
    qualification=json.loads((tmp_path/'result'/'acceptance.json').read_text())
    assert qualification['reasons'][0]['code']=='QUALIFICATION_POLICY_MISSING'
    products = result['bursts'][0]['products']
    assert products['valid_fraction'] > .7
    assert products['unwrap']['residue_count'] == 0
    assert products['unwrap']['inconsistent_edges'] == 0
    assert products['unwrap']['component_count'] >= 1
    phase = np.load(tmp_path/'result'/products['paths']['unwrapped'], allow_pickle=False)
    coherence = np.load(tmp_path/'result'/products['paths']['coherence'], allow_pickle=False)
    assert np.nanmax(np.abs(phase)) < .01
    assert np.nanmin(coherence) > .99
    assert not (tmp_path/'result'/'run.lock').exists()


def test_tile_partition_does_not_change_products(pair_inputs, tmp_path):
    first = process_pair(*pair_inputs, tmp_path/'first',
                         config=PairConfig(coregistration='geometry', looks=(3, 7), tile_rows=7))
    second = process_pair(*pair_inputs, tmp_path/'second',
                          config=PairConfig(coregistration='geometry', looks=(3, 7), tile_rows=16))
    left, right = first['bursts'][0]['products'], second['bursts'][0]['products']
    for name in ('wrapped', 'coherence', 'valid', 'latitude', 'longitude', 'bperp'):
        a = np.load(tmp_path/'first'/left['paths'][name], allow_pickle=False)
        b = np.load(tmp_path/'second'/right['paths'][name], allow_pickle=False)
        np.testing.assert_allclose(a, b, atol=1e-7, rtol=1e-7, equal_nan=True)


def _track_mappings(monkeypatch):
    handles = []
    original = np.lib.format.open_memmap
    def track(*args, **kwargs):
        result = original(*args, **kwargs)
        handles.append(result._mmap)
        return result
    monkeypatch.setattr(np.lib.format, 'open_memmap', track)
    return handles


def test_success_explicitly_releases_memory_maps(pair_inputs, tmp_path, monkeypatch):
    handles = _track_mappings(monkeypatch)
    process_pair(*pair_inputs, tmp_path/'result', config=_config())
    assert handles
    assert all(handle.closed for handle in handles), 'Explicit closure is needed for Windows output moves and retries'


def test_cancellation_persists_failure_state_and_releases_maps(pair_inputs, tmp_path, monkeypatch):
    handles = _track_mappings(monkeypatch)
    token = CancellationToken()
    def progress(event):
        if event['stage'] == 'resampling':
            token.cancel()
    with pytest.raises(CancelledError):
        process_pair(*pair_inputs, tmp_path/'cancelled', config=_config(),
                     progress=progress, cancelled=token)
    manifest = json.loads((tmp_path/'cancelled'/'manifest.json').read_text())
    assert manifest['status'] == 'CANCELLED'
    assert manifest['scientific_acceptance'] is False
    assert not (tmp_path/'cancelled'/'run.lock').exists()
    assert handles
    assert all(handle.closed for handle in handles)


def test_setup_exception_cannot_leave_stale_output_lock(pair_inputs, tmp_path, monkeypatch):
    import isce2_s1.pipeline as pipeline
    def broken_environment():
        raise RuntimeError('Injected environment-record failure')
    monkeypatch.setattr(pipeline, 'environment_record', broken_environment)
    with pytest.raises(RuntimeError, match='Injected'):
        process_pair(*pair_inputs, tmp_path/'broken', config=_config())
    assert not (tmp_path/'broken'/'run.lock').exists()


def test_input_change_during_processing_is_rejected(pair_inputs, tmp_path):
    reference, secondary, dem = pair_inputs
    changed = False
    def progress(event):
        nonlocal changed
        if event['stage'] == 'resampling' and not changed:
            manifest = reference/'manifest.safe'
            manifest.write_bytes(manifest.read_bytes()+b'\n')
            changed = True
    with pytest.raises(ProcessingError, match='INPUT_CHANGED'):
        process_pair(reference, secondary, dem, tmp_path/'changed', config=_config(), progress=progress)
    manifest = json.loads((tmp_path/'changed'/'manifest.json').read_text())
    assert manifest['status'] == 'FAILED'
    assert manifest['error']['code'] == 'INPUT_CHANGED'
    assert not (tmp_path/'changed'/'run.lock').exists()


def test_slices_of_one_pass_are_not_admitted_as_repeat_epochs(tmp_path):
    from isce2_s1.coregistration import validate_pair
    from isce2_s1.safe import read_safe
    # Different SAFE timestamp IDs alone cannot establish independent epochs.
    reference = make_safe(tmp_path/'first_slice', start_time=DEFAULT_TIME)
    adjacent = make_safe(tmp_path/'next_slice', start_time=DEFAULT_TIME+1.)
    a = read_safe(reference, swath='IW2', polarization='VV')
    b = read_safe(adjacent, swath='IW2', polarization='VV')
    with pytest.raises(ProcessingError):
        validate_pair(a, b)


def test_perpendicular_baseline_uses_upstream_scalar_triple_sign():
    """Independent official topsStack computeBaseline scalar-triple convention."""
    from types import SimpleNamespace
    from isce2_s1.coregistration import Mapping, mapping_geometry
    from isce2_s1.geometry import A, llh_to_ecef
    from isce2_s1.orbit import Orbit
    t = np.array([-30., -10, 10, 30])
    p = np.column_stack((np.full(4, A+700000), t*7500, np.zeros(4)))
    v = np.tile([0., 7500., 0.], (4, 1))
    reference = SimpleNamespace(orbit=Orbit(t, p, v))
    secondary = SimpleNamespace(orbit=Orbit(t, p+[0., 0., 50.], v))
    xyz = llh_to_ecef(np.array([[-5.]]), np.array([[0.]]), 0.)
    times = np.zeros((1, 1))
    rp, rv = reference.orbit.interpolate(times)
    sp, _ = secondary.orbit.interpolate(times)
    ref_range = np.linalg.norm(xyz-rp, axis=-1)
    sec_range = np.linalg.norm(xyz-sp, axis=-1)
    mapping = Mapping(times, times, xyz, times, ref_range, times, sec_range,
                      times, times, np.ones((1, 1), bool), np.zeros((1, 1)))
    actual = mapping_geometry(reference, secondary, mapping)['bperp']
    baseline = sp-rp
    outward = (xyz-rp)/ref_range[..., None]
    direction = np.sign(np.sum(np.cross(xyz-rp, baseline)*rv, axis=-1))
    parallel = np.sum(baseline*outward, axis=-1)
    expected = direction*np.sqrt(np.sum(baseline*baseline, axis=-1)-parallel**2)
    assert expected[0, 0] > 0
    np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-10)


def test_stack_edge_removes_difference_of_master_geometries(tmp_path):
    from isce2_s1.stack import _form_edge
    # Analytic propagation phases for three epochs sharing one master grid.
    rows, cols = np.indices((12, 17))
    common = .2*rows+.3*cols
    geom_a, geom_b = .7+.03*rows, -1.1+.02*cols
    displacement_a, displacement_b = .14, -.22
    signal_a = np.exp(1j*(common-geom_a+displacement_a)).astype(np.complex64)
    signal_b = np.exp(1j*(common-geom_b+displacement_b)).astype(np.complex64)
    mask_a, mask_b = np.ones(rows.shape, bool), np.ones(rows.shape, bool)
    mask_a[1, 2], mask_b[4, 5] = False, False
    def save_group(folder, fields):
        folder.mkdir()
        result = {}
        for key, value in fields.items():
            path = folder/(key+'.npy')
            np.save(path, value, allow_pickle=False)
            result[key] = path
        return result
    a = save_group(tmp_path/'a', {'slc':signal_a, 'valid':mask_a,
        'geometric_phase':geom_a, 'bperp':np.full(rows.shape, 10.)})
    b = save_group(tmp_path/'b', {'slc':signal_b, 'valid':mask_b,
        'geometric_phase':geom_b, 'bperp':np.full(rows.shape, 17.)})
    geometry = save_group(tmp_path/'geometry', {'latitude':45.+rows*.0001,
        'longitude':20.+cols*.0001, 'height':np.ones(rows.shape)*100,
        'incidenceAngle':np.ones(rows.shape)*35, 'azimuthAngle':np.ones(rows.shape)*100})
    _form_edge(a, b, geometry, tmp_path/'edge', PairConfig(tile_rows=5))
    valid = np.load(tmp_path/'edge'/'valid.npy').astype(bool)
    np.testing.assert_array_equal(valid, mask_a & mask_b)
    ifg = np.load(tmp_path/'edge'/'interferogram.npy')
    np.testing.assert_allclose(ifg[valid], np.exp(1j*(displacement_a-displacement_b)), atol=1e-6)
    np.testing.assert_allclose(np.load(tmp_path/'edge'/'bperp.npy')[valid], 7)
    np.testing.assert_allclose(np.load(tmp_path/'edge'/'latitude.npy')[valid], (45.+rows*.0001)[valid])

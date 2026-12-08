"""Synthetic geographic support estimates, never real phase/coverage evidence."""
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from insar_monitor.safe_support import (
    _sample_aoi, _locate, _annotation_support, inspect_multiburst_pair_aoi_support,
    inspect_multiburst_safe_aoi_support, inspect_multiburst_stack_aoi_support,
)
from insar_monitor.transfer import IntegrityError


def rectangle(west=30.002, south=50.002, east=30.008, north=50.008):
    return {'type': 'Polygon', 'coordinates': [[
        [west, south], [east, south], [east, north], [west, north], [west, south]] ]}


def annotation(invalid_row=None):
    root = ET.fromstring('''<product><imageAnnotation><imageInformation>
        <azimuthTimeInterval>1</azimuthTimeInterval></imageInformation></imageAnnotation>
        <swathTiming><linesPerBurst>6</linesPerBurst><burstList count="2"/></swathTiming>
        <geolocationGrid><geolocationGridPointList count="9"/></geolocationGrid></product>''')
    origin = datetime(2021, 1, 1, tzinfo=timezone.utc)
    for offset in [0, 5]:
        burst = ET.SubElement(root.find('swathTiming/burstList'), 'burst')
        ET.SubElement(burst, 'azimuthTime').text = (origin + timedelta(seconds=offset)).isoformat()
        values = [-1 if row == invalid_row and offset == 0 else 0 for row in range(6)]
        ET.SubElement(burst, 'firstValidSample', count='6').text = ' '.join(map(str, values))
        ET.SubElement(burst, 'lastValidSample', count='6').text = ' '.join(
            str(-1 if value == -1 else 10) for value in values)
    for line, time in [(0, 0), (6, 5), (12, 10)]:
        for pixel in [0, 5, 10]:
            point = ET.SubElement(root.find('geolocationGrid/geolocationGridPointList'), 'geolocationGridPoint')
            for key, value in {
                'line': line, 'pixel': pixel, 'latitude': 50 + time * .001,
                'longitude': 30 + pixel * .001,
                'azimuthTime': (origin + timedelta(seconds=time)).isoformat(),
            }.items():
                ET.SubElement(point, key).text = str(value)
    return root


def geolocated_safe(tmp_path, day='2020-01-01'):
    from datetime import timedelta
    from test_safe_validation_m02 import multi_fixture
    from m02_helpers import refresh_manifest, write_safe
    from xml.etree import ElementTree as ET

    source, expected = multi_fixture(tmp_path / 'source', day=day)
    files = {path.relative_to(source).as_posix(): path.read_bytes()
             for path in source.rglob('*') if path.is_file()}
    root = ET.fromstring(files['annotation/synthetic.xml'])
    grid = root.find('geolocationGrid/geolocationGridPointList')
    grid.clear()
    origin = datetime.fromisoformat(f'{day}T01:01:01+00:00')
    for line, seconds in ((0, 0), (6, 1.5), (12, 3)):
        for pixel, longitude in ((0, 30.0), (4, 30.004), (7, 30.007)):
            point = ET.SubElement(grid, 'geolocationGridPoint')
            values = {
                'line': line, 'pixel': pixel, 'latitude': 50 + seconds * .001,
                'longitude': longitude, 'height': 100,
                'azimuthTime': (origin + timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%S.%f'),
            }
            for key, value in values.items():
                ET.SubElement(point, key).text = str(value)
    grid.set('count', '9')
    files['annotation/synthetic.xml'] = ET.tostring(root)
    refresh_manifest(files)
    return write_safe(tmp_path / 'ready', files), expected


def inspect(root, aoi=None, spacing=25):
    samples, projector, _ = _sample_aoi(aoi or rectangle(), spacing)
    return _annotation_support(root, samples, projector)


def test_actual_aoi_shape_and_holes_determine_sampling_not_bbox():
    aoi = rectangle()
    aoi['coordinates'].append(rectangle(30.003, 50.003, 30.007, 50.007)['coordinates'][0])
    full, _, _ = _sample_aoi(rectangle(), 25)
    with_hole, _, _ = _sample_aoi(aoi, 25)
    assert 0 < len(with_hole) < len(full)


def test_missing_safe_cannot_return_a_successful_annotation_coverage_estimate():
    from pathlib import Path
    from m02_helpers import scene
    first = scene()
    later = first.model_copy(update={'acquired_at': first.acquired_at + timedelta(days=6)})
    with pytest.raises(IntegrityError, match='real .SAFE directory'):
        inspect_multiburst_pair_aoi_support(
            Path('missing-reference.SAFE'), Path('missing-secondary.SAFE'),
            [first, first], [later, later], rectangle(),
        )


def test_pair_aoi_support_intersects_python_list_masks(monkeypatch):
    from insar_monitor import safe_support

    monkeypatch.setattr(
        safe_support, '_bounded_aoi_sample_grid',
        lambda aoi, spacing: (np.zeros((2, 2)), object(), {'sampled_aoi_centres': 2}),
    )
    monkeypatch.setattr(
        safe_support, 'validate_multiburst_pair',
        lambda *args, **kwargs: {'reference': {}, 'secondary': {}},
    )

    def inspect_samples(directory, samples, projector, sampling, structural, settings):
        support = {'reference': [True, False], 'secondary': [True, True]}[str(directory)]
        return {'aoi_support': {'sampling': sampling}}, support

    monkeypatch.setattr(safe_support, '_inspect_multiburst_safe_aoi_samples', inspect_samples)
    result = inspect_multiburst_pair_aoi_support(
        'reference', 'secondary', [], [], rectangle(), spacing_m=20,
    )

    assert result['aoi_support']['pair_common_valid_support_centres'] == 1
    assert result['aoi_support']['pair_common_valid_support_sample_fraction'] == .5


def test_pair_aoi_support_rejects_changed_sampling_grid(monkeypatch):
    from insar_monitor import safe_support

    monkeypatch.setattr(
        safe_support, '_bounded_aoi_sample_grid',
        lambda aoi, spacing: (np.zeros((2, 2)), object(), {'sampled_aoi_centres': 2}),
    )
    monkeypatch.setattr(
        safe_support, 'validate_multiburst_pair',
        lambda *args, **kwargs: {'reference': {}, 'secondary': {}},
    )
    monkeypatch.setattr(
        safe_support, '_inspect_multiburst_safe_aoi_samples',
        lambda directory, *args: ({'aoi_support': {'sampling': {}}},
                                  [True, False] if str(directory) == 'reference' else [True]),
    )

    with pytest.raises(IntegrityError, match='sampling grid changed'):
        inspect_multiburst_pair_aoi_support(
            'reference', 'secondary', [], [], rectangle(), spacing_m=20,
        )


@pytest.mark.parametrize('spacing', [0, -1, float('nan'), float('inf'), True, 1001])
def test_invalid_sampling_spacing_is_rejected(spacing):
    with pytest.raises(ValueError, match='spacing'):
        _sample_aoi(rectangle(), spacing)


def test_work_bound_and_empty_sampling_cannot_claim_complete_coverage():
    with pytest.raises(ValueError, match='250000'):
        _sample_aoi(rectangle(), .1)
    with pytest.raises(ValueError, match='no sampling centres'):
        _sample_aoi(rectangle(30, 50, 30.000001, 50.000001), 100)


def test_piecewise_affine_inverse_and_outside_grid_have_no_extrapolation():
    triangle = np.array([[0, 0, 0, 0], [0, 10, 10, 0], [10, 0, 0, 10]], dtype=float)
    coordinates, located = _locate(np.array([[2, 3], [9, 9]], dtype=float), [triangle])
    assert located.tolist() == [True, False]
    assert coordinates[0] == pytest.approx([3, 2])
    assert np.isnan(coordinates[1]).all()


def test_sampled_aoi_has_valid_support_using_time_not_concatenated_line():
    report, supported = inspect(annotation())
    assert supported.all()
    assert report['valid_support_sample_fraction'] == 1
    assert report['unlocated_centres'] == 0
    assert report['multiple_burst_support_centres'] > 0
    assert sum(report['per_burst_valid_support_centres']) > report['sampled_centres']


def test_internal_invalid_row_is_a_hole_even_inside_geolocation_footprint():
    report, supported = inspect(annotation(invalid_row=3))
    assert report['unlocated_centres'] == 0
    assert 0 < supported.sum() < report['sampled_centres']
    assert report['located_without_valid_support_centres'] > 0


def test_multiburst_safe_aoi_support_reads_real_complex_samples_at_valid_centres(tmp_path, monkeypatch):
    from insar_monitor import safe_support
    from insar_monitor.download_config import DownloadSettings

    root, expected = geolocated_safe(tmp_path)
    aoi = rectangle(30.001, 50.0002, 30.006, 50.0011)
    calls = []
    original = safe_support.inspect_complex_tiff

    def record_reads(path, width, height, locations):
        calls.append((width, height, list(locations)))
        return original(path, width, height, locations)

    monkeypatch.setattr(safe_support, 'inspect_complex_tiff', record_reads)
    result, supported = inspect_multiburst_safe_aoi_support(
        root, expected, aoi, spacing_m=20,
        settings=DownloadSettings(reserve_free_bytes=0, max_unpacked_bytes=1024**2))
    report = result['aoi_support']
    assert result['status'] == 'MULTIBURST_SAFE_AOI_SAMPLE_SUPPORT_CHECKED_NOT_INSAR_READY'
    assert report['valid_support_centres'] > 0
    assert report['finite_complex_samples_read'] == sum(supported)
    assert report['nonzero_complex_samples_read'] == report['finite_complex_samples_read']
    assert calls and len(calls[0][2]) == sum(supported)
    assert all(0 <= row < calls[0][1] and 0 <= col < calls[0][0]
               for row, col in calls[0][2])
    assert result['scientific_readiness'] == 'NOT_VALIDATED'


def test_stack_support_intersects_actual_sampled_coverage_across_every_epoch(tmp_path):
    from insar_monitor.download_config import DownloadSettings

    reference, reference_bursts = geolocated_safe(tmp_path / 'reference')
    secondary, secondary_bursts = geolocated_safe(tmp_path / 'secondary', day='2020-01-13')
    result = inspect_multiburst_stack_aoi_support(
        [reference, secondary], [reference_bursts, secondary_bursts],
        rectangle(30.001, 50.0002, 30.006, 50.0011), spacing_m=20,
        settings=DownloadSettings(reserve_free_bytes=0, max_unpacked_bytes=1024**2))
    assert result['status'] == 'MULTIBURST_STACK_AOI_SAMPLE_SUPPORT_CHECKED_NOT_INSAR_READY'
    assert result['epoch_count'] == 2
    assert result['common_valid_support_centres'] > 0
    assert result['common_valid_support_sample_fraction'] > 0
    assert all(epoch['aoi_support']['finite_complex_samples_read'] > 0
               for epoch in result['epochs'])


def test_multidate_runner_requires_sampled_iq_support_to_meet_prepared_aoi_threshold(tmp_path):
    from insar_monitor.multiburst_runner import MultiBurstExecutionError, _inspect_stack_epoch_aoi_support
    from insar_monitor.download_config import DownloadSettings
    from test_multiburst import two_epoch_two_burst_plan

    root, expected = geolocated_safe(tmp_path)
    plan = two_epoch_two_burst_plan()
    plan['query']['aoi'] = rectangle(30.001, 50.0002, 30.006, 50.0011)
    for product in plan['burst_products']:
        product['footprint'] = plan['query']['aoi']
    plan['query']['stack_policy']['min_coverage_fraction'] = .1
    from m02_helpers import rehash
    rehash(plan)
    report, support = _inspect_stack_epoch_aoi_support(
        root, expected, plan, DownloadSettings(reserve_free_bytes=0, max_unpacked_bytes=1024**2))
    assert sum(support) > 0
    assert report['aoi_support']['finite_complex_samples_read'] == sum(support)

    plan['query']['stack_policy']['min_coverage_fraction'] = 1.0
    with pytest.raises(MultiBurstExecutionError, match='below the prepared AOI threshold'):
        _inspect_stack_epoch_aoi_support(
            root, expected, plan,
            DownloadSettings(reserve_free_bytes=0, max_unpacked_bytes=1024**2))


def test_aoi_outside_grid_is_unlocated_not_valid():
    report, supported = inspect(annotation(), rectangle(31, 50, 31.006, 50.006))
    assert not supported.any()
    assert report['unlocated_centres'] == report['sampled_centres']
    assert report['located_without_valid_support_centres'] == 0


@pytest.mark.parametrize('defect', ['duplicate', 'missing', 'time', 'fold'])
def test_bad_geolocation_grid_fails_instead_of_silent_repair(defect):
    root = annotation()
    grid = root.find('geolocationGrid/geolocationGridPointList')
    if defect == 'duplicate':
        grid[1].find('pixel').text = grid[0].findtext('pixel')
    elif defect == 'missing':
        grid.remove(grid[1]); grid.set('count', '8')
    elif defect == 'time':
        grid[3].find('azimuthTime').text = grid[0].findtext('azimuthTime')
    else:
        grid[4].find('latitude').text = '49.9'
    with pytest.raises(IntegrityError):
        inspect(root)

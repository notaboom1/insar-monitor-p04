"""Synthetic geographic support estimates, never real phase/coverage evidence."""
from datetime import datetime, timedelta, timezone
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from insar_monitor.safe_support import (
    _sample_aoi, _locate, _annotation_support, inspect_multiburst_pair_aoi_support,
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

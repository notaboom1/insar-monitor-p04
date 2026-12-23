from pathlib import Path
from xml.etree.ElementTree import fromstring, tostring

import pytest

from insar_monitor.stack_footprints import annotation_footprints, owned_safe_path, safe_burst_footprints


def annotation(lines=5, points=None):
    if points is None:
        points=[(y,x,30+x/10,50+y/10) for y in (0,4,9) for x in (0,10)]
    grid=''.join(f'<geolocationGridPoint><line>{y}</line><pixel>{x}</pixel>'
                 f'<longitude>{lon}</longitude><latitude>{lat}</latitude></geolocationGridPoint>'
                 for y,x,lon,lat in points)
    return fromstring(f'<product><swathTiming><linesPerBurst>{lines}</linesPerBurst>'
        '<burstList><burst/><burst/></burstList></swathTiming>'
        f'<geolocationGrid><geolocationGridPointList count="{len(points)}">{grid}'
        '</geolocationGridPointList></geolocationGrid></product>')


def test_bursts_are_separate_and_interpolated():
    bursts=annotation_footprints(annotation())
    assert [b['index'] for b in bursts]==[0,1]
    assert min(p[1] for p in bursts[0]['ring'])==50
    assert max(p[1] for p in bursts[0]['ring'])==pytest.approx(50.4)
    assert min(p[1] for p in bursts[1]['ring'])==pytest.approx(50.5)
    assert max(p[1] for p in bursts[1]['ring'])==pytest.approx(50.9)


def test_incomplete_grid_and_antimeridian_are_rejected():
    with pytest.raises(ValueError):
        annotation_footprints(annotation(points=[(y,x,179 if x else -179,50+y/10)
                                                  for y in (0,4,9) for x in (0,10)]))
    with pytest.raises(ValueError):
        annotation_footprints(annotation(points=[(0,0,30,50),(0,10,31,50),(9,0,30,51)]))


def test_owned_safe_rejects_escape(tmp_path):
    root=tmp_path/'stack';root.mkdir()
    safe=root/'epoch'/'test.SAFE';safe.mkdir(parents=True)
    assert owned_safe_path(str(safe),root)==safe
    other=tmp_path/'other.SAFE';other.mkdir()
    with pytest.raises(ValueError):owned_safe_path(str(other),root)
    with pytest.raises(ValueError):owned_safe_path(str(root/'epoch'/'..'/'..'/'other.SAFE'),root)


def test_selects_only_requested_annotation(tmp_path):
    safe=tmp_path/'scene.SAFE'; directory=safe/'annotation';directory.mkdir(parents=True)
    for swath in ('IW1','IW2'):
        root=annotation()
        root.insert(0,fromstring(f'<adsHeader><swath>{swath}</swath><polarisation>VV</polarisation></adsHeader>'))
        (directory/(swath+'.xml')).write_bytes(tostring(root))
    assert [b['index'] for b in safe_burst_footprints(safe,'IW2','VV')]==[0,1]
    with pytest.raises(ValueError):safe_burst_footprints(safe,'IW3','VV')

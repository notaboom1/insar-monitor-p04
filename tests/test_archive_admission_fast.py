"""Synthetic checks for deferred ZIP TIFF validation and bounded layout reads."""
import struct
import zipfile

import numpy as np
import pytest
import tifffile

from isce2_s1.archive_safe_reader import SafeArchive, archive_verification_session
from isce2_s1.safe import _check_tiff, read_safe
from test_scene import multi_scenes
from test_archive_safe_reader import pack


@pytest.mark.parametrize('big', [False, True])
@pytest.mark.parametrize('order', ['<', '>'])
@pytest.mark.parametrize('method', [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
def test_archive_layout_matches_local_tiff(tmp_path, big, order, method):
    path = tmp_path / 'slc.tiff'
    tifffile.imwrite(path, np.ones((24, 32), np.complex64), byteorder=order,
                     bigtiff=big, rowsperstrip=4, photometric='minisblack')
    archive = tmp_path / 'safe.zip'
    with zipfile.ZipFile(archive, 'w', compression=method) as z:
        z.writestr('x.SAFE/manifest.safe', b'<root/>')
        z.write(path, 'x.SAFE/measurement/slc.tiff')
    member = SafeArchive(archive).member('x.SAFE/measurement/slc.tiff')
    assert _check_tiff(member) == _check_tiff(path)


def test_compressed_admission_defers_full_layout_but_processing_checks_it(tmp_path, monkeypatch):
    from isce2_s1 import safe
    folders, _, _ = multi_scenes(tmp_path, phases=(0., .4), bursts=2, swaths=('IW1',))
    archive = pack(folders[0], tmp_path / 'safe.zip', zipfile.ZIP_DEFLATED)
    original = safe._check_tiff
    calls = []

    def count(path):
        calls.append(1)
        return original(path)

    monkeypatch.setattr(safe, '_check_tiff', count)
    admitted = read_safe(archive, 'IW1', verify_tiff_layout=False)
    assert admitted.bursts and not calls
    verified = read_safe(archive, 'IW1')
    assert verified.bursts and calls
    assert [b.lines for b in admitted.bursts] == [b.lines for b in verified.bursts]


def test_full_layout_is_shared_only_inside_session(tmp_path, monkeypatch):
    from isce2_s1 import archive_safe_reader as reader
    path = tmp_path / 'slc.tiff'
    tifffile.imwrite(path, np.ones((8, 9), np.complex64), photometric='minisblack')
    archive = tmp_path / 'safe.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        z.writestr('x.SAFE/manifest.safe', b'<root/>')
        z.write(path, 'x.SAFE/measurement/slc.tiff')
    calls = []
    parse = reader._archive_tiff_tags

    def count(member):
        calls.append(1)
        return parse(member)

    monkeypatch.setattr(reader, '_archive_tiff_tags', count)
    def inspect():
        return _check_tiff(SafeArchive(archive).member('x.SAFE/measurement/slc.tiff'))
    with archive_verification_session():
        assert inspect() == inspect()
        assert len(calls) == 1
    inspect()
    assert len(calls) == 2

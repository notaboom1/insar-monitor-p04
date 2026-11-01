"""Synthetic test samples only; exact signed component preservation."""
import json
import numpy as np
import struct
import pytest

from m02_helpers import complex_int16_tiff
from insar_monitor import cli
from insar_monitor.sample_equality import (compare_assembled_to_burst_sources,
                                           compare_parent_slc_samples, compare_safe_snap_split_samples)
from insar_monitor.transfer import IntegrityError
from test_cli_m01 import invoke


def sentinel_complex_int16_tiff(path, values, byteorder='<'):
    """Write the Sentinel SAFE complex signed-int16 TIFF layout used here."""
    values = np.asarray(values, dtype=np.int16)
    height, width, components = values.shape
    assert components == 2
    endian = '<' if byteorder == '<' else '>'
    tags = [(256,4,1,width), (257,4,1,height), (258,3,1,32), (259,3,1,1),
            (262,3,1,1), (273,4,height,0), (277,3,1,1), (278,4,1,1),
            (279,4,height,0), (339,3,1,5)]
    offsets_position = 8 + 2 + len(tags)*12 + 4
    counts_position = offsets_position + height*4
    pixel_offset = counts_position + height*4
    data = bytearray(struct.pack(endian+'2sHIH', b'II' if endian == '<' else b'MM', 42, 8, len(tags)))
    for tag, kind, count, value in tags:
        if tag == 273:
            value = offsets_position
        elif tag == 279:
            value = counts_position
        data.extend(struct.pack(endian+'HHI', tag, kind, count))
        if kind == 3 and count == 1:
            data.extend(int(value).to_bytes(2, 'little' if endian == '<' else 'big') + b'\0\0')
        else:
            data.extend(struct.pack(endian+'I', value))
    data.extend(struct.pack(endian+'I', 0))
    data.extend(struct.pack(endian + f'{height}I', *[pixel_offset + row*width*4 for row in range(height)]))
    data.extend(struct.pack(endian + f'{height}I', *([width*4] * height)))
    for row in values:
        data.extend(row.astype(np.dtype(endian+'i2'), copy=False).tobytes())
    path.write_bytes(data)


def test_parent_slc_exact_complex_int16_samples_and_byte_order(tmp_path):
    values = np.arange(48, dtype=np.int16).reshape(4, 6, 2) - 24
    assembled, parent = tmp_path / 'assembled.tiff', tmp_path / 'parent.tiff'
    sentinel_complex_int16_tiff(assembled, values, '<')
    sentinel_complex_int16_tiff(parent, values, '>')
    report = compare_parent_slc_samples(assembled, parent)
    assert report['status'] == 'SAMPLE_ARRAYS_EQUAL_IDENTITY_UNVERIFIED'
    assert report['complex_samples_compared'] == 24
    assert report['mismatching_complex_samples'] == 0
    assert report['scientific_validation'] == 'NOT_VALIDATED'
    assert len(report['input_sha256']) == 2


def test_parent_slc_comparison_reports_exact_first_mismatch(tmp_path):
    assembled_values = np.arange(48, dtype=np.int16).reshape(4, 6, 2)
    parent_values = assembled_values.copy()
    parent_values[3, 5, 1] += 1
    assembled, parent = tmp_path / 'assembled.tiff', tmp_path / 'parent.tiff'
    sentinel_complex_int16_tiff(assembled, assembled_values)
    sentinel_complex_int16_tiff(parent, parent_values)
    report = compare_parent_slc_samples(assembled, parent)
    assert report['status'] == 'SAMPLE_ARRAY_MISMATCH'
    assert report['mismatching_complex_samples'] == 1
    assert report['first_mismatch_zero_based'] == {'line': 3, 'sample': 5}


def test_parent_slc_comparison_rejects_dimension_mismatch(tmp_path):
    assembled, parent = tmp_path / 'assembled.tiff', tmp_path / 'parent.tiff'
    sentinel_complex_int16_tiff(assembled, np.zeros((4, 6, 2), dtype=np.int16))
    sentinel_complex_int16_tiff(parent, np.zeros((3, 6, 2), dtype=np.int16))
    with pytest.raises(IntegrityError, match='dimensions differ'):
        compare_parent_slc_samples(assembled, parent)


def test_parent_slc_cli_writes_success_report(tmp_path, monkeypatch, capsys):
    values = np.arange(48, dtype=np.int16).reshape(4, 6, 2)
    assembled, parent = tmp_path / 'assembled.tiff', tmp_path / 'parent.tiff'
    output = tmp_path / 'comparison.json'
    sentinel_complex_int16_tiff(assembled, values)
    sentinel_complex_int16_tiff(parent, values.copy())
    invoke(monkeypatch, 'compare-parent-slc-samples', assembled, parent, '--output', output)
    report = json.loads(output.read_text(encoding='utf-8'))
    assert report['status'] == 'SAMPLE_ARRAYS_EQUAL_IDENTITY_UNVERIFIED'
    assert report['mismatching_complex_samples'] == 0
    assert str(output) in capsys.readouterr().out


def test_parent_slc_cli_exits_nonzero_and_retains_mismatch_report(tmp_path, monkeypatch):
    values = np.arange(48, dtype=np.int16).reshape(4, 6, 2)
    changed = values.copy()
    changed[3, 5, 1] += 1
    assembled, parent = tmp_path / 'assembled.tiff', tmp_path / 'parent.tiff'
    output = tmp_path / 'comparison.json'
    sentinel_complex_int16_tiff(assembled, values)
    sentinel_complex_int16_tiff(parent, changed)
    with pytest.raises(SystemExit) as exc:
        invoke(monkeypatch, 'compare-parent-slc-samples', assembled, parent, '--output', output)
    assert exc.value.code == 1
    report = json.loads(output.read_text(encoding='utf-8'))
    assert report['status'] == 'SAMPLE_ARRAY_MISMATCH'
    assert report['first_mismatch_zero_based'] == {'line': 3, 'sample': 5}


def test_assembled_samples_equal_ordered_source_burst_tiffs_across_byteorders(tmp_path):
    values = np.arange(60, dtype=np.int16).reshape(5, 6, 2) - 30
    assembled = tmp_path / 'assembled.tiff'
    first, second = tmp_path / 'burst-1.tiff', tmp_path / 'burst-2.tiff'
    sentinel_complex_int16_tiff(assembled, values, '>')
    sentinel_complex_int16_tiff(first, values[:2], '<')
    sentinel_complex_int16_tiff(second, values[2:], '<')
    report = compare_assembled_to_burst_sources(assembled, [first, second])
    assert report['status'] == 'BURST_SOURCE_SAMPLES_EQUAL_NOT_PARENT_SLC_VALIDATION'
    assert report['complex_samples_compared'] == 30
    assert report['mismatching_complex_samples'] == 0
    assert report['scientific_validation'] == 'NOT_VALIDATED'
    assert report['burst_source_count'] == 2
    assert len(report['input_sha256']) == 3


def test_assembled_source_mismatch_identifies_burst_and_fails_cli(tmp_path, monkeypatch):
    values = np.arange(60, dtype=np.int16).reshape(5, 6, 2)
    changed = values[2:].copy()
    changed[-1, -1, 1] += 1
    assembled, first, second = (tmp_path / name for name in ('assembled.tiff', 'burst-1.tiff', 'burst-2.tiff'))
    output = tmp_path / 'comparison.json'
    sentinel_complex_int16_tiff(assembled, values)
    sentinel_complex_int16_tiff(first, values[:2])
    sentinel_complex_int16_tiff(second, changed)
    with pytest.raises(SystemExit) as exc:
        invoke(monkeypatch, 'compare-burst-source-samples', assembled, first, second, '--output', output)
    assert exc.value.code == 1
    report = json.loads(output.read_text(encoding='utf-8'))
    assert report['status'] == 'BURST_SOURCE_SAMPLE_MISMATCH'
    assert report['first_mismatch_zero_based'] == {'line': 4, 'sample': 5, 'source_tiff': str(second.resolve())}


def test_assembled_burst_source_comparison_rejects_wrong_total_height(tmp_path):
    assembled, source = tmp_path / 'assembled.tiff', tmp_path / 'burst.tiff'
    sentinel_complex_int16_tiff(assembled, np.zeros((4, 6, 2), dtype=np.int16))
    sentinel_complex_int16_tiff(source, np.zeros((3, 6, 2), dtype=np.int16))
    with pytest.raises(IntegrityError, match='line totals'):
        compare_assembled_to_burst_sources(assembled, [source])


def fixture(tmp_path, order=1):
    tiff = tmp_path / 'source.tiff'
    tiff.write_bytes(complex_int16_tiff(width=8, height=1))
    bands = []
    for name, values in [('i', np.arange(1, 9)), ('q', 3 - np.arange(8))]:
        path = tmp_path / f'{name}.img'
        values.astype('>i2' if order else '<i2').tofile(path)
        path.with_suffix('.hdr').write_text(
            f'ENVI\nsamples = 8\nlines = 1\nbands = 1\nheader offset = 0\n'
            f'data type = 2\ninterleave = bsq\nbyte order = {order}\n')
        bands.append(path)
    return tiff, *bands


@pytest.mark.parametrize('order', [0, 1])
def test_exact_signed_components_and_byte_order(tmp_path, order):
    report = compare_safe_snap_split_samples(*fixture(tmp_path, order))
    assert report['complex_samples_compared'] == 8
    assert report['mismatching_complex_samples'] == 0
    assert report['scientific_validation'] == 'NOT_VALIDATED'
    assert len(report['input_sha256']) == 5


def test_sign_change_is_not_hidden_by_amplitude_equality(tmp_path):
    paths = fixture(tmp_path)
    q = np.fromfile(paths[2], dtype='>i2')
    q[0] *= -1
    q.tofile(paths[2])
    report = compare_safe_snap_split_samples(*paths)
    assert report['status'] == 'SAFE_SNAP_SPLIT_SAMPLE_MISMATCH'
    assert report['mismatching_complex_samples'] == 1
    assert report['first_mismatch_zero_based'] == {'line': 0, 'sample': 0}


@pytest.mark.parametrize('defect', ['truncated', 'gain', 'dimensions', 'duplicate'])
def test_unsupported_layout_cannot_match(tmp_path, defect):
    paths = fixture(tmp_path)
    header = paths[1].with_suffix('.hdr')
    if defect == 'truncated':
        paths[1].write_bytes(b'\0\0')
    elif defect == 'gain':
        header.write_text(header.read_text() + 'data gain values = {2.0}\n')
    elif defect == 'dimensions':
        header.write_text(header.read_text().replace('samples = 8', 'samples = 4').replace('lines = 1', 'lines = 2'))
    else:
        header.write_text(header.read_text() + 'byte order = 1\n')
    with pytest.raises(IntegrityError):
        compare_safe_snap_split_samples(*paths)


def test_every_row_is_compared_including_last_row(tmp_path):
    paths = fixture(tmp_path)
    height, width = 3, 8
    array_offset = 8 + 2 + 10 * 12 + 4
    pixels_offset = array_offset + height * 8
    tags = [(256,4,1,width), (257,4,1,height), (258,3,1,32), (259,3,1,1),
            (262,3,1,1), (273,4,height,array_offset), (277,3,1,1), (278,4,1,1),
            (279,4,height,array_offset + height * 4), (339,3,1,5)]
    data = bytearray(struct.pack('<2sHIH', b'II',42,8,len(tags)))
    for tag in tags:
        data.extend(struct.pack('<HHII', *tag))
    data.extend(struct.pack('<I', 0))
    data.extend(struct.pack('<3I', *(pixels_offset + r * width * 4 for r in range(height))))
    data.extend(struct.pack('<3I', *([width * 4] * height)))
    iq = np.arange(height * width * 2, dtype='<i2').reshape(height,width,2) - 20
    data.extend(iq.tobytes())
    paths[0].write_bytes(data)
    for path, component in zip(paths[1:], (0,1)):
        iq[:,:,component].astype('>i2').tofile(path)
        header = path.with_suffix('.hdr')
        header.write_text(header.read_text().replace('lines = 1', 'lines = 3'))
    assert compare_safe_snap_split_samples(*paths)['mismatching_complex_samples'] == 0
    iq[-1,-1,1] += 1
    iq[:,:,1].astype('>i2').tofile(paths[2])
    report = compare_safe_snap_split_samples(*paths)
    assert report['complex_samples_compared'] == 24
    assert report['first_mismatch_zero_based'] == {'line': 2, 'sample': 7}


def test_orbit_stage_preserves_scope_and_detects_changed_sample(tmp_path):
    paths = fixture(tmp_path)
    report = compare_safe_snap_split_samples(*paths, target_stage='orbit')
    assert report['status'] == 'SAFE_SNAP_ORBIT_SAMPLES_EQUAL_NOT_INSAR_READY'
    assert report['declared_target_stage'] == 'orbit'
    assert report['scientific_validation'] == 'NOT_VALIDATED'
    i = np.fromfile(paths[1], dtype='>i2')
    i[-1] += 1
    i.tofile(paths[1])
    assert compare_safe_snap_split_samples(*paths, target_stage='orbit')['status'] == 'SAFE_SNAP_ORBIT_SAMPLE_MISMATCH'


def test_cannot_label_resampling_stage_as_exact_sample_preservation(tmp_path):
    with pytest.raises(IntegrityError):
        compare_safe_snap_split_samples(*fixture(tmp_path), target_stage='coregistration')


def test_float32_reader_opt_in_does_not_relax_exact_int16_comparison(tmp_path):
    from insar_monitor.sample_equality import _envi
    paths=fixture(tmp_path)
    header=paths[1].with_suffix('.hdr')
    header.write_text(header.read_text().replace('data type = 2','data type = 4'))
    np.arange(8,dtype='>f4').tofile(paths[1])
    with pytest.raises(IntegrityError):compare_safe_snap_split_samples(*paths)
    values,_=_envi(paths[1],allow_float32=True)
    np.testing.assert_array_equal(values,np.arange(8).reshape(1,8))

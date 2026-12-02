from dataclasses import replace
import os
from pathlib import Path
import shutil
import stat
import xml.etree.ElementTree as ET
import zipfile

import numpy as np
import pytest

from isce2_s1.errors import ProcessingError
from isce2_s1.safe import parse_eof, read_burst, read_safe, stage_safe_zip
from fixtures import DEFAULT_TIME, make_eof, make_safe, synthetic_orbit


def annotation(safe):
    return next((safe / "annotation").glob("*.xml"))


def change_xml(path, tag, value):
    tree = ET.parse(path)
    tree.getroot().find(tag).text = value
    tree.write(path, encoding="utf-8")


def assert_code(code):
    return pytest.raises(ProcessingError, match=code)


@pytest.mark.parametrize("encoding", ["cf64", "ci16", "ci16_be"])
def test_complex_strips_and_window(tmp_path, encoding):
    row, col = np.indices((2, 19, 23))[1:]
    data = (100 * row + col) + 1j * (-2 * col + row)
    safe = make_safe(tmp_path, data, encoding=encoding, rows_per_strip=7)
    parsed = read_safe(safe)
    assert len(parsed.bursts) == 2
    for i, burst in enumerate(parsed.bursts):
        full, valid = read_burst(burst)
        np.testing.assert_array_equal(full, data[i])
        assert valid.all()
        window, window_valid = read_burst(burst, 3, 15)
        np.testing.assert_array_equal(window, data[i, 3:15])
        assert window_valid.all()


def test_valid_sample_mask_preserves_valid_zero(tmp_path):
    data = np.zeros((8, 11), np.complex64)
    first = np.array([-1, 2, 2, 1, 0, 0, 0, -1])
    last = np.array([-1, 7, 8, 9, 10, 9, 9, -1])
    safe = make_safe(tmp_path, data, first_valid=first, last_valid=last)
    burst = read_safe(safe).bursts[0]
    out, mask = read_burst(burst)
    assert mask[4, 0] and out[4, 0] == 0
    assert not mask[0].any() and not mask[-1].any()
    assert not mask[1, 1] and mask[1, 2] and mask[1, 7] and not mask[1, 8]


def test_nonfinite_sample_invalid(tmp_path):
    data = np.ones((7, 9), np.complex64)
    data[3, 4] = np.nan + 1j
    burst = read_safe(make_safe(tmp_path, data)).bursts[0]
    out, valid = read_burst(burst)
    assert not valid[3, 4] and out[3, 4] == 0


@pytest.mark.parametrize("style", ["modern", "legacy"])
def test_metadata_and_polynomial_units(tmp_path, style):
    safe = make_safe(tmp_path, polynomial_style=style)
    swath = read_safe(safe)
    burst = swath.bursts[0]
    assert swath.relative_orbit == 88 and swath.direction == "ASCENDING"
    assert swath.platform == "S1A" and swath.processing_version == "003.80"
    assert swath.absolute_orbit == 10000
    assert swath.acquisition_id == "20240101T000000"
    assert burst.sensing_start == DEFAULT_TIME
    assert burst.range_pixel_spacing == pytest.approx(20.)
    assert burst.starting_range == pytest.approx(850000.)
    assert burst.steering_rate == pytest.approx(np.radians(.979))
    np.testing.assert_allclose(burst.fm_rate(burst.ranges()), -2300.)
    assert not burst.first_valid.flags.writeable


def test_polynomial_nearest_burst_midpoint(tmp_path):
    safe = make_safe(tmp_path, burst_count=2)
    path = annotation(safe)
    tree = ET.parse(path)
    records = tree.getroot().findall("generalAnnotation/azimuthFmRateList/azimuthFmRate")
    records[1].find("azimuthFmRatePolynomial").text = "-2400 10 0"
    tree.write(path)
    parsed = read_safe(safe)
    assert parsed.bursts[0].fm_rate.coefficients[0] == -2300
    assert parsed.bursts[1].fm_rate.coefficients[0] == -2400


def test_eof_override_matches_annotation(tmp_path):
    safe = make_safe(tmp_path)
    eof = make_eof(tmp_path / "orbit.EOF")
    swath = read_safe(safe, orbit_file=eof)
    assert swath.orbit_source == "AUX_POEORB:orbit.EOF"
    p1, v1 = swath.orbit.interpolate([DEFAULT_TIME + .03])
    p2, v2 = parse_eof(eof).interpolate([DEFAULT_TIME + .03])
    np.testing.assert_allclose(p1, p2)
    np.testing.assert_allclose(v1, v2)


@pytest.mark.parametrize("version", ["2.36", "002.36"])
def test_legacy_antenna_correction_required(tmp_path, version):
    with assert_code("AUX_CAL_REQUIRED"):
        read_safe(make_safe(tmp_path, ipf_version=version))


def test_mission_mismatch(tmp_path):
    safe = make_safe(tmp_path)
    eof = make_eof(tmp_path / "wrong.EOF", mission="Sentinel-1B")
    with assert_code("ORBIT_MISSION_MISMATCH"):
        read_safe(safe, orbit_file=eof)


def test_eof_units_rejected(tmp_path):
    eof = make_eof(tmp_path / "wrong.EOF")
    tree = ET.parse(eof)
    tree.getroot().find("Data_Block/List_of_OSVs/OSV/X").set("unit", "km")
    tree.write(eof)
    with assert_code("ORBIT_UNITS_INVALID"):
        parse_eof(eof)


@pytest.mark.parametrize("tag,value,code", [
    ("adsHeader/productType", "GRD", "PRODUCT_UNSUPPORTED"),
    ("adsHeader/mode", "EW", "PRODUCT_UNSUPPORTED"),
    ("generalAnnotation/productInformation/pass", "DESCENDING", "PASS_MISMATCH"),
    ("generalAnnotation/productInformation/radarFrequency", "nan", "METADATA_INVALID"),
    ("swathTiming/samplesPerBurst", "40", "TIFF_DIMENSION_MISMATCH"),
    ("imageAnnotation/imageInformation/rangePixelSpacing", "10", "RANGE_SPACING_MISMATCH"),
    ("swathTiming/burstList/burst/firstValidSample", "0 1 2", "VALID_SAMPLES_INVALID"),
])
def test_metadata_failures(tmp_path, tag, value, code):
    safe = make_safe(tmp_path)
    change_xml(annotation(safe), tag, value)
    with assert_code(code):
        read_safe(safe)


def test_ambiguous_annotation(tmp_path):
    safe = make_safe(tmp_path)
    shutil.copyfile(annotation(safe), safe / "annotation" / "duplicate.xml")
    with assert_code("ANNOTATION_SELECTION_AMBIGUOUS"):
        read_safe(safe)


def test_xml_entities_rejected(tmp_path):
    safe = make_safe(tmp_path)
    (safe / "manifest.safe").write_text('<!DOCTYPE a [<!ENTITY b SYSTEM "file:///etc/passwd">]><a>&b;</a>')
    with assert_code("XML_UNSAFE"):
        read_safe(safe)


def test_missing_relative_orbit_rejected(tmp_path):
    safe = make_safe(tmp_path)
    path = safe / "manifest.safe"
    tree = ET.parse(path)
    parent = tree.getroot().find(".//orbitReference")
    parent.remove(parent.find("relativeOrbitNumber"))
    tree.write(path)
    with assert_code("RELATIVE_ORBIT_INVALID"):
        read_safe(safe)


def test_truncated_tiff_rejected(tmp_path):
    safe = make_safe(tmp_path, encoding="ci16")
    tiff = next((safe / "measurement").glob("*.tiff"))
    with tiff.open("r+b") as f:
        f.truncate(tiff.stat().st_size - 20)
    with assert_code("TIFF_TRUNCATED"):
        read_safe(safe)


def test_invalid_rows_rejected(tmp_path):
    burst = read_safe(make_safe(tmp_path)).bursts[0]
    with assert_code("ROW_WINDOW_INVALID"):
        read_burst(burst, -1, 3)
    with assert_code("ROW_WINDOW_INVALID"):
        read_burst(burst, 0, burst.lines + 1)
    empty, valid = read_burst(burst, 2, 2)
    assert empty.shape == valid.shape == (0, burst.samples)


def test_zip_roundtrip(tmp_path):
    safe = make_safe(tmp_path / "original")
    archive_path = tmp_path / "input.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in safe.rglob("*"):
            if path.is_file():
                archive.write(path, path.relative_to(safe.parent))
    staged = stage_safe_zip(archive_path, tmp_path / "staged")
    np.testing.assert_array_equal(read_burst(read_safe(staged).bursts[0])[0],
                                  read_burst(read_safe(safe).bursts[0])[0])
    with assert_code("OUTPUT_EXISTS"):
        stage_safe_zip(archive_path, tmp_path / "staged")


@pytest.mark.parametrize("name", ["../evil", "x.SAFE/../../evil", "x.SAFE/a:ads", "x.SAFE/CON.txt", "x.SAFE/trailing.", "x.SAFE\\..\\evil"])
def test_zip_unsafe_paths(tmp_path, name):
    path = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("x.SAFE/manifest.safe", "<x/>")
        archive.writestr(name, "bad")
    # zipfile rewrites backslashes while creating Windows archives. Restore the
    # raw ZIP filename bytes so the Windows-only path adversary reaches staging.
    if "\\" in name and os.name == "nt":
        raw = path.read_bytes()
        safe_name = name.replace("\\", "/").encode("ascii")
        unsafe_name = name.encode("ascii")
        assert raw.count(safe_name) == 2
        path.write_bytes(raw.replace(safe_name, unsafe_name))
    with assert_code("ARCHIVE_PATH_UNSAFE"):
        stage_safe_zip(path, tmp_path / "dest")
    assert not (tmp_path / "dest").exists()


def test_zip_symlink_rejected(tmp_path):
    path = tmp_path / "link.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("x.SAFE/manifest.safe", "<x/>")
        item = zipfile.ZipInfo("x.SAFE/link")
        item.create_system = 3
        item.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(item, "../../target")
    with assert_code("ARCHIVE_ENTRY_UNSUPPORTED"):
        stage_safe_zip(path, tmp_path / "dest")


def test_zip_limit_and_case_duplicates(tmp_path):
    path = tmp_path / "data.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("x.SAFE/manifest.safe", "<x/>")
        archive.writestr("x.SAFE/A.txt", "a" * 50)
        archive.writestr("x.SAFE/a.TXT", "b")
    with assert_code("ARCHIVE_LIMIT_EXCEEDED"):
        stage_safe_zip(path, tmp_path / "size", max_bytes=20)
    with assert_code("ARCHIVE_PATH_DUPLICATE"):
        stage_safe_zip(path, tmp_path / "dup")


def test_namespaced_manifest(tmp_path):
    safe = make_safe(tmp_path)
    path = safe / "manifest.safe"
    tree = ET.parse(path)
    for node in tree.getroot().iter():
        node.tag = "{http://www.esa.int/safe/sentinel-1.0}" + node.tag
    tree.write(path)
    assert read_safe(safe).relative_orbit == 88


@pytest.mark.parametrize("value", ["0", "-1", "1.2", "not-an-orbit", "nan"])
def test_absolute_orbit_must_be_positive_integer(tmp_path, value):
    safe = make_safe(tmp_path)
    change_xml(annotation(safe), "adsHeader/absoluteOrbitNumber", value)
    with assert_code("METADATA_INVALID"):
        read_safe(safe)


def test_absolute_orbit_is_required(tmp_path):
    safe = make_safe(tmp_path)
    path = annotation(safe)
    tree = ET.parse(path)
    header = tree.getroot().find("adsHeader")
    header.remove(header.find("absoluteOrbitNumber"))
    tree.write(path)
    with assert_code("METADATA_MISSING"):
        read_safe(safe)


def test_absolute_orbit_retained_independently_of_slice_start(tmp_path):
    first = read_safe(make_safe(tmp_path / "first", start_time=DEFAULT_TIME - 10))
    next_slice = read_safe(make_safe(tmp_path / "slice", start_time=DEFAULT_TIME + 15))
    repeat = read_safe(make_safe(tmp_path / "repeat", start_time=DEFAULT_TIME + 12 * 86400))
    explicit = read_safe(make_safe(tmp_path / "explicit", absolute_orbit=123456))
    assert first.absolute_orbit == next_slice.absolute_orbit == 10000
    assert first.acquisition_id != next_slice.acquisition_id
    assert repeat.absolute_orbit == 10175
    assert explicit.absolute_orbit == 123456

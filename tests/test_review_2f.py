import subprocess
import sys

import pytest
import tifffile

from insar_monitor.deburst_diagnostics import deburst_row_candidates
from scripts.compare_parent_slc_bursts import CompareError, compare_intersection, validate_raster_layout
from scripts.check_calern_gnss_reference import parse_station_row
from scripts.check_calern_phase_reference_budget import utc_epoch_seconds
from scripts.check_calern_troposphere import parse as parse_troposphere


def test_terminal_sample_policy_is_required_and_explicit():
    with pytest.raises(ValueError):
        deburst_row_candidates([0], 10, 1, [9])
    assert deburst_row_candidates([0], 10, 1, [9], end_policy="sample_center_inclusive")[0]["source_rows"] == [9]
    assert deburst_row_candidates([0], 10, 1, [9], end_policy="half_open")[0]["source_rows"] == []


def test_timezone_naive_orbit_guess_is_rejected_and_aware_is_stable():
    with pytest.raises(ValueError, match="Naive"):
        utc_epoch_seconds("2019-08-10T17:22:33")
    utc = utc_epoch_seconds("2019-08-10T17:22:33Z")
    offset = utc_epoch_seconds("2019-08-10T20:22:33+03:00")
    assert utc == offset


def test_troposphere_and_gnss_guards_raise_explicit_errors():
    with pytest.raises(ValueError, match="station row"):
        parse_troposphere("+TROP/SOLUTION\nBAD ROW\n-TROP/SOLUTION", 222)
    with pytest.raises(ValueError, match="station, date or field count"):
        parse_station_row(["GRAS", "19AUG10"], "19AUG10")


def test_gnss_row_guard_accepts_finite_in_range_record():
    row = ["GRAS", "19AUG10", "0", "0", "0", "0", "0"] + ["0"] * 16
    row[14:17] = ["0.001", "0.001", "0.001"]
    row[20:23] = ["43.5", "6.9", "120.0"]
    assert parse_station_row(row, "19AUG10") == row


def test_optimized_python_keeps_metadata_guards_active():
    program = """
from scripts.check_calern_troposphere import parse
from scripts.check_calern_gnss_reference import parse_station_row
from scripts.check_calern_phase_reference_budget import utc_epoch_seconds
checks = [
    lambda: parse('+TROP/SOLUTION\\nBAD ROW\\n-TROP/SOLUTION', 222),
    lambda: parse_station_row(['GRAS', '19AUG10'], '19AUG10'),
    lambda: utc_epoch_seconds('2019-08-10T17:22:33'),
]
for check in checks:
    try:
        check()
    except ValueError:
        continue
    raise SystemExit('invalid input escaped validation')
"""
    result = subprocess.run([sys.executable, "-O", "-c", program], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr or result.stdout


def valid_complex_integer_meta():
    return {
        "shape": (2, 3), "dtype": "complex64", "byteorder": "<",
        "compression": int(tifffile.COMPRESSION.NONE), "rows_per_strip": 1,
        "dataoffsets": (32, 44), "databytecounts": (12, 12),
        "bits_per_sample": 32, "samples_per_pixel": 1, "sample_format": 5,
    }


def test_parent_iq_layout_requires_complex_integer_tiff_semantics():
    assert validate_raster_layout(valid_complex_integer_meta(), 2, 3, "synthetic parent") == 12
    real = {**valid_complex_integer_meta(), "dtype": "float32", "sample_format": 3}
    with pytest.raises(CompareError, match="complex-integer I/Q"):
        validate_raster_layout(real, 2, 3, "real-valued TIFF")
    wrong_sample_format = {**valid_complex_integer_meta(), "sample_format": 6}
    with pytest.raises(CompareError, match="complex-integer I/Q"):
        validate_raster_layout(wrong_sample_format, 2, 3, "complex-float TIFF")


def test_parent_comparator_detects_swapped_iq_component_bytes():
    import io

    target = {
        "parent_start": 0, "parent_end": 4, "compared_bytes": 0,
        "pending_sample_bytes": b"", "source_start": 0,
        "row_bytes": 4, "file_name": "swapped-iq.tiff",
        "first_mismatch": None, "mismatching_complex_samples": 0,
    }
    compare_intersection(b"\x01\x02\x03\x04", 0, target,
                         io.BytesIO(b"\x03\x04\x01\x02"))
    assert target["mismatching_complex_samples"] == 1
    assert target["first_mismatch"]["component_bytes_differ"] == 0

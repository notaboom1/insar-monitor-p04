from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from isce2_s1.models import Burst, RangePolynomial
from isce2_s1.phase import resample_tops


def _burst() -> Burst:
    lines, samples = 96, 112
    return Burst(
        index=0,
        measurement=Path("native-textured-fractional-analytic-fixture.tiff"),
        line_offset=0,
        lines=lines,
        samples=samples,
        sensing_start=0.0,
        azimuth_interval=0.002,
        starting_range=850_000.0,
        range_pixel_spacing=2.3,
        wavelength=0.05546576,
        steering_rate=0.017,
        fm_rate=RangePolynomial(0.0, (-2300.0,)),
        doppler=RangePolynomial(0.0, (210.0,)),
        first_valid=np.zeros(lines, dtype=np.int64),
        last_valid=np.full(lines, samples - 1, dtype=np.int64),
    )


def _analytic_field(burst: Burst, speed: float, rows, columns):
    rows, columns = np.broadcast_arrays(np.asarray(rows, float), np.asarray(columns, float))
    fm = -2300.0
    dc = 210.0
    steering = 2.0 * speed * burst.steering_rate / burst.wavelength
    effective_fm = steering / (1.0 - steering / fm)
    eta = (rows - burst.lines // 2) * burst.azimuth_interval
    carrier = np.pi * effective_fm * eta**2
    phase = carrier + 2.0 * np.pi * dc * burst.azimuth_interval * rows
    phase += 0.07 * columns + 0.0004 * rows * columns
    amplitude = (1.0 + 0.18 * np.cos(2.0 * np.pi * columns / 17.0)
                 + 0.13 * np.sin(2.0 * np.pi * rows / 23.0)
                 + 0.07 * np.cos(2.0 * np.pi * (rows + columns) / 31.0))
    return amplitude * np.exp(1j * phase)


def test_native_textured_fractional_range_and_azimuth_resampling():
    prereg = json.loads(Path(__file__).with_name(
        "native_textured_fractional_preregistration.json").read_text(encoding="utf-8"))
    burst = _burst()
    speed = 7500.0
    source_rows, source_columns = np.mgrid[:burst.lines, :burst.samples]
    source = _analytic_field(burst, speed, source_rows, source_columns).astype(np.complex64)

    rows = np.arange(18, 76, dtype=float)[:, None] + prereg["fractional_azimuth_px"]
    columns = np.arange(12, 100, dtype=float)[None, :] + prereg["fractional_range_px"]
    rows, columns = np.broadcast_arrays(rows, columns)
    actual, valid = resample_tops(
        source, burst, speed, rows, columns,
        backend=prereg["backend"],
        resampling_kernel=prereg["kernel"],
        half_width=prereg["half_width"],
    )
    expected = _analytic_field(burst, speed, rows, columns)
    assert valid.all()

    phase_error = np.angle(actual.astype(np.complex128) * np.conj(expected))
    relative_amplitude_error = np.abs(np.abs(actual) - np.abs(expected)) / np.abs(expected)
    assert float(np.max(np.abs(phase_error))) <= prereg["max_absolute_phase_error_rad"]
    assert float(np.max(relative_amplitude_error)) <= prereg["max_relative_amplitude_error"]
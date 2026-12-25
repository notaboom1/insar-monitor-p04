"""Explicit physical units and pixel conventions shared by the port.

UTC times are POSIX seconds, distances metres, phases radians. Array coordinates
are zero based pixel centres. first_valid and last_valid are inclusive, -1 means
an invalid line. XML polynomial arguments are two-way range time in seconds.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .archive_safe_reader import ArchiveMember
    from .orbit import Orbit

C = 299792458.0
UPSTREAM_COMMIT = "b7702cfbd571681a133ebc5c3b23a10c78d52706"


@dataclass(frozen=True)
class RangePolynomial:
    t0: float
    coefficients: tuple[float, ...]

    def __call__(self, ranges):
        return np.polynomial.polynomial.polyval(2.0 * np.asarray(ranges) / C - self.t0,
                                                self.coefficients)


@dataclass(frozen=True)
class Burst:
    index: int
    measurement: Path | ArchiveMember
    line_offset: int
    lines: int
    samples: int
    sensing_start: float
    azimuth_interval: float
    starting_range: float
    range_pixel_spacing: float
    wavelength: float
    steering_rate: float
    fm_rate: RangePolynomial
    doppler: RangePolynomial
    first_valid: np.ndarray
    last_valid: np.ndarray
    azimuth_anx_time: float | None = None

    @property
    def sensing_stop(self):
        return self.sensing_start + (self.lines - 1) * self.azimuth_interval

    @property
    def sensing_mid(self):
        return self.sensing_start + 0.5 * (self.lines - 1) * self.azimuth_interval

    def ranges(self):
        return self.starting_range + np.arange(self.samples) * self.range_pixel_spacing

    def valid_mask(self, row_start=0, row_stop=None):
        if row_stop is None:
            row_stop = self.lines
        col = np.arange(self.samples)[None, :]
        first = self.first_valid[row_start:row_stop, None]
        last = self.last_valid[row_start:row_stop, None]
        return (first >= 0) & (last >= first) & (col >= first) & (col <= last)


@dataclass(frozen=True)
class Swath:
    safe_path: Path
    annotation: Path | ArchiveMember
    acquisition_id: str
    platform: str
    mode: str
    swath: str
    polarization: str
    relative_orbit: int
    direction: str
    orbit: "Orbit"
    bursts: tuple[Burst, ...]
    orbit_source: str = "annotation"
    processing_version: str | None = None
    absolute_orbit: int | None = None
    acquisition_instant_utc: str | None = None

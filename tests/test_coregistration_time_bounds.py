from pathlib import Path
from types import SimpleNamespace

import numpy as np

import isce2_s1.coregistration as coregistration


def _burst(index, start, stop, *, range_start=100.0):
    return SimpleNamespace(
        index=index,
        sensing_start=float(start),
        sensing_mid=(float(start) + float(stop)) / 2,
        sensing_stop=float(stop),
        starting_range=range_start,
        range_pixel_spacing=1.0,
        samples=11,
        lines=10,
        azimuth_interval=1.0,
        wavelength=0.056,
    )


def _swath(path, *, orbit, bursts, date, absolute_orbit):
    return SimpleNamespace(
        platform="S1A",
        mode="IW",
        swath="IW2",
        polarization="VV",
        relative_orbit=95,
        direction="DESCENDING",
        safe_path=Path(path),
        acquisition_id=f"S1A:{absolute_orbit}:{date}",
        absolute_orbit=absolute_orbit,
        orbit=orbit,
        bursts=bursts,
    )


def test_match_bursts_brackets_zero_doppler_with_secondary_swath_time(monkeypatch):
    reference_burst = _burst(4, 1.0, 3.0)
    secondary_bursts = [_burst(0, 10.0, 20.0), _burst(1, 20.0, 30.0)]
    reference = _swath("reference.SAFE", orbit=object(), bursts=[reference_burst],
                       date="20240105", absolute_orbit=51967)
    secondary = _swath("secondary.SAFE", orbit=object(), bursts=secondary_bursts,
                       date="20240210", absolute_orbit=52492)
    captured = []

    monkeypatch.setattr(coregistration, "rdr2geo", lambda *args, **kwargs: (np.array([1.0, 2.0, 3.0]), True))

    def geo2rdr(_orbit, _xyz, *, initial_time=None, time_bounds=None, cancelled=None):
        captured.append(time_bounds)
        return 25.0, 100.0, True

    monkeypatch.setattr(coregistration, "geo2rdr", geo2rdr)
    result = coregistration.match_bursts(reference, secondary, object(), selected=(4,))

    assert captured == [(10.0, 30.0)]
    assert result == [(reference_burst, secondary_bursts[1])]


def test_map_to_secondary_uses_matched_burst_time_bounds(monkeypatch):
    reference_burst = _burst(4, 5.0, 15.0)
    secondary_burst = _burst(7, 20.0, 30.0)
    reference = SimpleNamespace(orbit=object())
    secondary = SimpleNamespace(orbit=object())
    captured = []

    cancellation = lambda: False

    def rdr2geo(_orbit, times, ranges, _dem, *, cancelled=None):
        assert cancelled is cancellation
        shape = np.broadcast_shapes(np.shape(times), np.shape(ranges))
        return np.broadcast_to(np.array([1.0, 2.0, 3.0]), shape + (3,)), np.ones(shape, bool)

    def geo2rdr(_orbit, xyz, *, initial_time=None, time_bounds=None, cancelled=None):
        assert cancelled is cancellation
        captured.append(time_bounds)
        shape = np.shape(xyz)[:-1]
        return np.full(shape, 25.0), np.full(shape, 102.0), np.ones(shape, bool)

    monkeypatch.setattr(coregistration, "rdr2geo", rdr2geo)
    monkeypatch.setattr(coregistration, "geo2rdr", geo2rdr)
    result = coregistration.map_to_secondary(
        reference, secondary, reference_burst, secondary_burst, object(),
        rows=np.array([2.0]), columns=np.array([2.0]), cancelled=cancellation)

    assert captured == [(20.0, 30.0)]
    assert result.valid.tolist() == [True]

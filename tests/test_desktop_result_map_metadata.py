import pytest

from insar_monitor.desktop import _geographic_grid_transform


def test_geographic_map_transform_requires_wgs84_and_finite_affine():
    grid = {"kind": "geographic", "coordinate_reference": "EPSG:4326",
            "west": 29.0, "north": 51.0, "x_step": 0.001, "y_step": -0.001}
    assert _geographic_grid_transform(grid) == {
        "west": 29.0, "north": 51.0, "x_step": 0.001, "y_step": -0.001,
    }
    assert _geographic_grid_transform({**grid, "coordinate_reference": "radar_grid_row_column"}) is None
    assert _geographic_grid_transform({key: value for key, value in grid.items() if key != "y_step"}) is None
    assert _geographic_grid_transform({**grid, "x_step": 0}) is None
    assert _geographic_grid_transform({**grid, "north": float("nan")}) is None
    assert _geographic_grid_transform(None) is None

import numpy as np
import pytest

from psinsar.filtering import adaptive_spectral_filter, filter_irregular_phase
from psinsar.model import InputError, ProcessingCancelled


def phase_error(actual, expected):
    return np.angle(actual * np.conjugate(expected))


def test_weighted_constant_field_is_normalized_with_holes_and_edges():
    rng = np.random.default_rng(30)
    truth = np.exp(.73j)
    field = np.full((43, 51), truth)
    mass = rng.uniform(.1, 20, field.shape)
    mass[rng.uniform(size=field.shape) < .25] = 0
    field[5:10, 11:16] = complex(np.nan, np.nan)
    result = adaptive_spectral_filter(field, mass)
    assert np.mean(result.valid) > .9
    np.testing.assert_allclose(result.values[result.valid], truth, atol=1e-11)
    assert np.all(result.coverage > 0)
    assert np.all((result.resultant >= 0) & (result.resultant <= 1))


def test_identity_limit_has_no_overlap_window_or_padding_seams():
    rng = np.random.default_rng(31)
    field = rng.normal(size=(39, 57)) + 1j * rng.normal(size=(39, 57))
    mass = rng.uniform(.1, 2, field.shape)
    result = adaptive_spectral_filter(field, mass, cell_size_m=1, low_pass_wavelength_m=1e-4, beta=0)
    assert result.valid.all()
    np.testing.assert_allclose(result.values, field, atol=1e-12)


def test_adaptive_spectral_filter_preserves_phase_ramp_and_reduces_noise():
    rng = np.random.default_rng(32)
    y, x = np.mgrid[:64, :72]
    truth = np.exp(1j * (2 * np.pi * x / 24 + 2 * np.pi * y / 38))
    noisy = truth * np.exp(1j * rng.normal(0, .3, truth.shape))
    result = adaptive_spectral_filter(noisy, cell_size_m=10, low_pass_wavelength_m=500)
    interior = np.zeros(truth.shape, dtype=bool)
    interior[8:-8, 8:-8] = True
    interior &= result.valid
    assert interior.sum() > 2000
    error = phase_error(result.values[interior], truth[interior])
    assert np.sqrt(np.mean(error ** 2)) < .12


def test_cloud_in_cell_constant_prediction_and_isolation_mask():
    rng = np.random.default_rng(33)
    xy = rng.uniform(0, 400, (70, 2))
    target = np.vstack((rng.uniform(30, 370, (15, 2)), [[5000, 5000]]))
    phase = np.exp(1j * np.array([.3, 1.1, -2.]))
    values = np.broadcast_to(phase, (len(xy), len(phase))).copy()
    values[:8, 1] = np.nan
    result = filter_irregular_phase(values, xy, weights=rng.uniform(.1, 3, len(xy)), target_xy_m=target,
                                    cell_size_m=50, spatial_radius_m=300)
    assert result.valid[:-1].all()
    np.testing.assert_allclose(result.values[:-1], np.broadcast_to(phase, result.values[:-1].shape), atol=1e-10)
    assert not result.valid[-1].any()
    assert np.isnan(result.values[-1]).all()


def test_missing_epoch_and_insufficient_neighbors_remain_unsupported():
    xy = np.array([[0., 0.], [10., 0.], [0., 10.]])
    values = np.ones((3, 3), dtype=complex)
    values[:, 1] = np.nan
    values[1:, 2] = 0
    result = filter_irregular_phase(values, xy, target_xy_m=[[3, 3]], cell_size_m=5)
    assert result.valid[0, 0]
    assert not result.valid[0, 1:].any()


def test_filter_validation_and_cancellation():
    with pytest.raises(ValueError, match="window_size"):
        adaptive_spectral_filter(np.ones((8, 8)), window_size=7)
    with pytest.raises(ValueError, match="nonnegative"):
        adaptive_spectral_filter(np.ones((8, 8)), -np.ones((8, 8)))
    with pytest.raises(RuntimeError, match="cancelled"):
        adaptive_spectral_filter(np.ones((8, 8)), cancel=lambda: True)
    with pytest.raises(ValueError, match="2,000,000"):
        filter_irregular_phase(np.ones((3, 2)), [[0, 0], [10, 0], [0, 10]], target_xy_m=[[1e6, 1e6]], cell_size_m=1)
    with pytest.raises(InputError, match="real-valued"):
        adaptive_spectral_filter(np.ones((8, 8)), np.ones((8, 8)) * (1 + .1j))
    with pytest.raises(InputError, match="real-valued"):
        filter_irregular_phase(np.ones((3, 2)), [[0, 0], [10, 0], [0, 10]], weights=np.ones(3) + 1j)

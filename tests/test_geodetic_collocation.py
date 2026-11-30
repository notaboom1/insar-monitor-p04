"""Analytical matched-LOS contracts; all inputs are explicit test data."""
from dataclasses import replace

import numpy as np
import pytest

from insar_monitor.geometry import los_unit_vector
from insar_monitor.geodesy._validation import GeodeticContractError
from insar_monitor.geodesy.collocation import (CommonSupport, LOSObservation, NorthModel,
                                              TemporalCoveragePolicy, invert_matched_displacement,
                                              invert_matched_velocity)


START, END = "2025-01-01T00:00:00Z", "2025-12-31T00:00:00Z"
TIMES = (START, "2025-04-01T00:00:00Z", "2025-07-01T00:00:00Z", "2025-10-01T00:00:00Z", END)
TRUTH = np.array([.012, .003, -.02])


def observations(units="m/year"):
    vectors = [los_unit_vector(38, 347), los_unit_vector(38, 193)]
    return [LOSObservation(f"{orbit}-v1", f"{orbit}-source", orbit, float(v @ TRUTH), tuple(v),
                           "GROUND_TO_SATELLITE_ENU", "TOWARD_SATELLITE_POSITIVE", "ITRF2020", START, "common-ref-v1",
                           "target-a", units, TIMES, "linear-trend-v1", (START, END), END, START,
                           model_evidence_id=f"fitted-{orbit}-model")
            for orbit, v in zip(("ASC", "DESC"), vectors)]


def options(units="m/year"):
    return dict(support=CommonSupport("target-a", ("target-a",), "SAME_PHYSICAL_TARGET", "survey-association-v1",
                                      "Measured support error already propagated into full LOS covariance",
                                      ("LOS", "REFERENCE_DATUM", "COMMON_SUPPORT", "TEMPORAL_MODEL")),
                north=NorthModel(.003, .001, units, "north-prior-v1", True, (0., 0.), "independent-source-evidence"),
                covariance_scope="Known full LOS joint covariance including reference and alignment cross terms",
                independence_statement="North prior is independent of both LOS estimates")


def policy():
    return TemporalCoveragePolicy(4, .95, 100 * 86400, "declared-pilot-coverage-v1")


def test_velocity_recovers_eu_and_propagates_correlated_los_and_north():
    obs = observations(); cov = np.array([[4e-6, 1e-6], [1e-6, 9e-6]]); original = cov.copy()
    out = invert_matched_velocity(obs, cov, coverage_policy=policy(), **options())
    vectors = np.array([o.vector_enu for o in obs]); inverse = np.linalg.inv(vectors[:, [0, 2]])
    sensitivity = inverse @ vectors[:, 1]
    expected = inverse @ cov @ inverse.T + np.outer(sensitivity, sensitivity) * 1e-6
    assert [out.east, out.up] == pytest.approx(TRUTH[[0, 2]])
    assert out.covariance_eu == pytest.approx(expected)
    assert np.array_equal(cov, original)
    assert out.degrees_of_freedom == 0 and out.scientific_readiness == "NOT_VALIDATED"
    assert out.to_dict()["units"] == "m/year"
    with pytest.raises(ValueError): out.covariance_eu[0, 0] = 0


def test_asynchronous_samples_on_same_velocity_interval_are_explicit():
    obs = observations()
    obs[1] = replace(obs[1], sample_times=("2025-01-03T00:00:00Z", *TIMES[1:-1], "2025-12-29T00:00:00Z"))
    out = invert_matched_velocity(obs, np.eye(2)*1e-6, coverage_policy=policy(), **options())
    coverage = out.to_dict()["time"]["coverage"]
    assert coverage[0]["actual_first"] != coverage[1]["actual_first"]
    assert out.to_dict()["time"]["mode"] == "COMMON_INTERVAL_VELOCITY"


def test_common_coordinate_epoch_is_normalized_without_conflating_observation_dates():
    obs = observations()
    obs[1] = replace(obs[1], coordinate_epoch_utc="2025-01-01T01:00:00+01:00")
    out = invert_matched_velocity(obs, np.eye(2)*1e-6, coverage_policy=policy(), **options())
    assert out.to_dict()["coordinate_epoch_utc"] == "2025-01-01T00:00:00+00:00"


@pytest.mark.parametrize("change,code", [
    ({"interval": ("2024-01-01T00:00:00Z", END)}, "TEMPORAL_MODEL_MISMATCH"),
    ({"temporal_model_id": "seasonal-plus-trend-v2"}, "TEMPORAL_MODEL_MISMATCH"),
    ({"reference_id": "different-zero"}, "DATUM_MISMATCH"),
    ({"frame_id": "unknown-frame"}, "DATUM_MISMATCH"),
    ({"coordinate_epoch_utc": "2024-01-01T00:00:00Z"}, "DATUM_MISMATCH"),
    ({"support_id": "nearby-roof"}, "SUPPORT_MISMATCH"),
    ({"vector_convention": "SATELLITE_TO_GROUND_ENU"}, "LOS_CONVENTION_MISMATCH"),
    ({"units": "mm/year"}, "UNIT_MISMATCH"),
    ({"sample_times": (START, END)}, "TEMPORAL_COVERAGE_INADEQUATE"),
])
def test_incompatible_velocity_records_rejected(change, code):
    obs = observations(); obs[1] = replace(obs[1], **change)
    with pytest.raises(GeodeticContractError, match=code):
        invert_matched_velocity(obs, np.eye(2), coverage_policy=policy(), **options())


def test_different_targets_require_actual_declared_kinematic_model():
    obs = observations(); obs[1] = replace(obs[1], support_id="target-b")
    opts = options(); support = opts["support"]
    opts["support"] = replace(support, member_support_ids=("target-a", "target-b"))
    with pytest.raises(GeodeticContractError, match="SUPPORT_MISMATCH"):
        invert_matched_velocity(obs, np.eye(2), coverage_policy=policy(), **opts)
    opts["support"] = replace(opts["support"], mode="KINEMATIC_MODEL", kinematic_model_id="rigid-foundation-survey-v1")
    out = invert_matched_velocity(obs, np.eye(2), coverage_policy=policy(), **opts)
    assert out.to_dict()["physical_support_verified_here"] is False
    assert out.scientific_readiness == "NOT_VALIDATED"


def test_missing_association_or_support_uncertainty_rejected():
    opts = options(); opts["support"] = replace(opts["support"], association_evidence_id="")
    with pytest.raises(GeodeticContractError, match="TEXT_REQUIRED"):
        invert_matched_velocity(observations(), np.eye(2), coverage_policy=policy(), **opts)
    opts = options(); opts["support"] = replace(opts["support"], covariance_components=("LOS",))
    with pytest.raises(GeodeticContractError, match="COVARIANCE_SCOPE_INCOMPLETE"):
        invert_matched_velocity(observations(), np.eye(2), coverage_policy=policy(), **opts)


@pytest.mark.parametrize("change", [{"independent_of_los": False}, {"independent_of_los": "true"},
                                     {"los_cross_covariance": (1e-12, 0.)}])
def test_north_correlation_is_not_silently_discarded(change):
    opts = options(); opts["north"] = replace(opts["north"], **change)
    with pytest.raises(GeodeticContractError, match="CORRELATED_NORTH_UNSUPPORTED"):
        invert_matched_velocity(observations(), np.eye(2), coverage_policy=policy(), **opts)


def test_unknown_north_uncertainty_not_treated_as_zero():
    opts = options(); opts["north"] = replace(opts["north"], sigma=None)
    with pytest.raises(GeodeticContractError):
        invert_matched_velocity(observations(), np.eye(2), coverage_policy=policy(), **opts)


def test_parallel_geometry_and_singular_covariance_fail():
    obs = observations(); obs[1] = replace(obs[1], vector_enu=obs[0].vector_enu)
    with pytest.raises(GeodeticContractError, match="LOS_INVERSION_REJECTED"):
        invert_matched_velocity(obs, np.eye(2), coverage_policy=policy(), **options())
    with pytest.raises(GeodeticContractError, match="COVARIANCE_SINGULAR"):
        invert_matched_velocity(observations(), np.ones((2, 2)), coverage_policy=policy(), **options())


def test_exact_displacement_requires_actual_exact_endpoint_observations():
    obs = observations("m")
    out = invert_matched_displacement(obs, np.eye(2), **options("m"))
    assert [out.east, out.up] == pytest.approx(TRUTH[[0, 2]])
    assert out.to_dict()["time"]["mode"] == "EXACT_EPOCHS"
    obs[1] = replace(obs[1], sample_times=("2025-01-02T00:00:00Z", *TIMES[1:]))
    with pytest.raises(GeodeticContractError, match="UNOBSERVED_EXACT_EPOCH"):
        invert_matched_displacement(obs, np.eye(2), **options("m"))


def test_model_evaluated_displacement_retains_labels_and_rejects_extrapolation():
    obs = [replace(o, time_mode="MODEL_EVALUATED", model_evidence_id=f"model-{o.orbit}",
                   reference_epoch="2025-01-02T00:00:00Z", epoch="2025-12-29T00:00:00Z") for o in observations("m")]
    out = invert_matched_displacement(obs, np.eye(2), coverage_policy=policy(), **options("m"))
    assert out.to_dict()["time"]["mode"] == "MODEL_EVALUATED"
    assert out.to_dict()["time"]["temporal_model_fitted_here"] is False
    obs = [replace(o, epoch="2026-01-02T00:00:00Z") for o in obs]
    with pytest.raises(GeodeticContractError, match="EXTRAPOLATION_UNSUPPORTED"):
        invert_matched_displacement(obs, np.eye(2), coverage_policy=policy(), **options("m"))


def test_model_evaluated_displacement_requires_model_evidence():
    obs = [replace(o, time_mode="MODEL_EVALUATED", model_evidence_id=None) for o in observations("m")]
    with pytest.raises(GeodeticContractError, match="TEXT_REQUIRED"):
        invert_matched_displacement(obs, np.eye(2), coverage_policy=policy(), **options("m"))

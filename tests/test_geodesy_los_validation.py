"""Synthetic contract tests; no SAR or GNSS observation evidence is implied."""
import numpy as np
import pytest

from insar_monitor.geodesy.los_validation import (
    GeodeticFrame,
    SurveyedReflectorTie,
    validate_gnss_enu_los_scope,
)


def scope(**overrides):
    tie_cov = np.diag([1e-6, 1e-6, 1e-6])
    covariance = np.zeros((15, 15))
    covariance[3, 3] = 4e-6  # East displacement at the non-reference epoch.
    covariance[6:9, 6:9] = tie_cov
    covariance[3, 6] = covariance[6, 3] = .5e-6
    return {
        "observation_ids": ("S1A_20250101", "S1A_20250113"),
        "acquisition_times_utc": ("2025-01-01T06:00:00Z", "2025-01-13T06:00:00Z"),
        "reference_observation_id": "S1A_20250101",
        "enu_deltas_from_reference_m": [[0, 0, 0], [.01, 0, 0]],
        "los_unit_vectors_enu": [[0, 0, 1], [1, 0, 0]],
        "joint_covariance": covariance,
        "geodetic_frame": GeodeticFrame("ITRF2020", "EVRF2019", "2025.0"),
        "reflector_tie": SurveyedReflectorTie(
            "TENV3", (.1, 0, 0), tuple(map(tuple, tie_cov)), "ITRF2020", "EVRF2019",
            "2025.0", "2024-09-01T12:00:00Z", True, "tie-survey-17",
        ),
        "control_ids": ("TENV3", "CBW1"),
        "independent_control_ids": ("CBW1",),
        "fitted_control_ids": ("TENV3",),
        "epoch_matching_evidence_id": "epoch-match-v1",
        "geometry_uncertainty_source_id": "orbit-geometry-cov-v1",
        "phase_branch_status": "resolved",
        "phase_branch_evidence_id": "branch-review-v1",
        **overrides,
    }


def test_date_specific_los_includes_surveyed_tie_and_reference_epoch():
    result = validate_gnss_enu_los_scope(**scope())
    assert result.disposition == "READY_FOR_SCOPED_EVALUATOR"
    assert result.science_readiness == "NOT_VALIDATED"
    assert result.projected_los_m == pytest.approx((0, .11))
    assert result.projected_covariance_m2[0] == pytest.approx((0, 0))
    assert result.projected_covariance_m2[1][1] == pytest.approx(7e-6)


def test_missing_tie_or_control_is_blocked():
    result = validate_gnss_enu_los_scope(**scope(reflector_tie=None, control_ids=()))
    assert result.disposition == "BLOCKED"
    assert "missing_surveyed_arp_to_reflector_tie" in result.blockers
    assert "missing_control_observations" in result.blockers
    assert result.projected_los_m is None
    assert result.science_readiness == "NOT_VALIDATED"


def test_ambiguous_phase_branch_is_inconclusive_without_residual_repair():
    result = validate_gnss_enu_los_scope(**scope(phase_branch_status="ambiguous"))
    assert result.disposition == "INCONCLUSIVE"
    assert result.projected_los_m == pytest.approx((0, .11))
    assert any("no residual-based branch correction" in note for note in result.notes)
    assert result.science_readiness == "NOT_VALIDATED"


def test_independent_controls_must_not_be_used_for_fitting():
    result = validate_gnss_enu_los_scope(**scope(fitted_control_ids=("TENV3", "CBW1")))
    assert result.disposition == "BLOCKED"
    assert "independent_controls_overlap_fitted_controls" in result.blockers


def test_epoch_matching_requires_utc_timestamps_and_evidence():
    result = validate_gnss_enu_los_scope(**scope(
        acquisition_times_utc=("2025-01-01T06:00:00+02:00", "2025-01-13T06:00:00Z"),
        epoch_matching_evidence_id="",
    ))
    assert result.disposition == "BLOCKED"
    assert "acquisition_times_must_be_ordered_utc" in result.blockers
    assert "missing_epoch_matching_evidence" in result.blockers


def test_tie_must_match_datum_epoch_and_verified_mount():
    tie = scope()["reflector_tie"]
    bad_tie = SurveyedReflectorTie(
        tie.station_id, tie.reflector_minus_arp_enu_m, tie.covariance_enu_m2,
        tie.horizontal_frame, "other-datum", tie.coordinate_epoch, tie.survey_epoch_utc,
        False, tie.source_id,
    )
    result = validate_gnss_enu_los_scope(**scope(reflector_tie=bad_tie))
    assert result.disposition == "BLOCKED"
    assert "reflector_tie_frame_mismatch" in result.blockers
    assert "reflector_mounting_stability_unverified" in result.blockers


def test_geometry_vectors_must_be_per_date_unit_vectors():
    with pytest.raises(ValueError, match="unit ENU vector"):
        validate_gnss_enu_los_scope(**scope(los_unit_vectors_enu=[[0, 0, 1], [2, 0, 0]]))


def test_joint_covariance_must_include_cross_source_uncertainty_consistently():
    args = scope()
    args["joint_covariance"][6, 6] = 2e-6  # Disagrees with the surveyed tie covariance.
    with pytest.raises(ValueError, match="Tie covariance must match"):
        validate_gnss_enu_los_scope(**args)

from copy import deepcopy
import json

import numpy as np
import pytest
from scipy.io import savemat

from psinsar.io import Result
from psinsar.model import InputError
from psinsar.validation import compare_results, load_reference_mat, REFERENCE_SCHEMA


def products(points=16, epochs=9):
    days = np.datetime64("2025-01-01") + np.arange(epochs) * 12
    years = np.arange(epochs) * 12 / 365.25
    velocity = np.linspace(-8, 11, points)
    series = velocity[:, None] * years
    metadata = {"wavelength_m": .05546576, "los_positive": "towards_satellite",
                "displacement_units": "mm", "velocity_units": "mm/year", "year_days": 365.25,
                "phase_convention": "secondary_minus_reference", "input_sha256": "a" * 64}
    arrays = {"point_ids": np.arange(points) + 101, "dates": days,
              "component_labels": np.zeros(points, dtype=int), "displacement_mm": series,
              "velocity_mm_year": velocity, "fit_ok": np.ones(points, dtype=bool)}
    candidate = Result(arrays=deepcopy(arrays), metadata=deepcopy(metadata))
    metadata.update(upstream_repository="https://github.com/dbekaert/StaMPS", upstream_commit="c" * 40,
                    source_input_sha256="a" * 64, validation_source="StaMPS")
    return candidate, Result(arrays=deepcopy(arrays), metadata=metadata)


def compare(c, r, **kwargs):
    return compare_results(c, r, reference_point_id=101, reference_date="2025-01-01", **kwargs)


def test_exact_match_has_scoped_numerical_pass_without_scientific_claim():
    c, r = products()
    report = compare(c, r)
    assert report["numerical_pass"] is True
    assert report["scientific_validated"] is False
    assert report["production_ready"] is False
    assert report["displacement_mm"]["count"] == 15 * 8
    assert report["velocity_mm_year"]["count"] == 15
    assert report["scope"]["compared_point_ids"] == list(range(101, 117))
    json.dumps(report, allow_nan=False)


def test_only_explicit_spatial_and_temporal_datum_changes_are_aligned():
    c, r = products()
    common = np.sin(np.arange(9)) * 3
    r.arrays["displacement_mm"] += common[None]
    r.arrays["velocity_mm_year"] += 4
    # A different temporal zero at date 3, with a spatially common signal.
    r.arrays["displacement_mm"] -= r.arrays["displacement_mm"][:, [3]]
    report = compare(c, r)
    assert report["numerical_pass"]
    assert report["displacement_mm"]["max_absolute"] < 1e-12


def test_linear_trend_error_is_not_fitted_away():
    c, r = products()
    c.arrays["displacement_mm"][4] += np.arange(9) * .8
    c.arrays["velocity_mm_year"][4] += 3
    report = compare(c, r)
    assert not report["numerical_pass"]
    assert report["velocity_mm_year"]["max_absolute"] == pytest.approx(3)
    assert report["displacement_mm"]["max_absolute"] == pytest.approx(6.4)


def test_integer_cycle_step_is_reported_and_fails_even_when_sparse():
    c, r = products(points=100)
    cycle = c.metadata["wavelength_m"] * 500
    c.arrays["displacement_mm"][4, 5:] += cycle
    report = compare(c, r)
    assert not report["numerical_pass"]
    assert report["integer_cycle_diagnostics"]["samples_near_nonzero_integer_cycle"] == 4
    assert report["integer_cycle_diagnostics"]["adjacent_date_differences_near_nonzero_integer_cycle"] == 1


def test_no_date_cropping_and_no_implicit_anchor_replacement():
    c, r = products()
    r.arrays["dates"][3] += np.timedelta64(1, "D")
    with pytest.raises(InputError, match="match exactly"):
        compare(c, r)
    c, r = products()
    r.arrays["point_ids"][0] = 777
    with pytest.raises(InputError, match="selected in both"):
        compare(c, r)


@pytest.mark.parametrize("field,value", [("los_positive", "away_from_satellite"), ("displacement_units", "m"), ("wavelength_m", .03), ("year_days", 365)])
def test_incompatible_physics_rejected(field, value):
    c, r = products()
    r.metadata[field] = value
    with pytest.raises(InputError):
        compare(c, r)


def test_provenance_requires_exact_commit_and_same_input_hash():
    c, r = products()
    r.metadata["upstream_commit"] = "master"
    with pytest.raises(InputError, match="40-digit"):
        compare(c, r)
    c, r = products()
    r.metadata["source_input_sha256"] = "b" * 64
    with pytest.raises(InputError, match="differ"):
        compare(c, r)
    report = compare(c, r, require_provenance=False)
    assert report["provenance"]["consistent"] is False
    assert not report["scientific_validated"]


def test_other_components_are_explicitly_outside_scope():
    c, r = products(points=24)
    c.arrays["component_labels"][14:] = 1
    r.arrays["component_labels"][14:] = 99
    c.arrays["displacement_mm"][14:] += 99999
    report = compare(c, r)
    assert report["numerical_pass"]
    assert report["scope"]["common_points_in_scope"] == 14
    assert len(report["scope"]["common_points_outside_scope"]) == 10
    r.arrays["component_labels"][13] = 99
    report = compare(c, r)
    assert not report["numerical_pass"]
    assert report["scope"]["component_membership_mismatch_point_ids"] == [114]


def test_missing_support_does_not_silently_pass():
    c, r = products()
    c.arrays["displacement_mm"][5, 4] = np.nan
    report = compare(c, r)
    assert not report["numerical_pass"]
    assert report["support"]["displacement_valid_fraction"] == pytest.approx(119 / 120)
    assert report["displacement_mm"]["max_absolute"] == 0
    c.arrays["displacement_mm"][0, 0] = np.nan
    with pytest.raises(InputError, match="common anchor"):
        compare(c, r)


def test_duplicate_ids_and_too_few_common_points_rejected():
    c, r = products()
    r.arrays["point_ids"][2] = r.arrays["point_ids"][1]
    with pytest.raises(InputError, match="unique"):
        compare(c, r)
    c, r = products(points=6)
    with pytest.raises(InputError, match="need 10"):
        compare(c, r)


def test_matlab_reference_contract_roundtrip(tmp_path):
    c, r = products()
    path = tmp_path / "reference.mat"
    savemat(path, {
        "reference_schema": REFERENCE_SCHEMA, "point_ids": r.point_ids[:, None],
        "dates_yyyymmdd": np.array([str(d).replace("-", "") for d in r.arrays["dates"]], dtype=object)[:, None],
        "displacement_mm": r.displacement_mm, "velocity_mm_year": r.velocity_mm_year[:, None],
        "component_labels": r.arrays["component_labels"][:, None], "metadata_json": json.dumps(r.metadata),
    })
    loaded = load_reference_mat(path)
    assert compare(c, loaded)["numerical_pass"]
    raw = {"reference_schema": REFERENCE_SCHEMA, "point_ids": r.point_ids,
           "dates_yyyymmdd": np.array([int(str(d).replace("-", "")) for d in r.arrays["dates"]]),
           "displacement_mm": r.displacement_mm.T, "velocity_mm_year": r.velocity_mm_year,
           "component_labels": r.arrays["component_labels"], "metadata_json": json.dumps(r.metadata)}
    savemat(path, raw)
    with pytest.raises(InputError, match="shapes"):
        load_reference_mat(path)

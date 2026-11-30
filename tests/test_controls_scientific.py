"""Explicit synthetic controls for numerical/contract tests, never science evidence."""
from copy import deepcopy
from dataclasses import FrozenInstanceError
import hashlib
import json

import numpy as np
import pytest

from insar_monitor.controls import (
    MAX_OBSERVATIONS, GeodeticContractError, interpolate_controls,
    load_control_bundle, parse_control_bundle, project_gnss_to_los,
)
from insar_monitor.geodesy._validation import canonical_hash


def seal_control_document(document):
    """Test-only checksum helper; a self-hash never establishes physical truth."""
    document["content_sha256"] = canonical_hash({k: v for k, v in document.items() if k != "content_sha256"})
    return document


def control_document(*, kind="GNSS_ENU", units="mm"):
    """Small correlated four-endpoint fixture for cross-module numerical tests."""
    dates = ["2025-01-01T00:00:00Z", "2025-01-13T00:00:00Z"]
    dim = 3 if kind == "GNSS_ENU" else 1
    segments, observations = [], []
    for station_index, station in enumerate(("target", "reference")):
        reference_id = "displacement-origin" if dim == 3 else "leveling-reference"
        segments.append({"segment_id": station + "-segment", "station_id": station,
                         "support_id": station + "-support", "start_utc": "2024-12-01T00:00:00Z",
                         "end_utc": "2025-02-01T00:00:00Z", "antenna_id": "ANT-1" if dim == 3 else "NOT_APPLICABLE_LEVELING",
                         "reference_id": reference_id, "change_description": "No changes in this synthetic segment"})
        for index, (date, label) in enumerate(zip(dates, ("start", "end"))):
            identifier = station + "-" + label
            enu = [0.0, 0.0, 0.0] if index == 0 else ([3.0, 4.0, 5.0] if station_index == 0 else [1.0, 1.0, 1.0])
            observations.append({"observation_id": identifier, "station_id": station,
                                 "support_id": station + "-support", "physical_cluster_id": station + "-cluster",
                                 "epoch_utc": date, "role": "VALIDATION", "segment_id": station + "-segment",
                                 "source_id": "synthetic-controls", "quality_status": "ACCEPTED",
                                 "support_location": {"horizontal_crs": "EPSG:4326", "longitude_deg": 4.8 + station_index * 0.01,
                                                      "latitude_deg": 52.1 + station_index * 0.01},
                                 "time_support": {"kind": "INSTANT", "start_utc": date, "end_utc": date},
                                 "observation_mode": "OBSERVED", "lineage_ids": [identifier],
                                 "benchmark_reference_id": None if dim == 3 else reference_id,
                                 "values": enu if dim == 3 else [enu[2]]})
    # Four variance units per component and 0.5 shared covariance between epochs/stations.
    cov = 3.5 * np.eye(4 * dim) + 0.5 * np.kron(np.ones((4, 4)), np.eye(dim))
    return seal_control_document({
        "schema_version": "insar-controls/1", "kind": kind, "quantity": "DISPLACEMENT", "time_scale": "UTC",
        "frame_id": "ITRF2020", "coordinate_epoch_utc": "2020-01-01T00:00:00Z",
        "reference_epoch_utc": dates[0], "height_datum": "ELLIPSOIDAL_GRS80" if dim == 3 else "SYNTHETIC_BENCHMARK_DATUM",
        "units": units, "covariance_units": units + "2", "covariance_scope": "Full synthetic measurement covariance",
        "uncertainty_exclusions": ["Physical local tie is not supplied by this fixture"],
        "sources": [{"source_id": "synthetic-controls", "uri": "fixture://synthetic-controls",
                     "sha256": hashlib.sha256(b"explicit synthetic control source").hexdigest(), "processing_version": "test-v1"}],
        "segments": segments, "observations": observations, "covariance": cov.tolist(), "parent_bundle_ids": [],
    })


def geometry_source():
    return {"source_id": "synthetic-geometry", "uri": "fixture://synthetic-geometry",
            "sha256": hashlib.sha256(b"explicit synthetic LOS vectors").hexdigest(), "processing_version": "test-v1"}


def project(bundle, *, ids=None, vectors=None, **kwargs):
    """Test-only explicit geometry binding, not an application selection rule."""
    ids = list(bundle.observation_ids) if ids is None else ids
    lookup = {x.observation_id: x for x in bundle.observations}
    settings = dict(frame_id=bundle.frame_id, coordinate_epoch_utc=bundle.coordinate_epoch_utc.isoformat(),
                    reference_epoch_utc=bundle.reference_epoch_utc.isoformat(),
                    geometry_epochs_utc=[lookup[x].epoch_utc.isoformat() for x in ids],
                    support_ids=[lookup[x].support_id for x in ids], geometry_provenance=geometry_source(),
                    required_role="VALIDATION")
    settings.update(kwargs)
    if vectors is None:
        vectors = [[0.6, 0.0, 0.8] for _ in ids]
    return project_gnss_to_los(bundle, ids, vectors, **settings)


@pytest.mark.parametrize("units,scale", [("m", 1.0), ("cm", 0.01), ("mm", 0.001)])
def test_import_scales_values_and_complete_correlated_covariance(units, scale):
    doc = control_document(units=units)
    bundle = parse_control_bundle(doc)
    np.testing.assert_allclose(bundle.values_m[1], np.array([3.0, 4.0, 5.0]) * scale)
    assert bundle.covariance_m2[0, 0] == pytest.approx(4.0 * scale ** 2)
    assert bundle.covariance_m2[0, 3] == pytest.approx(0.5 * scale ** 2)
    assert bundle.observations[0].role == "VALIDATION"
    assert bundle.import_content_sha256 == doc["content_sha256"]


def test_arrays_are_copied_read_only_and_metadata_is_frozen():
    doc = control_document()
    bundle = parse_control_bundle(doc)
    doc["observations"][1]["values"][0] = 999.0
    doc["covariance"][0][0] = 999.0
    assert bundle.values_m[1, 0] == pytest.approx(0.003)
    assert bundle.covariance_m2[0, 0] == pytest.approx(4e-6)
    with pytest.raises(ValueError):
        bundle.values_m[0, 0] = 1
    with pytest.raises(ValueError):
        bundle.covariance_m2[0, 0] = 1
    with pytest.raises(FrozenInstanceError):
        bundle.observations[0].role = "ESTIMATION"


def test_normalized_round_trip_preserves_identity_and_full_covariance(tmp_path):
    bundle = parse_control_bundle(control_document())
    doc = bundle.to_dict()
    assert doc["units"] == "m" and doc["covariance_units"] == "m2"
    assert doc["content_sha256"] == bundle.bundle_id
    path = tmp_path / "controls.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    loaded = load_control_bundle(path)
    assert loaded.bundle_id == bundle.bundle_id
    np.testing.assert_array_equal(loaded.values_m, bundle.values_m)
    np.testing.assert_array_equal(loaded.covariance_m2, bundle.covariance_m2)


@pytest.mark.parametrize("key", ["time_scale", "frame_id", "covariance", "sources", "segments", "content_sha256"])
def test_missing_required_contract_is_rejected(key):
    doc = control_document()
    del doc[key]
    with pytest.raises(GeodeticContractError, match="CONTROL_SCHEMA_INVALID"):
        parse_control_bundle(doc)


@pytest.mark.parametrize("scale", ["GPS", "TAI"])
def test_utc_labels_cannot_hide_unsupported_timescales(scale):
    doc = control_document()
    doc["time_scale"] = scale
    seal_control_document(doc)
    with pytest.raises(GeodeticContractError, match="CONTROL_TIME_SCALE_UNSUPPORTED"):
        parse_control_bundle(doc)


@pytest.mark.parametrize("field", ["coordinate_epoch_utc", "reference_epoch_utc"])
def test_naive_frame_and_reference_times_rejected(field):
    doc = control_document()
    doc[field] = "2025-01-01T00:00:00"
    seal_control_document(doc)
    with pytest.raises(GeodeticContractError, match="UTC_REQUIRED"):
        parse_control_bundle(doc)


@pytest.mark.parametrize("bad_value", [True, "1", None, float("nan"), float("inf")])
def test_numeric_coercion_and_nonfinite_measurements_rejected(bad_value):
    doc = control_document()
    doc["observations"][0]["values"][0] = bad_value
    with pytest.raises(GeodeticContractError, match="ARRAY_"):
        parse_control_bundle(doc)


@pytest.mark.parametrize("units,covariance_units", [("feet", "feet2"), ("mm", "m2"), ("mm/year", "mm2/year2")])
def test_unrecognized_or_mismatched_units_rejected(units, covariance_units):
    doc = control_document()
    doc.update(units=units, covariance_units=covariance_units)
    with pytest.raises(GeodeticContractError, match="CONTROL_UNITS_INVALID"):
        parse_control_bundle(doc)


def test_tampered_values_or_source_receipt_rejected():
    for mutate in (lambda d: d["observations"][1]["values"].__setitem__(0, 4.0),
                   lambda d: d["sources"][0].__setitem__("sha256", "a" * 64)):
        doc = control_document()
        mutate(doc)
        with pytest.raises(GeodeticContractError, match="CONTROL_CONTENT_HASH_MISMATCH"):
            parse_control_bundle(doc)


@pytest.mark.parametrize("kind", ["asymmetric", "indefinite", "missing_cross_terms"])
def test_invalid_or_incomplete_covariance_rejected(kind):
    doc = control_document()
    if kind == "asymmetric":
        doc["covariance"][0][1] = 1.0
    elif kind == "indefinite":
        doc["covariance"][0][1] = doc["covariance"][1][0] = 100.0
    else:
        doc["covariance"] = [np.eye(3).tolist() for _ in range(4)]
    seal_control_document(doc)
    with pytest.raises(GeodeticContractError, match="COVARIANCE_|ARRAY_SHAPE"):
        parse_control_bundle(doc)


@pytest.mark.parametrize("mutation,code", [
    (lambda d: d["observations"][1].__setitem__("observation_id", "target-start"), "CONTROL_OBSERVATION_ID_DUPLICATE"),
    (lambda d: d["observations"][0].__setitem__("role", "INDEPENDENT"), "CONTROL_ROLE_INVALID"),
    (lambda d: d["observations"][0].__setitem__("station_id", "different-station"), "CONTROL_SUPPORT_MISMATCH"),
    (lambda d: d["observations"][0].__setitem__("source_id", "unknown-source"), "CONTROL_PROVENANCE_MISSING"),
    (lambda d: d["observations"][0].__setitem__("segment_id", "unknown-segment"), "CONTROL_PROVENANCE_MISSING"),
    (lambda d: d["observations"][1]["support_location"].__setitem__("latitude_deg", 53.0), "CONTROL_SUPPORT_ID_CONFLICT"),
    (lambda d: d["sources"][0].__setitem__("sha256", "not-a-hash"), "CONTROL_SOURCE_HASH_INVALID"),
    (lambda d: d["observations"][0].__setitem__("lineage_ids", ["some-other-observation"]), "CONTROL_LINEAGE_INVALID"),
])
def test_identity_and_provenance_inconsistencies_rejected(mutation, code):
    doc = control_document()
    mutation(doc)
    seal_control_document(doc)
    with pytest.raises(GeodeticContractError, match=code):
        parse_control_bundle(doc)


def test_loader_rejects_duplicate_json_keys_and_nonfinite_tokens(tmp_path):
    for text in ('{"schema_version":"a","schema_version":"b"}', '{"bad":NaN}'):
        path = tmp_path / "invalid.json"
        path.write_text(text, encoding="utf-8")
        with pytest.raises(GeodeticContractError, match="CONTROL_DUPLICATE_JSON_KEY|CONTROL_NUMBER_INVALID"):
            load_control_bundle(path)


def test_import_is_bounded_before_dense_covariance_work():
    doc = control_document()
    doc["observations"] = [doc["observations"][0]] * (MAX_OBSERVATIONS + 1)
    with pytest.raises(GeodeticContractError, match="CONTROL_SIZE_INVALID"):
        parse_control_bundle(doc)


def test_projection_matches_independent_analytic_values_and_cross_epoch_covariance():
    bundle = parse_control_bundle(control_document())
    result = project(bundle)
    # .6*E + .8*U; component-independent shared errors yield .5*(.6^2+.8^2) mm2.
    np.testing.assert_allclose(result.values_m, [0, 0.0058, 0, 0.0014], rtol=0, atol=1e-15)
    expected = np.full((4, 4), 0.5e-6)
    np.fill_diagonal(expected, 4e-6)
    np.testing.assert_allclose(result.covariance_m2, expected, rtol=0, atol=1e-20)
    contrast = np.array([-1, 1, 1, -1])
    assert contrast @ result.values_m == pytest.approx(0.0044)
    assert contrast @ result.covariance_m2 @ contrast == pytest.approx(14e-6)
    assert result.scientific_readiness == "NOT_VALIDATED"
    assert result.observations[1].lineage_ids == ("target-end",)
    assert result.to_dict()["geometry_provenance"] == geometry_source()
    with pytest.raises(ValueError):
        result.los_enu[0, 0] = 2


def test_projection_respects_selection_order_and_signed_geometry():
    bundle = parse_control_bundle(control_document())
    result = project(bundle, ids=["reference-end", "target-end"], vectors=[[0, 0, 1], [-1, 0, 0]])
    np.testing.assert_allclose(result.values_m, [0.001, -0.003])
    # Different ENU components have zero cross covariance in this known fixture.
    assert result.covariance_m2[0, 1] == pytest.approx(0)
    assert result.observation_ids == ("reference-end", "target-end")


@pytest.mark.parametrize("kwargs,code", [
    ({"frame_id": "ITRF2014"}, "CONTROL_FRAME_EPOCH_MISMATCH"),
    ({"coordinate_epoch_utc": "2020-01-02T00:00:00Z"}, "CONTROL_FRAME_EPOCH_MISMATCH"),
    ({"reference_epoch_utc": "2025-01-02T00:00:00Z"}, "CONTROL_FRAME_EPOCH_MISMATCH"),
    ({"support_ids": ["wrong"] * 4}, "CONTROL_SUPPORT_MISMATCH"),
    ({"geometry_epochs_utc": ["2025-01-01T00:00:01Z"] * 4}, "CONTROL_GEOMETRY_EPOCH_MISMATCH"),
    ({"required_role": "ESTIMATION"}, "CONTROL_ROLE_MISMATCH"),
    ({"vectors": [[0, 0, 2]] * 4}, "CONTROL_LOS_NOT_UNIT"),
])
def test_projection_refuses_incompatible_scope(kwargs, code):
    bundle = parse_control_bundle(control_document())
    with pytest.raises(GeodeticContractError, match=code):
        project(bundle, **kwargs)


def test_projection_rejects_rejected_controls_and_duplicate_selection():
    doc = control_document()
    doc["observations"][0]["quality_status"] = "REJECTED"
    with pytest.raises(GeodeticContractError, match="CONTROL_QUALITY_NOT_ACCEPTED"):
        project(parse_control_bundle(seal_control_document(doc)))
    bundle = parse_control_bundle(control_document())
    with pytest.raises(GeodeticContractError, match="CONTROL_OBSERVATION_ID_INVALID"):
        project(bundle, ids=["target-start", "target-start"])


def test_leveling_retains_up_and_benchmark_relationship_without_los_shortcut():
    doc = control_document(kind="LEVELING_UP")
    bundle = parse_control_bundle(doc)
    np.testing.assert_allclose(bundle.values_m[:, 0], [0, 0.005, 0, 0.001])
    assert bundle.observations[0].benchmark_reference_id == "leveling-reference"
    with pytest.raises(GeodeticContractError, match="CONTROL_OBSERVABLE_MISMATCH"):
        project(bundle)
    doc["observations"][0]["benchmark_reference_id"] = "another-benchmark"
    with pytest.raises(GeodeticContractError, match="CONTROL_LEVELING_REFERENCE_MISMATCH"):
        parse_control_bundle(seal_control_document(doc))


def interpolation_args(bundle):
    targets = [{"observation_id": "target-mid", "left_id": "target-start", "right_id": "target-end",
                "epoch_utc": "2025-01-07T00:00:00Z"}]
    source = geometry_source()
    source.update(source_id="synthetic-interpolation", uri="fixture://explicit-linear-model")
    return dict(targets=targets, model_covariance_m2=np.eye(bundle.dimension) * 0.25e-6,
                model_cross_covariance_m2=np.zeros((bundle.dimension, bundle.values_m.size)),
                model_provenance=source, max_gap_seconds=12 * 86400)


def test_linear_interpolation_propagates_correlated_input_and_model_cross_terms():
    bundle = parse_control_bundle(control_document())
    kwargs = interpolation_args(bundle)
    kwargs["model_cross_covariance_m2"][:, :3] = np.eye(3) * 0.1e-6
    kwargs["model_cross_covariance_m2"][:, 3:6] = np.eye(3) * 0.1e-6
    result = interpolate_controls(bundle, **kwargs)
    np.testing.assert_allclose(result.values_m[0], [0.0015, 0.002, 0.0025])
    # Input: (4+4+2*.5)/4=2.25 mm2; model .25; cross terms .2 => 2.7 mm2.
    np.testing.assert_allclose(result.covariance_m2, np.eye(3) * 2.7e-6, rtol=0, atol=1e-20)
    assert result.observations[0].observation_mode == "MODEL_EVALUATED"
    assert result.observations[0].lineage_ids == ("target-end", "target-start")
    assert result.observations[0].role == "VALIDATION"
    assert result.parent_bundle_ids == (bundle.bundle_id,)
    assert result.bundle_id == result.to_dict()["content_sha256"]


@pytest.mark.parametrize("target", ["2024-12-31T00:00:00Z", "2025-01-01T00:00:00Z", "2025-01-14T00:00:00Z"])
def test_interpolation_never_extrapolates_or_relabels_an_observed_epoch(target):
    bundle = parse_control_bundle(control_document())
    kwargs = interpolation_args(bundle)
    kwargs["targets"][0]["epoch_utc"] = target
    with pytest.raises(GeodeticContractError, match="CONTROL_INTERPOLATION_OUTSIDE_SUPPORT"):
        interpolate_controls(bundle, **kwargs)


@pytest.mark.parametrize("change", ["antenna", "reference", "role", "support"])
def test_interpolation_cannot_cross_physical_or_usage_boundaries(change):
    doc = control_document()
    if change in {"antenna", "reference"}:
        new_segment = deepcopy(doc["segments"][0])
        doc["segments"][0]["end_utc"] = "2025-01-05T00:00:00Z"
        new_segment.update(segment_id="after-change", start_utc="2025-01-05T00:00:00Z",
                           change_description="Explicit synthetic equipment/reference change")
        new_segment["antenna_id" if change == "antenna" else "reference_id"] = "changed"
        doc["segments"].append(new_segment)
        doc["observations"][1]["segment_id"] = "after-change"
    elif change == "role":
        doc["observations"][1]["role"] = "ESTIMATION"
    else:
        new_segment = deepcopy(doc["segments"][0])
        new_segment.update(segment_id="other-support-segment", support_id="other-support")
        doc["segments"].append(new_segment)
        doc["observations"][1].update(segment_id="other-support-segment", support_id="other-support")
    bundle = parse_control_bundle(seal_control_document(doc))
    with pytest.raises(GeodeticContractError, match="CONTROL_INTERPOLATION_BOUNDARY"):
        interpolate_controls(bundle, **interpolation_args(bundle))


def test_interval_mean_is_preserved_and_not_interpolated_as_an_instant():
    doc = control_document()
    doc["observations"][0]["time_support"].update(kind="INTERVAL_MEAN", end_utc="2025-01-02T00:00:00Z")
    bundle = parse_control_bundle(seal_control_document(doc))
    result = project(bundle)
    assert result.observations[0].temporal_support == "INTERVAL_MEAN"
    with pytest.raises(GeodeticContractError, match="CONTROL_INTERPOLATION_TIME_SUPPORT"):
        interpolate_controls(bundle, **interpolation_args(bundle))


@pytest.mark.parametrize("field", ["model_covariance_m2", "model_cross_covariance_m2"])
def test_missing_interpolation_uncertainty_is_not_zero(field):
    bundle = parse_control_bundle(control_document())
    kwargs = interpolation_args(bundle)
    kwargs[field] = None
    with pytest.raises(GeodeticContractError, match="ARRAY_REQUIRED"):
        interpolate_controls(bundle, **kwargs)


def test_joint_covariance_and_gap_policy_are_enforced():
    bundle = parse_control_bundle(control_document())
    kwargs = interpolation_args(bundle)
    kwargs["model_cross_covariance_m2"][:] = 1.0
    with pytest.raises(GeodeticContractError, match="COVARIANCE_INDEFINITE"):
        interpolate_controls(bundle, **kwargs)
    kwargs = interpolation_args(bundle)
    kwargs["max_gap_seconds"] = 86400
    with pytest.raises(GeodeticContractError, match="CONTROL_INTERPOLATION_OUTSIDE_SUPPORT"):
        interpolate_controls(bundle, **kwargs)


def test_interpolation_retains_covariance_between_modeled_output_epochs():
    bundle = parse_control_bundle(control_document())
    kwargs = interpolation_args(bundle)
    kwargs["targets"] = [
        {"observation_id": "quarter", "left_id": "target-start", "right_id": "target-end", "epoch_utc": "2025-01-04T00:00:00Z"},
        {"observation_id": "three-quarters", "left_id": "target-start", "right_id": "target-end", "epoch_utc": "2025-01-10T00:00:00Z"},
    ]
    kwargs["model_covariance_m2"] = np.eye(6) * 0.25e-6 + np.kron(np.ones((2, 2)), np.eye(3)) * 0.1e-6
    kwargs["model_cross_covariance_m2"] = np.zeros((6, 12))
    result = interpolate_controls(bundle, **kwargs)
    # [.75,.25] C [.25,.75]^T = 1.8125 mm2, plus .1 mm2 correlated model errors.
    np.testing.assert_allclose(result.covariance_m2[:3, 3:], np.eye(3) * 1.9125e-6)
    np.testing.assert_allclose(result.values_m[:, 2], [0.00125, 0.00375])


def test_overlapping_change_segments_are_rejected():
    doc = control_document()
    extra = deepcopy(doc["segments"][0])
    extra["segment_id"] = "overlap"
    doc["segments"].append(extra)
    with pytest.raises(GeodeticContractError, match="CONTROL_SEGMENTS_OVERLAP"):
        parse_control_bundle(seal_control_document(doc))


def test_different_station_ids_do_not_hide_shared_physical_cluster():
    doc = control_document()
    for observation in doc["observations"][2:]:
        observation["physical_cluster_id"] = "target-cluster"
    bundle = parse_control_bundle(seal_control_document(doc))
    result = project(bundle)
    assert len({item.station_id for item in result.observations}) == 2
    assert len({item.physical_cluster_id for item in result.observations}) == 1
    assert result.scientific_readiness == "NOT_VALIDATED"


def test_projection_fails_closed_on_finite_input_overflow():
    doc = control_document(units="m")
    doc["observations"][1]["values"] = [1.7e308] * 3
    bundle = parse_control_bundle(seal_control_document(doc))
    with pytest.raises(GeodeticContractError, match="CONTROL_NUMERICAL_INSTABILITY|ARRAY_NONFINITE"):
        project(bundle, vectors=[[1 / np.sqrt(3)] * 3] * 4)


@pytest.mark.parametrize("field", ["values", "covariance"])
def test_unit_scaling_cannot_silently_erase_nonzero_values(field):
    doc = control_document()
    if field == "values":
        doc["observations"][0]["values"][0] = 5e-324
    else:
        doc["covariance"][0][0] = 5e-324
    with pytest.raises(GeodeticContractError, match="CONTROL_NUMERICAL_UNDERFLOW"):
        parse_control_bundle(seal_control_document(doc))


def test_unrepresentable_coordinate_has_stable_contract_error():
    doc = control_document()
    doc["observations"][0]["support_location"]["longitude_deg"] = 10 ** 500
    with pytest.raises(GeodeticContractError, match="CONTROL_NUMBER_INVALID"):
        parse_control_bundle(doc)


def test_loader_rejects_huge_integers_nesting_and_nul_paths(tmp_path):
    with pytest.raises(GeodeticContractError, match="CONTROL_INPUT_PATH_INVALID"):
        load_control_bundle("invalid\x00path")
    for payload in (b'{"x":' + b"9" * 5000 + b"}", b'{"x":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}"):
        path = tmp_path / "malformed.json"
        path.write_bytes(payload)
        with pytest.raises(GeodeticContractError, match="CONTROL_JSON_INVALID|CONTROL_SCHEMA_INVALID"):
            load_control_bundle(path)

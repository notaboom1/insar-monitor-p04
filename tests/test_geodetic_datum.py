"""Analytical synthetic cases only; no physical validation claim."""
import numpy as np
import pytest

from insar_monitor.geodesy.datum import linear_reference, reference_timeseries, tie_external_offset
from insar_monitor.geodesy._validation import GeodeticContractError


T0, T1, T2 = (f"2025-0{i}-01T00:00:00Z" for i in (1, 2, 3))


def product():
    return linear_reference([.1, .3], [[4e-6, 1e-6], [1e-6, 9e-6]], [[0, 0], [-1, 1]],
                            source_id="sar-v1", observation_ids=["raw-a", "raw-b"], output_ids=["a", "b"],
                            frame_id="ITRF2020", coordinate_epoch_utc=T0, reference_id="internal-a", quantity="LOS", units="m",
                            covariance_scope="Complete known covariance including reference and shared errors",
                            reference_description="Subtract a, no stability assertion", epoch=T0)


def tie_options(p):
    return dict(control_indices=[1], control_ids=["survey-b"], control_roles=["ESTIMATION"],
                control_source_ids=["survey-2025"], association_evidence_ids=["measured-tie-b"],
                external_reference_id="external-frame-v1", protocol_id="offset-protocol-v1",
                independence_statement="Independently observed survey; full covariance includes shared datum terms",
                control_frame_id="ITRF2020", control_coordinate_epoch_utc=T0, control_quantity="LOS", control_units="m",
                control_time_context=p.to_dict()["time_context"])


def test_linear_contrast_full_cross_covariance_and_raw_immutability():
    x = np.array([.1, .3]); cov = np.array([[4e-6, 1e-6], [1e-6, 9e-6]])
    before_x, before_cov = x.copy(), cov.copy()
    out = linear_reference(x, cov, [[-1, 1]], source_id="sar", observation_ids=["a", "b"],
                           output_ids=["b-a"], frame_id="frame", coordinate_epoch_utc=T0, reference_id="r", quantity="LOS", units="m",
                           covariance_scope="all terms known", reference_description="explicit difference", interval=[T0, T1])
    assert out.values == pytest.approx([.2])
    assert out.covariance == pytest.approx(np.array([[11e-6]]))
    assert np.array_equal(x, before_x) and np.array_equal(cov, before_cov)
    with pytest.raises(ValueError): out.values[0] = 100
    assert out.scientific_readiness == "NOT_VALIDATED"
    assert out.datum_state == "INTERNAL_CONSENSUS_ONLY"
    assert not out.physical_stability_established


def test_spatial_temporal_gauge_invariance_does_not_establish_stability():
    x = np.array([[0., 1., 2.], [2., 3., 4.]])
    opts = dict(point_ids=["p", "q"], epochs=[T0, T1, T2], reference_weights=[1., 0.],
                reference_epoch=T0, source_id="sar-v1", frame_id="frame", coordinate_epoch_utc=T0, reference_id="p-v1",
                covariance_scope="full joint covariance supplied")
    first = reference_timeseries(x, np.eye(6), **opts)
    drifting = reference_timeseries(x + [0, 10, 100], np.eye(6), **opts)
    assert np.allclose(first.values, 0) and np.allclose(first.values, drifting.values)
    assert first.datum_state == drifting.datum_state == "INTERNAL_CONSENSUS_ONLY"
    assert not drifting.physical_stability_established
    assert first.version_id != drifting.version_id  # raw lineage retained despite same differences.
    assert np.array_equal(x, [[0, 1, 2], [2, 3, 4]])


def test_timeseries_cross_epoch_and_cross_point_covariance():
    mat = np.eye(6); mat[5, 0] = .3; mat[2, 3] = .2
    cov = mat @ mat.T
    out = reference_timeseries([[0, 1, 2], [2, 4, 8]], cov, point_ids=["a", "b"], epochs=[T0, T1, T2],
                              reference_weights=[1, 0], reference_epoch=T0, source_id="sar", frame_id="frame", coordinate_epoch_utc=T0,
                              reference_id="a", covariance_scope="full covariance")
    contrast = np.array([1, 0, -1, -1, 0, 1])
    assert out.values[-1] == pytest.approx(4)
    assert out.covariance[-1, -1] == pytest.approx(contrast @ cov @ contrast)
    assert out.covariance[-1, -1] != pytest.approx(np.diag(cov)[contrast != 0].sum())


def test_version_changes_with_reference_and_same_inputs_are_repeatable():
    a, b = product(), product()
    assert a.version_id == b.version_id and a.to_dict() == b.to_dict()
    assert a.to_dict()["time_context"]["epoch"] == "2025-01-01T00:00:00+00:00"
    assert a.to_dict()["coordinate_epoch_utc"] == "2025-01-01T00:00:00+00:00"


def test_external_tie_coordinate_epoch_compares_instants_not_timestamp_spelling():
    p = product(); opts = tie_options(p)
    opts["control_coordinate_epoch_utc"] = "2025-01-01T01:00:00+01:00"
    joint = np.zeros((3, 3)); joint[:2, :2] = p.covariance; joint[2, 2] = 1e-6
    out = tie_external_offset(p, [1.2], joint_covariance=joint, **opts)
    assert out.to_dict()["coordinate_epoch_utc"] == "2025-01-01T00:00:00+00:00"


def test_external_tie_preserves_cross_terms_and_estimation_lineage():
    p = product(); c, v, cross = p.covariance[1, 1], 4e-6, 1e-6
    joint = np.array([[0, 0, 0], [0, c, cross], [0, cross, v]])
    out = tie_external_offset(p, [1.2], joint_covariance=joint, **tie_options(p))
    assert out.values == pytest.approx([1, 1.2])
    assert out.covariance == pytest.approx(np.array([[v+c-2*cross, v-cross], [v-cross, v]]))
    assert out.datum_state == "EXTERNALLY_TIED" and not out.physical_stability_established
    body = out.to_dict()
    assert body["fitted_control_ids"] == ["survey-b"]
    assert p.version_id in body["lineage"]
    assert body["fit_metadata"]["offset"] == pytest.approx(1)
    assert body["fit_metadata"]["external_data_verified_here"] is False
    assert p.values == pytest.approx([0, .2])


@pytest.mark.parametrize("change,code", [
    ({"control_roles": ["VALIDATION"]}, "CONTROL_ROLE_INVALID"),
    ({"control_ids": ["raw-b"]}, "CONTROL_LEAKAGE"),
    ({"control_source_ids": ["sar-v1"]}, "CONTROL_SOURCE_NOT_INDEPENDENT"),
    ({"association_evidence_ids": [""]}, "TEXT_REQUIRED"),
    ({"control_units": "mm"}, "CONTROL_CONTEXT_MISMATCH"),
    ({"control_coordinate_epoch_utc": T1}, "CONTROL_CONTEXT_MISMATCH"),
    ({"control_indices": [True]}, "CONTROL_INDEX_INVALID"),
])
def test_invalid_external_tie_rejected(change, code):
    p = product(); opts = tie_options(p); opts.update(change)
    joint = np.zeros((3, 3)); joint[:2, :2] = p.covariance; joint[2, 2] = 1e-6
    with pytest.raises(GeodeticContractError, match=code):
        tie_external_offset(p, [1.2], joint_covariance=joint, **opts)


def test_no_double_count_or_discard_product_covariance():
    p = product(); joint = np.eye(3)
    with pytest.raises(GeodeticContractError, match="COVARIANCE_LINEAGE_MISMATCH"):
        tie_external_offset(p, [1.2], joint_covariance=joint, **tie_options(p))


def test_multiple_estimation_controls_use_full_gls_and_retain_fit_residuals():
    p = product(); joint = np.zeros((4, 4)); joint[:2, :2] = p.covariance
    joint[2:, 2:] = np.array([[4, 1], [1, 9]]) * 1e-6
    opts = tie_options(p)
    opts.update(control_indices=[0, 1], control_ids=["survey-a", "survey-b"],
                control_roles=["ESTIMATION", "ESTIMATION"], control_source_ids=["survey", "survey"],
                association_evidence_ids=["tie-a", "tie-b"])
    out = tie_external_offset(p, [1.01, 1.19], joint_covariance=joint, **opts)
    metadata = out.to_dict()["fit_metadata"]
    assert metadata["weights"] == pytest.approx([19/22, 3/22])
    assert metadata["offset"] == pytest.approx((19*1.01+3*.99)/22)
    assert metadata["offset_variance"] == pytest.approx(79/22*1e-6)
    assert any(abs(x) > 0 for x in metadata["residuals_after_fit"])


def test_constant_tie_cannot_resolve_full_timeseries_gauge():
    p = reference_timeseries([[0, 1], [1, 3]], np.eye(4), point_ids=["a", "b"], epochs=[T0, T1],
                             reference_weights=[1, 0], reference_epoch=T0, source_id="sar", frame_id="frame", coordinate_epoch_utc=T0,
                             reference_id="a", covariance_scope="known full covariance")
    with pytest.raises(GeodeticContractError, match="TIME_DEPENDENT_GAUGE_UNRESOLVED"):
        tie_external_offset(p, [1], joint_covariance=np.eye(5), **tie_options(p))


def test_unknown_covariance_or_noncontrast_rejected():
    opts = dict(source_id="sar", observation_ids=["a", "b"], output_ids=["out"], frame_id="frame", coordinate_epoch_utc=T0,
                reference_id="r", quantity="LOS", units="m", covariance_scope="unknown",
                reference_description="difference", epoch=T0)
    with pytest.raises(GeodeticContractError): linear_reference([1, 2], None, [[-1, 1]], **opts)
    with pytest.raises(GeodeticContractError, match="CONTRAST_INVALID"):
        linear_reference([1, 2], np.eye(2), [[1, 0]], **opts)
    with pytest.raises(GeodeticContractError, match="CONTRAST_INVALID"):
        linear_reference([1, 2], np.eye(2), [[1e-15, 0]], **opts)


def test_timeseries_missing_epoch_and_mutable_membership_rejected():
    opts = dict(point_ids=["a", "b"], epochs=[T0, T1], reference_weights=[1, 0], reference_epoch=T0,
                source_id="sar", frame_id="frame", coordinate_epoch_utc=T0, reference_id="r", covariance_scope="full")
    with pytest.raises(GeodeticContractError): reference_timeseries([[0, 1], [1, np.nan]], np.eye(4), **opts)
    opts["reference_weights"] = [[1, 0], [0, 1]]
    with pytest.raises(GeodeticContractError): reference_timeseries([[0, 1], [1, 3]], np.eye(4), **opts)

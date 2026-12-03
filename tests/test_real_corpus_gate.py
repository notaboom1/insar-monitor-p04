"""These checks must not fabricate or bless real reference evidence."""
import hashlib
import json
from pathlib import Path
import sys
import numpy as np
import pytest

TOOLS=Path(__file__).resolve().parents[1]/'tools'
sys.path.insert(0,str(TOOLS))
from real_corpus_gate import run_matrix, ComparisonError


def _write(tmp_path, data):
    path=tmp_path/'matrix.json'
    path.write_text(json.dumps(data))
    return path


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _typed_slc_pair_matrix(tmp_path):
    """Tiny fabricated arrays exercise plumbing only; they are not real evidence."""
    reference_dir, candidate_dir = tmp_path / "reference", tmp_path / "candidate"
    reference_dir.mkdir()
    candidate_dir.mkdir()
    reference_complex = np.ones((3, 4), dtype=np.complex64)
    candidate_complex = reference_complex * np.exp(1j * .01)
    mask = np.ones((3, 4), dtype=bool)
    arrays = {}
    for key, path, value in (
        ("reference_complex", reference_dir / "ifg.npy", reference_complex),
        ("candidate_complex", candidate_dir / "ifg.npy", candidate_complex),
        ("reference_mask", reference_dir / "valid.npy", mask),
        ("candidate_mask", candidate_dir / "valid.npy", mask),
    ):
        np.save(path, value, allow_pickle=False)
        arrays[key] = {"path": path.relative_to(tmp_path).as_posix(), "sha256": _sha(path)}
    input_hashes = {"reference_safe": "1" * 64, "secondary_safe": "2" * 64, "dem": "3" * 64}
    scene_ids = ["S1A_TEST_20240101", "S1A_TEST_20240113"]
    def side(*, reference, run_id, complex_key, mask_key, stage_hash):
        complex_hash, mask_hash = arrays[complex_key]["sha256"], arrays[mask_key]["sha256"]
        value = {
            "engine": "ISCE2" if reference else "isce2-s1",
            "version": "test-pinned" if reference else "0.4.0",
            "commit": "b7702cfbd571681a133ebc5c3b23a10c78d52706" if reference else None,
            "reference_tag": "ISCE2_PINNED_REAL_OUTPUT" if reference else None,
            "mission": "S1A", "platform": "S1A", "workflow": "slc_pair",
            "capability": "interferogram", "input_product_type": "SLC", "output_product_type": "IFG",
            "scene_ids": scene_ids, "acquisition_ids": scene_ids, "acquisition_count": 2,
            "swath_coverage": ["IW1"], "burst_ids": [0],
            "processing_stage": "flattened_ifg", "stage_sequence": ["coregistration", "flattened_ifg"],
            "run_id": run_id,
            "stage_hashes": {"coregistration": stage_hash, "flattened_ifg": complex_hash},
            "output_hashes": {"complex_sha256": complex_hash, "mask_sha256": mask_hash},
            "input_hashes": input_hashes, "grid_id": "TEST_GRID_01",
            "phase_convention": "reference_times_conjugate_secondary", "height_datum": "ELLIPSOIDAL_H",
        }
        if not reference:
            for key in ("commit", "reference_tag"):
                value.pop(key)
        return value
    reference = side(reference=True, run_id="reference-run-01", complex_key="reference_complex",
                     mask_key="reference_mask", stage_hash="4" * 64)
    candidate = side(reference=False, run_id="candidate-run-01", complex_key="candidate_complex",
                      mask_key="candidate_mask", stage_hash="5" * 64)
    comparison = {
        "schema_version": "1.0", "data_kind": "real_scene", "geometry_coordinates": "ECEF_METRES",
        "reference": reference, "candidate": candidate, "files": arrays,
    }
    manifest_path = tmp_path / "comparison.json"
    manifest_path.write_text(json.dumps(comparison))
    thresholds = {
        "min_overlap_fraction": .9, "max_abs_phase_bias_rad": .1,
        "max_phase_rmse_rad": .1, "min_complex_correlation": .9,
    }
    (tmp_path / "limits.json").write_text(json.dumps(thresholds))
    matrix = {"schema_version": "1.0", "kind": "ISCE2_S1_REAL_REFERENCE_MATRIX",
        "required_coverage": [{"platform": "S1A", "workflow": "slc_pair"}],
        "comparisons": [{"platform": "S1A", "workflow": "slc_pair",
                         "manifest": "comparison.json", "thresholds": "limits.json"}]}
    return _write(tmp_path, matrix), manifest_path


def test_matrix_must_declare_exact_coverage(tmp_path):
    source = _write(tmp_path,{'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX',
        'required_coverage':[{'platform':'S1C','workflow':'raw_focusing'}], 'comparisons':[]})
    with pytest.raises(ComparisonError, match='Nonempty'):
        run_matrix(source)
    source=_write(tmp_path,{'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX',
        'required_coverage':[{'platform':'S1C','workflow':'raw_focusing'}],
        'comparisons':[{'platform':'S1A','workflow':'raw_focusing','manifest':'x.json','thresholds':'y.json'}]})
    with pytest.raises(ComparisonError, match='undeclared'):
        run_matrix(source)


def test_matrix_rejects_synthetic_without_numerical_comparison(tmp_path):
    (tmp_path/'reference.json').write_text('{"data_kind":"synthetic_test_only"}')
    (tmp_path/'limits.json').write_text('{"max_phase_rmse_rad":0.05}')
    source = _write(tmp_path,{'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX',
        'required_coverage':[{'platform':'S1C','workflow':'raw_focusing'}],
        'comparisons':[{'platform':'S1C','workflow':'raw_focusing',
                        'manifest':'reference.json','thresholds':'limits.json'}]})
    with pytest.raises(ComparisonError, match='cannot contain synthetic'):
        run_matrix(source)


def test_matrix_refuses_path_escape_and_duplicate_keys(tmp_path):
    outside=tmp_path.parent/'outside.json'
    outside.write_text('{}')
    source=_write(tmp_path,{'schema_version':'1.0','kind':'ISCE2_S1_REAL_REFERENCE_MATRIX',
        'required_coverage':[{'platform':'S1C','workflow':'raw_focusing'}],
        'comparisons':[{'platform':'S1C','workflow':'raw_focusing','manifest':'../outside.json','thresholds':'limits.json'}]})
    with pytest.raises(ComparisonError,match='Unsafe'):
        run_matrix(source)
    source.write_text('{"schema_version":"1.0","schema_version":"1.0"}')
    with pytest.raises(ComparisonError,match='Duplicate JSON key'):
        run_matrix(source)


def test_matching_typed_real_scope_passes_only_the_numerical_matrix_gate(tmp_path):
    source, _ = _typed_slc_pair_matrix(tmp_path)
    report = run_matrix(source)
    assert report["numerical_gate_passed"] is True
    assert report["scientific_acceptance"] is False
    assert report["comparisons"][0]["scope"]["platform"] == "S1A"
    assert report["comparisons"][0]["scope"]["workflow"] == "slc_pair"


@pytest.mark.parametrize("mutation, message", [
    ("outer_s1d_raw", "Outer matrix coverage does not match"),
    ("platform_mismatch", "REFERENCE_MISSION_MISMATCH"),
    ("raw_slc_swap", "REFERENCE_PRODUCT_TYPE_MISMATCH"),
    ("one_swath", "REFERENCE_SWATH_SCOPE_INVALID"),
    ("two_date_stack", "REFERENCE_ACQUISITIONS_INVALID"),
    ("missing_stage", "REFERENCE_STAGE_INVENTORY_INVALID"),
    ("same_run", "REFERENCE_RUN_BINDING_INVALID"),
    ("reused_output_hash", "does not bind the compared"),
    ("missing_required_metric", "missing required numerical metrics"),
])
def test_real_matrix_rejects_mislabeled_or_unbound_comparison_scope(tmp_path, mutation, message):
    matrix_path, manifest_path = _typed_slc_pair_matrix(tmp_path)
    comparison = json.loads(manifest_path.read_text())
    reference, candidate = comparison["reference"], comparison["candidate"]
    limits_path = tmp_path / "limits.json"
    limits = json.loads(limits_path.read_text())
    matrix = json.loads(matrix_path.read_text())
    outer_platform, outer_workflow = "S1A", "slc_pair"
    if mutation == "outer_s1d_raw":
        outer_platform, outer_workflow = "S1D", "raw_focusing"
        matrix["required_coverage"][0] = {"platform": outer_platform, "workflow": outer_workflow}
        matrix["comparisons"][0]["platform"] = outer_platform
        matrix["comparisons"][0]["workflow"] = outer_workflow
    elif mutation == "platform_mismatch":
        reference["platform"] = candidate["platform"] = "S1D"
    elif mutation == "raw_slc_swap":
        reference["input_product_type"] = candidate["input_product_type"] = "RAW"
        reference["output_product_type"] = candidate["output_product_type"] = "SLC"
    elif mutation == "one_swath":
        reference["workflow"] = candidate["workflow"] = "three_swath_scene"
        reference["capability"] = candidate["capability"] = "mosaic"
        reference["output_product_type"] = candidate["output_product_type"] = "SLC_MOSAIC"
        reference["processing_stage"] = candidate["processing_stage"] = "mosaic"
        reference["stage_sequence"] = candidate["stage_sequence"] = ["coregistration", "mosaic"]
        for item in (reference, candidate):
            item["stage_hashes"] = {"coregistration": "6" * 64, "mosaic": item["output_hashes"]["complex_sha256"]}
    elif mutation == "two_date_stack":
        reference["workflow"] = candidate["workflow"] = "multidate_stack"
        reference["capability"] = candidate["capability"] = "coregistration"
        reference["output_product_type"] = candidate["output_product_type"] = "SLC_STACK"
        reference["processing_stage"] = candidate["processing_stage"] = "common_reference_stack"
        reference["stage_sequence"] = candidate["stage_sequence"] = ["coregistration", "common_reference_stack"]
        for item in (reference, candidate):
            item["stage_hashes"] = {"coregistration": "6" * 64,
                                    "common_reference_stack": item["output_hashes"]["complex_sha256"]}
    elif mutation == "missing_stage":
        reference["stage_sequence"] = candidate["stage_sequence"] = ["coregistration"]
    elif mutation == "same_run":
        candidate["run_id"] = reference["run_id"]
    elif mutation == "reused_output_hash":
        candidate["output_hashes"]["complex_sha256"] = "7" * 64
        candidate["stage_hashes"]["flattened_ifg"] = "7" * 64
    elif mutation == "missing_required_metric":
        del limits["min_complex_correlation"]
    manifest_path.write_text(json.dumps(comparison))
    limits_path.write_text(json.dumps(limits))
    matrix_path.write_text(json.dumps(matrix))
    with pytest.raises(ComparisonError, match=message):
        run_matrix(matrix_path)

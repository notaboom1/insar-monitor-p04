"""Offline contract tests for explicit multi-burst SAFE request preparation."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import pytest

from insar_monitor.multiburst import MultiBurstPlanError, prepare_multiburst_request
from insar_monitor.planning import canonical_hash
from m02_helpers import plan, rehash, scene


def two_burst_plan():
    value = plan()
    first = scene()
    second = first.model_copy(update={
        "granule_id": "S1_123457_IW2_20200101T010104_VV_ABCD-BURST",
        "full_burst_id": "045_123457_IW2",
        "burst_index": 3,
        "acquired_at": datetime(2020, 1, 1, 1, 1, 4, 500000, tzinfo=timezone.utc),
        "url": first.url.replace("/2.tiff", "/3.tiff"),
    })
    value["stacks"][0]["required_full_burst_ids"] = [first.full_burst_id, second.full_burst_id]
    value["stacks"][0]["epochs"][0]["granule_ids"] = [first.granule_id, second.granule_id]
    value["burst_products"] = [first.model_dump(mode="json"), second.model_dump(mode="json")]
    value["epoch_coverage_checks"] = [{
        "stack_key": first.stack_key,
        "acquisition_id": first.acquisition_id,
        "target_coverage_fraction": 0.99,
        "processing_coverage_fraction": 0.98,
        "problems": [],
    }]
    return rehash(value)


def test_prepare_explicit_complete_epoch_without_running_download():
    output_dir = "work/test-multiburst-safe"
    request = prepare_multiburst_request(two_burst_plan(), 0, 0, output_dir)
    evidence = request.model_dump()
    assert evidence["status"] == "MULTIBURST_REQUEST_PREPARED_NOT_EXECUTED"
    assert evidence["argv"] == [
        "burst2safe", "--output-dir", str(Path(output_dir)),
        "S1_123456_IW2_20200101T010101_VV_ABCD-BURST",
        "S1_123457_IW2_20200101T010104_VV_ABCD-BURST",
    ]
    assert evidence["catalogued_burst_bytes"] == 384
    assert evidence["catalogue_footprint_coverage"] == {"target": 0.99, "processing": 0.98}
    assert evidence["scientific_readiness"] == "NOT_VALIDATED"
    assert request.scientific_readiness == "NOT_VALIDATED"


@pytest.mark.parametrize("mutate, message", [
    (lambda p: p["stacks"][0]["epochs"][0].update(complete_burst_set=False), "Incomplete epoch"),
    (lambda p: p["stacks"][0]["epochs"][0].update(missing_full_burst_ids=["045_123457_IW2"]), "Incomplete epoch"),
    (lambda p: p["stacks"][0]["epochs"][0].update(granule_ids=[p["stacks"][0]["epochs"][0]["granule_ids"][0]]), "at least two"),
    (lambda p: p["burst_products"][1].update(relative_orbit=46), "identity does not match"),
    (lambda p: p["burst_products"][1].update(granule_id="S1_123458_IW2_20200101T010104_VV_ABCD-BURST"), "missing burst metadata"),
])
def test_rejects_incomplete_tampered_or_mixed_epoch(mutate, message):
    value = deepcopy(two_burst_plan())
    mutate(value)
    rehash(value)
    with pytest.raises(MultiBurstPlanError, match=message):
        prepare_multiburst_request(value, 0, 0, "work/test-output")


def test_rejects_plan_hash_tampering_without_network():
    value = two_burst_plan()
    value["burst_products"][0]["granule_id"] = "tampered"
    with pytest.raises(MultiBurstPlanError, match="integrity"):
        prepare_multiburst_request(value, 0, 0, "work/test-output")


def test_rejects_duplicate_or_mismatched_required_layout():
    value = two_burst_plan()
    value["stacks"][0]["required_full_burst_ids"] = ["045_123456_IW2", "045_123456_IW2"]
    rehash(value)
    with pytest.raises(MultiBurstPlanError, match="duplicates"):
        prepare_multiburst_request(value, 0, 0, "work/test-output")

    value = two_burst_plan()
    value["stacks"][0]["required_full_burst_ids"] = ["045_123456_IW2", "045_123458_IW2"]
    rehash(value)
    with pytest.raises(MultiBurstPlanError, match="required burst layout"):
        prepare_multiburst_request(value, 0, 0, "work/test-output")


def test_rejects_burst_gap_and_failed_aoi_coverage():
    value = two_burst_plan()
    value["stacks"][0]["required_full_burst_ids"][1] = "045_123458_IW2"
    value["stacks"][0]["epochs"][0]["granule_ids"][1] = "S1_123458_IW2_20200101T010104_VV_ABCD-BURST"
    value["burst_products"][1]["granule_id"] = "S1_123458_IW2_20200101T010104_VV_ABCD-BURST"
    value["burst_products"][1]["full_burst_id"] = "045_123458_IW2"
    rehash(value)
    with pytest.raises(MultiBurstPlanError, match="not contiguous"):
        prepare_multiburst_request(value, 0, 0, "work/test-output")

    value = two_burst_plan()
    value["epoch_coverage_checks"][0]["problems"] = ["INSUFFICIENT_BURST_FOOTPRINT_COVERAGE"]
    rehash(value)
    with pytest.raises(MultiBurstPlanError, match="coverage check"):
        prepare_multiburst_request(value, 0, 0, "work/test-output")


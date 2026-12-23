"""Offline contract tests for explicit multi-burst SAFE request preparation."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import pytest

from insar_monitor.multiburst import (
    MultiBurstPlanError,
    prepare_multiburst_pair_request,
    prepare_multiburst_request,
    prepare_multiburst_stack_request,
)
from m02_helpers import plan, rehash, scene


def two_burst_plan():
    value = plan()
    first = scene()
    value["query"] = {"aoi": first.footprint, "stack_policy": {"min_coverage_fraction": .999}}
    value["processing_aoi"] = first.footprint
    second = first.model_copy(update={
        "granule_id": "S1_123457_IW2_20200101T010104_VV_ABCD-BURST",
        "full_burst_id": "045_123457_IW2",
        "burst_index": 3,
        "acquired_at": datetime(2020, 1, 1, 1, 1, 4, 500000, tzinfo=timezone.utc),
        "url": first.url.replace("/2.tiff", "/3.tiff"),
        "additional_urls": [url.rsplit("/", 1)[0] + "/3.xml"
                             for url in first.additional_urls],
    })
    value["stacks"][0]["required_full_burst_ids"] = [first.full_burst_id, second.full_burst_id]
    value["stacks"][0]["epochs"][0]["granule_ids"] = [first.granule_id, second.granule_id]
    value["burst_products"] = [first.model_dump(mode="json"), second.model_dump(mode="json")]
    value["epoch_coverage_checks"] = [{
        "stack_key": first.stack_key,
        "acquisition_id": first.acquisition_id,
        "target_coverage_fraction": 1.0,
        "processing_coverage_fraction": 1.0,
        "problems": [],
    }]
    return rehash(value)


def two_swath_plan_with_acquisition_wide_coverage():
    value = two_burst_plan()
    target = {"type": "Polygon", "coordinates": [[[10, 45], [10.2, 45], [10.2, 45.1],
                                                       [10, 45.1], [10, 45]]]}
    iw2_footprint = {"type": "Polygon", "coordinates": [[[10, 45], [10.1, 45], [10.1, 45.1],
                                                            [10, 45.1], [10, 45]]]}
    iw1_footprint = {"type": "Polygon", "coordinates": [[[10.1, 45], [10.2, 45], [10.2, 45.1],
                                                            [10.1, 45.1], [10.1, 45]]]}
    value["query"]["aoi"] = target
    value["processing_aoi"] = target
    for product in value["burst_products"]:
        product["footprint"] = iw2_footprint

    source = scene()
    parent_url = source.url.rsplit("/IW2/", 1)[0]
    iw1 = source.model_copy(update={
        "granule_id": "S1_123458_IW1_20200101T010110_VV_ABCD-BURST",
        "full_burst_id": "045_123458_IW1",
        "subswath": "IW1",
        "footprint": iw1_footprint,
        "url": f"{parent_url}/IW1/VV/4.tiff",
        "additional_urls": [f"{parent_url}/IW1/VV/4.xml"],
    })
    other_swath = deepcopy(value["stacks"][0])
    other_swath["subswath"] = "IW1"
    other_swath["required_full_burst_ids"] = [iw1.full_burst_id]
    other_swath["epochs"][0]["granule_ids"] = [iw1.granule_id]
    value["stacks"].append(other_swath)
    value["burst_products"].append(iw1.model_dump(mode="json"))
    return rehash(value)


def two_epoch_two_burst_plan():
    value = two_burst_plan()
    stack = value["stacks"][0]
    secondary_products = []
    for item in value["burst_products"]:
        product = deepcopy(item)
        product["granule_id"] = product["granule_id"].replace("20200101T", "20200113T")
        product["acquired_at"] = product["acquired_at"].replace("2020-01-01T", "2020-01-13T")
        product["absolute_orbit"] = 30001
        new_parent = product["parent_slc_id"].replace("030000", "030001")
        product["url"] = product["url"].replace(product["parent_slc_id"], new_parent)
        product["additional_urls"] = [url.replace(product["parent_slc_id"], new_parent)
                                      for url in product["additional_urls"]]
        product["parent_slc_id"] = new_parent
        secondary_products.append(product)
    secondary_scene = scene().model_copy(update={"absolute_orbit": 30001})
    stack["epochs"].append({
        "acquisition_id": secondary_scene.acquisition_id,
        "acquired_at": min(item["acquired_at"] for item in secondary_products),
        "complete_burst_set": True,
        "missing_full_burst_ids": [],
        "granule_ids": [item["granule_id"] for item in secondary_products],
    })
    value["burst_products"].extend(secondary_products)
    value["epoch_coverage_checks"].append({
        "stack_key": stack["stack_key"],
        "acquisition_id": secondary_scene.acquisition_id,
        "target_coverage_fraction": 1.0,
        "processing_coverage_fraction": 1.0,
        "problems": [],
    })
    return rehash(value)


def test_prepare_preserves_distinct_full_id_prefix_and_platform_orbit():
    value=two_burst_plan()
    stack=value["stacks"][0]
    stack["required_full_burst_ids"]=[item.replace("045_", "036_", 1)
                                      for item in stack["required_full_burst_ids"]]
    for product in value["burst_products"]:
        product["full_burst_id"]=product["full_burst_id"].replace("045_", "036_", 1)
    request=prepare_multiburst_request(rehash(value), 0, 0, "work/test-multiburst-safe")
    assert request.relative_orbit==45
    assert len(request.granule_ids)==2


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
    assert evidence["catalogue_footprint_coverage"] == {"target": 1.0, "processing": 1.0}
    assert evidence["scientific_readiness"] == "NOT_VALIDATED"
    assert request.scientific_readiness == "NOT_VALIDATED"


def test_swath_safe_uses_acquisition_wide_coverage_report():
    request = prepare_multiburst_request(
        two_swath_plan_with_acquisition_wide_coverage(), 0, 0, "work/iw2-safe",
    )
    assert request.subswath == "IW2"
    assert request.catalogue_footprint_coverage == {"target": 1.0, "processing": 1.0}


def test_stack_sample_aoi_is_clipped_to_each_swaths_common_footprint():
    from shapely.geometry import shape
    from insar_monitor.multiburst_runner import _stack_aoi_sample_policy

    value = two_swath_plan_with_acquisition_wide_coverage()
    iw2_aoi, threshold, iw2_details = _stack_aoi_sample_policy(value, 0)
    iw1_aoi, _, iw1_details = _stack_aoi_sample_policy(value, 1)

    assert threshold == .999
    assert shape(iw2_aoi).bounds == pytest.approx((10, 45, 10.1, 45.1))
    assert shape(iw1_aoi).bounds == pytest.approx((10.1, 45, 10.2, 45.1))
    assert iw2_details["query_aoi_common_footprint_fraction"] == pytest.approx(.5)
    assert iw1_details["query_aoi_common_footprint_fraction"] == pytest.approx(.5)
    assert iw2_details["common_aoi_sha256"] != iw1_details["common_aoi_sha256"]


def test_stack_sample_aoi_uses_the_footprint_common_to_all_epochs():
    from shapely.geometry import shape
    from insar_monitor.multiburst_runner import _stack_aoi_sample_policy

    value = two_epoch_two_burst_plan()
    target = {"type": "Polygon", "coordinates": [[[10, 45], [10.2, 45], [10.2, 45.1],
                                                       [10, 45.1], [10, 45]]]}
    common_epoch_footprint = {"type": "Polygon", "coordinates": [[[10, 45], [10.1, 45],
                                                                         [10.1, 45.1], [10, 45.1],
                                                                         [10, 45]]]}
    value["query"]["aoi"] = target
    for product in value["burst_products"][:2]:
        product["footprint"] = target
    for product in value["burst_products"][2:]:
        product["footprint"] = common_epoch_footprint

    aoi, _, details = _stack_aoi_sample_policy(value, 0)

    assert shape(aoi).bounds == pytest.approx((10, 45, 10.1, 45.1))
    assert details["common_epoch_count"] == 2


def test_stack_sample_aoi_uses_only_selected_epoch_footprints():
    from shapely.geometry import shape
    from insar_monitor.multiburst_runner import _stack_aoi_sample_policy

    value = two_epoch_two_burst_plan()
    target = {"type": "Polygon", "coordinates": [[[10, 45], [10.2, 45], [10.2, 45.1],
                                                       [10, 45.1], [10, 45]]]}
    clipped = {"type": "Polygon", "coordinates": [[[10, 45], [10.1, 45], [10.1, 45.1],
                                                        [10, 45.1], [10, 45]]]}
    value["query"]["aoi"] = target
    for product in value["burst_products"][:2]:
        product["footprint"] = target
    for product in value["burst_products"][2:]:
        product["footprint"] = clipped

    all_epoch_aoi, _, all_epoch_details = _stack_aoi_sample_policy(value, 0)
    selected_aoi, _, selected_details = _stack_aoi_sample_policy(value, 0, [0])

    assert shape(all_epoch_aoi).bounds == pytest.approx((10, 45, 10.1, 45.1))
    assert shape(selected_aoi).bounds == pytest.approx((10, 45, 10.2, 45.1))
    assert all_epoch_details["common_epoch_indices"] == [0, 1]
    assert selected_details["common_epoch_indices"] == [0]


def test_acquisition_wide_coverage_must_match_report():
    value = two_swath_plan_with_acquisition_wide_coverage()
    value["epoch_coverage_checks"][0]["target_coverage_fraction"] = 0.5
    rehash(value)
    with pytest.raises(MultiBurstPlanError, match="fail declared AOI coverage policy or report"):
        prepare_multiburst_request(value, 0, 0, "work/iw2-safe")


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


def test_prepare_same_track_multiburst_pair_without_running_download():
    request = prepare_multiburst_pair_request(
        two_epoch_two_burst_plan(), 0, 0, 1, "work/pair",
    )
    evidence = request.model_dump()
    assert evidence["status"] == "MULTIBURST_PAIR_PREPARED_NOT_EXECUTED"
    assert evidence["pair_checks"]["same_platform"] is True
    assert evidence["direction"] == "DESCENDING"
    assert evidence["relative_orbit"] == 45
    assert evidence["full_burst_ids"] == ["045_123456_IW2", "045_123457_IW2"]
    assert evidence["reference"]["argv"][-2:] == [
        "S1_123456_IW2_20200101T010101_VV_ABCD-BURST",
        "S1_123457_IW2_20200101T010104_VV_ABCD-BURST",
    ]
    assert evidence["secondary"]["argv"][-2:] == [
        "S1_123456_IW2_20200113T010101_VV_ABCD-BURST",
        "S1_123457_IW2_20200113T010104_VV_ABCD-BURST",
    ]
    assert evidence["scientific_readiness"] == "NOT_VALIDATED"


def test_prepare_complete_chronological_multidate_stack_without_download():
    request=prepare_multiburst_stack_request(two_epoch_two_burst_plan(),0,"work/full-stack")
    evidence=request.model_dump()
    assert evidence["status"]=="MULTIBURST_STACK_PREPARED_NOT_EXECUTED"
    assert evidence["epoch_count"]==2
    assert evidence["direction"]=="DESCENDING"
    assert evidence["catalogued_burst_bytes"]==768
    assert evidence["unknown_size_count"]==0
    assert [epoch["epoch_index"] for epoch in evidence["epochs"]]==[0,1]
    assert evidence["scientific_readiness"]=="NOT_VALIDATED"


def test_stack_preparation_rejects_single_or_layout_mismatch():
    single=two_burst_plan()
    with pytest.raises(MultiBurstPlanError,match="at least two"):
        prepare_multiburst_stack_request(single,0,"work/full-stack")

    mismatch=two_epoch_two_burst_plan()
    mismatch["stacks"][0]["epochs"][1]["granule_ids"][1]="S1_123458_IW2_20200113T010104_VV_ABCD-BURST"
    mismatch["burst_products"][-1]["granule_id"]="S1_123458_IW2_20200113T010104_VV_ABCD-BURST"
    mismatch["burst_products"][-1]["full_burst_id"]="045_123458_IW2"
    rehash(mismatch)
    with pytest.raises(MultiBurstPlanError,match="required burst layout"):
        prepare_multiburst_stack_request(mismatch,0,"work/full-stack")


def test_multiburst_pair_requires_distinct_epochs_in_chronological_order():
    value = two_epoch_two_burst_plan()
    with pytest.raises(MultiBurstPlanError, match="different"):
        prepare_multiburst_pair_request(value, 0, 0, 0, "work/pair")
    with pytest.raises(MultiBurstPlanError, match="must precede"):
        prepare_multiburst_pair_request(value, 0, 1, 0, "work/pair")


def test_multiburst_pair_rejects_cross_direction_metadata():
    value = two_epoch_two_burst_plan()
    value["burst_products"][-1]["direction"] = "ASCENDING"
    rehash(value)
    with pytest.raises(MultiBurstPlanError, match="identity does not match"):
        prepare_multiburst_pair_request(value, 0, 0, 1, "work/pair")


def test_multiburst_pair_accepts_cross_platform_epochs_on_same_track():
    value = two_epoch_two_burst_plan()
    for product in value["burst_products"][-2:]:
        product["platform"] = "Sentinel-1B"
        product["parent_slc_id"] = product["parent_slc_id"].replace("S1A_", "S1B_")
        product["url"] = product["url"].replace("S1A_", "S1B_")
        product["additional_urls"] = [url.replace("S1A_", "S1B_") for url in product["additional_urls"]]
    secondary_acquisition = "Sentinel-1B:30001"
    value["stacks"][0]["epochs"][1]["acquisition_id"] = secondary_acquisition
    value["epoch_coverage_checks"][-1]["acquisition_id"] = secondary_acquisition
    rehash(value)
    request = prepare_multiburst_pair_request(value, 0, 0, 1, "work/pair")
    assert request.reference.platform == "Sentinel-1A"
    assert request.secondary.platform == "Sentinel-1B"
    assert request.model_dump()["pair_checks"]["same_platform"] is False


def test_multiburst_pair_rejects_epoch_spanning_more_than_two_minutes():
    value = two_epoch_two_burst_plan()
    old_id = value["stacks"][0]["epochs"][0]["granule_ids"][1]
    new_id = old_id.replace("20200101T010104", "20200101T010304")
    value["stacks"][0]["epochs"][0]["granule_ids"][1] = new_id
    item = next(product for product in value["burst_products"] if product["granule_id"] == old_id)
    item["granule_id"] = new_id
    item["acquired_at"] = item["acquired_at"].replace("01:01:04", "01:03:04")
    rehash(value)
    with pytest.raises(MultiBurstPlanError, match="no more than two minutes"):
        prepare_multiburst_pair_request(value, 0, 0, 1, "work/pair")


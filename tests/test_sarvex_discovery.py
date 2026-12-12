from insar_monitor.catalogue import AsfCatalogue
from insar_monitor.models import SearchRequest
from insar_monitor.planning import canonical_hash, prepare_catalogued_burst_plan
from conftest import AOI, FakeSDK, discovery, scene_factory, sdk_product


def test_old_search_json_gets_safe_filter_defaults():
    request = SearchRequest.model_validate({
        "aoi": AOI,
        "start": "2020-01-01T00:00:00Z",
        "end": "2020-02-01T00:00:00Z",
    })
    assert request.platforms == ["Sentinel-1A", "Sentinel-1B", "Sentinel-1C", "Sentinel-1D"]
    assert request.subswaths == ["IW1", "IW2", "IW3"]
    assert request.relative_orbit is None
    assert SearchRequest.model_validate(request.model_dump(mode="json")) == request


def test_catalogue_applies_platform_and_relative_orbit_filters(request_model):
    request = request_model.model_copy(update={
        "platforms": ["Sentinel-1B"], "relative_orbit": 64,
        "subswaths": ["IW2"], "polarization": "VV",
    })
    sdk = FakeSDK([[sdk_product(ident="S1_TEST_BURST", kind="BURST", polarization="VV")]])
    result = AsfCatalogue(sdk).search(request, bursts=True)
    assert sdk.kwargs["platform"] == ["Sentinel-1B"]
    assert sdk.kwargs["relativeOrbit"] == 64
    assert result.products == []
    assert result.rejected[0]["reason"] == "WRONG_PLATFORM"


def test_direct_burst_plan_separates_platforms_and_binds_geometry(request_model):
    scenes = []
    for platform, base_orbit, prefix in (("Sentinel-1A", 32861, "AA"), ("Sentinel-1B", 47000, "BB")):
        for epoch, stamp in enumerate(("2020-01-04T02:23:12+00:00", "2020-01-16T02:23:12+00:00")):
            for burst, suffix in (("064_136231_IW2", "1"), ("064_136232_IW2", "2")):
                scenes.append(scene_factory(
                    burst_id=burst, orbit=base_orbit + epoch, stamp=stamp,
                    platform=platform, uid=prefix + str(epoch) + suffix,
                ))
    result = discovery(request_model, scenes)
    plan = prepare_catalogued_burst_plan(result)
    assert plan["subset_status"] == "PREPARED_METADATA_ONLY"
    assert {stack["platform"] for stack in plan["stacks"]} == {"Sentinel-1A", "Sentinel-1B"}
    assert len(plan["stacks"]) == 2
    assert all(len(stack["epochs"]) == 2 for stack in plan["stacks"])
    assert len(plan["burst_products"]) == len(scenes)
    assert all(not check["problems"] for check in plan["epoch_coverage_checks"])
    assert plan["manifest_hash"] == canonical_hash({key: value for key, value in plan.items()
                                                       if key != "manifest_hash"})

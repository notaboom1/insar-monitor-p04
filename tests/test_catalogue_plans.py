from datetime import datetime, timezone
import pytest
from insar_monitor.catalogue import AsfCatalogue, CatalogueUnavailable, normalise_product, summarise_stacks
from insar_monitor.planning import build_burst_plan
from insar_monitor.acquire import acquire_epoch, burst2safe_command
from conftest import FakeSDK, sdk_product, scene_factory, discovery


def test_dual_pol_slc_is_not_lost(request_model):
    sdk = FakeSDK([[sdk_product()]])
    result = AsfCatalogue(sdk).search(request_model)
    assert len(result.products) == 1
    assert "polarization" not in sdk.kwargs


def test_wrong_channel_explicitly_rejected(request_model):
    result = AsfCatalogue(FakeSDK([[sdk_product(polarization="HH+HV")]])).search(request_model)
    assert not result.products and result.rejected


def test_nested_burst_schema():
    scene = normalise_product(sdk_product(kind="BURST", polarization="VV"), "VV")
    assert scene.full_burst_id == "064_136231_IW2"


def test_missing_burst_id_rejected():
    product = sdk_product(kind="BURST", polarization="VV")
    product.properties["burst"].pop("fullBurstID")
    with pytest.raises(ValueError): normalise_product(product, "VV")


def test_search_pagination_and_duplicate_ids(request_model):
    sdk = FakeSDK([[sdk_product(ident="ONE")], [sdk_product(ident="ONE"), sdk_product(ident="TWO")]])
    result = AsfCatalogue(sdk).search(request_model)
    assert len(result.products) == 2 and result.catalogue_complete


def test_cap_detected_and_plan_blocked(request_model):
    query = request_model.model_copy(update={"max_products": 1})
    sdk = FakeSDK([[sdk_product(ident="ONE", kind="BURST", polarization="VV"), sdk_product(ident="TWO", kind="BURST", polarization="VV")]])
    result = AsfCatalogue(sdk).search(query, bursts=True)
    assert not result.catalogue_complete
    with pytest.raises(ValueError, match="truncated"): build_burst_plan(result)


def test_no_fake_fallback_on_provider_failure(request_model):
    class Broken:
        def search_generator(self, **kwargs):
            raise OSError("network down")
    with pytest.raises(CatalogueUnavailable): AsfCatalogue(Broken()).search(request_model)


def test_end_is_exclusive(request_model):
    result = AsfCatalogue(FakeSDK([[sdk_product(time="2020-03-01T00:00:00Z")]])).search(request_model)
    assert not result.products


def test_orbits_and_directions_not_mixed():
    scenes = [scene_factory(), scene_factory(track=65), scene_factory(direction="DESCENDING")]
    assert len(summarise_stacks(scenes)) == 3


def test_slices_count_as_one_acquisition():
    scenes = [scene_factory(), scene_factory(burst_id="064_136232_IW2")]
    summary = summarise_stacks(scenes)[0]
    assert summary["scene_count"] == 2 and summary["acquisition_count"] == 1


def test_platform_specific_absolute_orbit():
    scenes = [scene_factory(), scene_factory(platform="Sentinel-1B")]
    assert summarise_stacks(scenes)[0]["acquisition_count"] == 2


def test_missing_bursts_not_silently_dropped(request_model):
    scenes = [scene_factory(), scene_factory(burst_id="064_136232_IW2"),
              scene_factory(orbit=33036, stamp="2020-01-16T02:23:12+00:00")]
    plan = build_burst_plan(discovery(request_model, scenes))
    stack = plan["stacks"][0]
    assert len(stack["required_full_burst_ids"]) == 2
    assert stack["complete_acquisition_count"] == 1
    assert stack["epochs"][1]["missing_full_burst_ids"] == ["064_136232_IW2"]


def test_reprocessing_deduplicated(request_model):
    old, new = scene_factory(), scene_factory(uid="FFFF")
    old.processing_date = datetime(2020, 1, 5, tzinfo=timezone.utc)
    new.processing_date = datetime(2021, 1, 5, tzinfo=timezone.utc)
    plan = build_burst_plan(discovery(request_model, [new, old]))
    assert plan["stacks"][0]["epochs"][0]["granule_ids"] == [new.granule_id]
    assert len(plan["discarded"]) == 1


def test_hash_is_deterministic(request_model):
    one = build_burst_plan(discovery(request_model, [scene_factory()]))
    two = build_burst_plan(discovery(request_model, [scene_factory()]))
    assert one["manifest_hash"] == two["manifest_hash"]


def test_plan_tampering_is_blocked(request_model, tmp_path):
    plan = build_burst_plan(discovery(request_model, [scene_factory()]))
    plan["provider"] = "ALTERED"
    with pytest.raises(ValueError, match="integrity"): acquire_epoch(plan, 0, 0, tmp_path)


def test_no_slc_used_as_burst(request_model):
    with pytest.raises(ValueError): build_burst_plan(discovery(request_model, [scene_factory(kind="SLC")]))


def test_shell_injection_rejected(tmp_path):
    with pytest.raises(ValueError): burst2safe_command(["; touch /tmp/unsafe"], tmp_path)


def test_documented_burst2safe_command(tmp_path):
    s = scene_factory()
    argv = burst2safe_command([s.granule_id], tmp_path)
    assert argv[0] == "burst2safe" and argv[1] == s.granule_id and "--output-dir" in argv


def test_full_burst_prefix_can_differ_from_platform_relative_orbit():
    product = sdk_product(polarization="VV", kind="BURST", track=109)
    product.properties["platform"] = "Sentinel-1C"
    product.properties["burst"].update(fullBurstID="036_075952_IW2", relativeBurstID=75952)
    scene = normalise_product(product, "VV")
    assert scene.relative_orbit == 109
    assert scene.full_burst_id == "036_075952_IW2"


def test_burst_id_must_agree_with_relative_burst_number():
    from conftest import sdk_product
    from insar_monitor.catalogue import normalise_product
    import pytest
    product = sdk_product(polarization="VV", kind="BURST")
    product.properties["burst"]["relativeBurstID"] = 123
    with pytest.raises(ValueError, match="fullBurstID does not agree"):
        normalise_product(product, "VV")


def test_burst_id_must_agree_with_swath():
    from conftest import sdk_product
    from insar_monitor.catalogue import normalise_product
    import pytest
    product = sdk_product(polarization="VV", kind="BURST")
    product.properties["burst"]["subswath"] = "IW1"
    with pytest.raises(ValueError, match="fullBurstID does not agree"):
        normalise_product(product, "VV")

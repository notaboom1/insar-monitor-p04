"""Offline synthetic negative contracts for D04–D07; never science evidence."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import pytest
from shapely.geometry import box, mapping
from insar_monitor.multiburst import MultiBurstPlanError, prepare_multiburst_request
from insar_monitor.processing.preprocessing import RasterGrid, PreparationRequest
from m02_helpers import rehash
from test_multiburst import two_burst_plan
from test_m01 import subset_input
from insar_monitor.subset import prepare_subset


def test_discarded_alternative_cannot_supply_coverage(request_model):
    discovery, provider = subset_input(request_model)
    originals = provider.search(discovery.query, bursts=True, relative_orbit=64).products
    provider.calls.clear()
    half = mapping(box(10,45,10.005,45.01))
    selected = [p.model_copy(update={"footprint":half,"processing_date":datetime(2026,1,1,tzinfo=timezone.utc),
               "granule_id":p.granule_id.replace("AA00", "BB00")}) for p in originals]
    class Alternatives:
        def search(self,*args,**kw):
            from insar_monitor.models import DiscoveryResult
            return DiscoveryResult(query=discovery.query,processing_aoi=discovery.processing_aoi,
                                   products=[*originals,*selected],catalogue_complete=True,query_kind="BURST")
    plan=prepare_subset(discovery,Alternatives())
    assert plan["subset_status"]=="BLOCKED"
    assert all(p["granule_id"].endswith("BB00-BURST") for p in plan["burst_products"])
    assert all(c["target_coverage_fraction"]<.6 for c in plan["epoch_coverage_checks"])


@pytest.mark.parametrize("mutate",[
    lambda p: p["epoch_coverage_checks"][0].update(target_coverage_fraction=0,processing_coverage_fraction=0,problems=[]),
    lambda p: p["query"].pop("stack_policy"),
    lambda p: [item.update(footprint=mapping(box(10,45,10.5,46))) for item in p["burst_products"]],
])
def test_forged_passing_plan_cannot_bypass_selected_geometry(mutate):
    plan=two_burst_plan();mutate(plan);rehash(plan)
    with pytest.raises(MultiBurstPlanError):prepare_multiburst_request(plan,0,0,"never-created")


@pytest.mark.parametrize("transform,crs", [([0,0,0,0,0,0],"EPSG:4326"),
    ([0,1,1,0,1,1],"EPSG:4326"),([10,.01,0,45,0,-.01],"NOT_A_CRS")])
def test_invalid_grid_rejected(transform,crs):
    with pytest.raises(ValueError):RasterGrid(crs=crs,width=2,height=2,geotransform=transform,grid_id="TEST")


def test_valid_rotated_grid():
    grid=RasterGrid(crs="EPSG:4326",width=2,height=2,
                    geotransform=[10,.01,.001,45,.001,-.01],grid_id="TEST")
    assert grid.width==2



def test_preprocessing_rejects_mixed_layout_before_asset_io():
    import hashlib
    from insar_monitor.processing.preprocessing import PreparationError, prepare_inputs
    digest=hashlib.sha256(b"x").hexdigest()
    def asset(kind, name, bid=None):
        return dict(kind=kind,source="TEST",identifier=name,relative_path=name,size_bytes=1,sha256=digest,burst_id=bid)
    def acquisition(number, swath):
        bid="045_123456_"+swath
        return dict(acquisition_id=str(number),scene_id="TEST"+str(number),platform="Sentinel-1A",
                    mode="IW",direction="DESCENDING",relative_orbit=45,
                    swath=swath,polarization="VV",start_utc="2020-01-01T01:00:00Z",
                    stop_utc="2020-01-01T01:01:00Z",burst_layout=[bid],assets=[
                        asset("SLC_BURST",str(number),bid), asset("MANIFEST","manifest"+str(number)),
                        asset("ANNOTATION","annotation"+str(number))])
    grid=dict(crs="EPSG:4326",width=2,height=2,geotransform=[10,.01,0,45,0,-.01],grid_id="g")
    value=dict(acquisitions=[acquisition(1,"IW1"),acquisition(2,"IW2")],
               orbits=[dict(asset=asset("ORBIT","orbit"),orbit_type="POEORB",platform="Sentinel-1A",
                            valid_from_utc="2019-12-31T00:00:00Z",valid_to_utc="2020-01-03T00:00:00Z",product_version="TEST")],
               dem=dict(asset=asset("DEM","dem"),version="TEST",grid=grid,height_units="m",
                        height_reference="ELLIPSOIDAL_H",vertical_datum="TEST",nodata=-9999),
               masks=[dict(asset=asset("MASK","mask"),purpose="VALID_SAMPLE",grid=grid,parameters={},
                           values=dict(valid=1,invalid=0,nodata=-1),exclusion_reasons={"invalid":"TEST"})],
               expected_height_reference="ELLIPSOIDAL_H",engine=dict(name="TEST",version="0",build_digest=digest),
               source_commit="TEST",selected_plan_hash=digest,parameters={},master_criteria=[dict(key="score",direction="MAXIMIZE")],
               master_candidates=[dict(acquisition_id=str(i),eligible=True,measured_criteria={"score":float(i)}) for i in (1,2)])
    with pytest.raises(ValueError,match="ordered burst layout"):
        PreparationRequest.model_validate(value)
    value["acquisitions"][1]=acquisition(2,"IW1")
    value["masks"][0]["grid"]={**grid,"crs":"EPSG:3857"}
    with pytest.raises(ValueError,match="mask grid"):
        PreparationRequest.model_validate(value)


def _write_geotiff(path, *, crs=4326, transform=(10, .01, 0, 45, 0, -.01), nodata=-9999):
    import numpy as np
    import tifffile
    if transform[2] or transform[4]:
        matrix = (transform[1], transform[2], 0., transform[0], transform[4],
                  transform[5], 0., transform[3], 0., 0., 1., 0., 0., 0., 0., 1.)
        spatial = [(34264, "d", 16, matrix, False)]
    else:
        spatial = [(33550, "d", 3, (transform[1], -transform[5], 0.), False),
                   (33922, "d", 6, (0., 0., 0., transform[0], transform[3], 0.), False)]
    model = 2 if crs == 4326 else 1
    key = 2048 if model == 2 else 3072
    geokeys = (1, 1, 0, 3, 1024, 0, 1, model, 1025, 0, 1, 1, key, 0, 1, crs)
    tifffile.imwrite(path, np.zeros((2, 2), dtype="float32"), metadata=None,
                     extratags=[*spatial, (34735, "H", len(geokeys), geokeys, False),
                                (42113, "s", 0, str(nodata), False)])


def _bound_request(tmp_path):
    import hashlib
    plan = two_burst_plan()
    _write_geotiff(tmp_path / "dem.tif")
    _write_geotiff(tmp_path / "mask.tif", nodata=-1)
    (tmp_path / "orbit.bin").write_bytes(b"ORBIT")
    for product in plan["burst_products"]:
        name = product["granule_id"] + ".bin"
        (tmp_path / name).write_bytes(product["granule_id"].encode())
    def asset(kind, name, bid=None, identifier=None):
        data = (tmp_path / name).read_bytes()
        return dict(kind=kind, source="TEST", identifier=identifier or name,
                    relative_path=name, size_bytes=len(data),
                    sha256=hashlib.sha256(data).hexdigest(), burst_id=bid)
    stack = plan["stacks"][0]
    epoch = stack["epochs"][0]
    products = {p["granule_id"]: p for p in plan["burst_products"]}
    slcs = [asset("SLC_BURST", gid + ".bin", products[gid]["full_burst_id"], gid)
            for gid in epoch["granule_ids"]]
    (tmp_path / "manifest.safe").write_bytes(b"TEST MANIFEST")
    (tmp_path / "annotation.xml").write_bytes(b"<product>TEST</product>")
    slcs += [asset("MANIFEST", "manifest.safe"), asset("ANNOTATION", "annotation.xml")]
    digest = "a" * 64
    grid = dict(crs="EPSG:4326", width=2, height=2,
                geotransform=[10, .01, 0, 45, 0, -.01], grid_id="TEST_GRID")
    request = dict(selected_plan_hash=plan["manifest_hash"], acquisitions=[dict(
        acquisition_id=epoch["acquisition_id"], scene_id="TEST_SCENE", platform="Sentinel-1A",
        mode="IW", direction="DESCENDING", relative_orbit=45, swath="IW2", polarization="VV",
        start_utc="2020-01-01T01:01:00Z", stop_utc="2020-01-01T01:02:00Z",
        burst_layout=stack["required_full_burst_ids"], assets=slcs)],
        orbits=[dict(asset=asset("ORBIT", "orbit.bin"), orbit_type="POEORB",
                     platform="Sentinel-1A", valid_from_utc="2019-12-31T00:00:00Z",
                     valid_to_utc="2020-01-02T00:00:00Z", product_version="TEST")],
        dem=dict(asset=asset("DEM", "dem.tif"), version="TEST", grid=grid,
                 height_units="m", height_reference="ELLIPSOIDAL_H",
                 vertical_datum="WGS84", nodata=-9999),
        masks=[dict(asset=asset("MASK", "mask.tif"), purpose="VALID_SAMPLE", grid=grid,
                    parameters={}, values=dict(valid=1, invalid=0, nodata=-1),
                    exclusion_reasons={"invalid": "TEST"})],
        expected_height_reference="ELLIPSOIDAL_H",
        engine=dict(name="TEST", version="0", build_digest=digest), source_commit="TEST",
        parameters={}, master_criteria=[dict(key="score", direction="MAXIMIZE")],
        master_candidates=[dict(acquisition_id=epoch["acquisition_id"], eligible=True,
                                measured_criteria={"score": 1.0})])
    return request, plan


def test_preprocessing_is_bound_to_plan_and_actual_rasters(tmp_path):
    from insar_monitor.processing.preprocessing import prepare_inputs
    request, plan = _bound_request(tmp_path)
    result = prepare_inputs(request, tmp_path, plan)
    assert result["selected_plan_hash"] == plan["manifest_hash"]
    assert result["status"] == "INPUTS_VERIFIED"
    changed = deepcopy(plan)
    changed["burst_products"][0]["size_bytes"] += 1
    rehash(changed)
    with pytest.raises(Exception, match="PLAN_IDENTITY_MISMATCH"):
        prepare_inputs(request, tmp_path, changed)


def test_preprocessing_rejects_geotiff_metadata_mismatch(tmp_path):
    from insar_monitor.processing.preprocessing import PreparationError, prepare_inputs
    request, plan = _bound_request(tmp_path)
    request["dem"]["grid"]["width"] = 3
    request["masks"][0]["grid"]["width"] = 3
    with pytest.raises(PreparationError, match="RASTER_METADATA_MISMATCH"):
        prepare_inputs(request, tmp_path, plan)

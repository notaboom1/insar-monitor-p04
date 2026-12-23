import copy
from urllib.parse import urlsplit

import pytest
from insar_monitor import asf_cart
from test_sarvex_asf_cart import feature, Source
from m02_helpers import PARENT, GRANULE


class RealisticSource(Source):
    def lookup(self, params, *, deadline):
        assert set(params) == {"granule_list"}
        rows = []
        for ident in params["granule_list"].split(","):
            item = copy.deepcopy(feature(ident == GRANULE))
            if ident == GRANULE:
                p = item["properties"]
                p["url"] = p["url"].replace("sentinel1-burst.asf.alaska.edu", "zc42k0jwg3.execute-api.us-west-2.amazonaws.com")
            rows.append(item)
            if ident == PARENT:
                metadata = copy.deepcopy(item)
                metadata["properties"].update(processingLevel="METADATA_SLC", fileID=PARENT+"-METADATA_SLC")
                rows.append(metadata)
        return rows


def test_real_asf_exact_lookup_and_gateway_alias():
    result = asf_cart.resolve_cart([{"kind":"BURST","id":GRANULE},
        {"kind":"PARENT_SAFE","id":GRANULE}], source=RealisticSource())
    assert [item["kind"] for item in result] == ["BURST", "SAFE"]
    scene, url = asf_cart.validate_burst_identity(
        asf_cart._resolve([GRANULE], "BURST", RealisticSource())[0])
    assert urlsplit(url).hostname == "sentinel1-burst.asf.alaska.edu"
    assert result[1]["id"] == PARENT


def test_gateway_path_mismatch_is_rejected():
    scene = asf_cart._resolve([GRANULE], "BURST", RealisticSource())[0]
    bad = scene.model_copy(update={"url": "https://zc42k0jwg3.execute-api.us-west-2.amazonaws.com/wrong/2.tiff"})
    with pytest.raises(asf_cart.CatalogueProtocolError):
        asf_cart._canonical_burst_source(bad)

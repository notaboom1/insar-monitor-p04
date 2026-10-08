"""Opt-in, read-only catalogue smoke test. No EDL credentials, downloads or paid jobs."""
import os
import pytest
from insar_monitor.catalogue import AsfCatalogue
from insar_monitor.models import SearchRequest

@pytest.mark.live
@pytest.mark.skipif(os.environ.get("INSAR_LIVE_TEST") != "1", reason="Live ASF integration not requested")
def test_asf_public_burst_schema_live():
    request = SearchRequest.model_validate_json(open("examples/search_request.json",encoding="utf-8").read())
    result = AsfCatalogue().search(request,bursts=True)
    assert result.catalogue_complete
    assert result.products, "No catalogue results: inspect live provider/coverage before treating this as successful integration"
    assert all(s.full_burst_id and s.subswath for s in result.products)

@pytest.mark.live
@pytest.mark.skipif(os.environ.get('INSAR_LIVE_TEST') != '1', reason='Live ASF integration not requested')
def test_asf_public_slc_search_and_grouping_live():
    from pathlib import Path
    request=SearchRequest.model_validate_json((Path(__file__).parent.parent/'examples/fairbanks_request.json').read_text())
    result=AsfCatalogue().search(request)
    assert result.catalogue_complete and result.metadata_valid
    assert result.products, 'A zero-product response is not proof of working integration for this known historical case'
    assert all(p.product_type=='SLC' and p.polarization=='VV' for p in result.products)
    for stack in result.stacks:
        members=[p for p in result.products if p.stack_key==stack['stack_key']]
        assert len({p.relative_orbit for p in members})==1
        assert len({p.direction for p in members})==1

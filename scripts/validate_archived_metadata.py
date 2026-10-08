"""Revalidate archived official ASF metadata fields, without any network access.

This is a fixture validation report, not a captured live catalogue search. The
three SLC scenes and separate burst are NOT a paired ASC/DESC dataset.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from insar_monitor.catalogue import AsfCatalogue, normalise_product
from insar_monitor.models import SearchRequest


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    fixture_dir = root / 'tests/fixtures/asf'
    provenance = json.loads((fixture_dir / 'PROVENANCE.json').read_text())
    for entry in provenance['files']:
        content = (fixture_dir / entry['local_file']).read_bytes()
        if hashlib.sha256(content).hexdigest() != entry['sha256']:
            raise ValueError('Archived fixture checksum mismatch')
    query = SearchRequest.model_validate_json((root / 'examples/fairbanks_request.json').read_text())
    features = json.loads((fixture_dir / 'slc_fairbanks_2021.json').read_text())['features']
    records = [SimpleNamespace(properties=f['properties'], geometry=f['geometry']) for f in features]
    # Complete=True here refers ONLY to these three supplied records. No claim
    # is made that they are all catalogue scenes in the requested area/period.
    result = AsfCatalogue.normalise(records, query, query.aoi, complete=True)
    assert len(result.products) == 3
    assert result.selected_stacks == {'ASCENDING': 'S1:IW:ASCENDING:094:VV'}
    assert result.missing_directions == ['DESCENDING']
    feature = json.loads((fixture_dir / 'burst_20180815.json').read_text())['features'][0]
    burst = normalise_product(SimpleNamespace(properties=feature['properties'], geometry=feature['geometry']), 'VV')
    assert burst.direction == 'DESCENDING' and burst.relative_orbit == 174
    assert burst.full_burst_id == '174_372326_IW3' and burst.burst_index == 5
    report = {
        'validation_mode': 'ARCHIVED_PROVIDER_METADATA_FIELD_PROJECTION',
        'status': 'PASSED',
        'source_commit': provenance['source_commit'],
        'live_catalogue_completeness_attested': False,
        'slc_pixels_downloaded': False,
        'slc_records': [dict(granule_id=s.granule_id, acquisition_date=s.acquired_at.isoformat(),
                             satellite=s.platform, direction=s.direction, relative_orbit=s.relative_orbit,
                             polarization=s.available_polarizations,
                             coverage=s.target_coverage_fraction) for s in result.products],
        'selection_within_archived_subset': result.selected_stacks,
        'missing_directions_in_archived_subset': result.missing_directions,
        'complete_acquisitions_in_archived_subset': result.stacks[0]['complete_acquisition_count'],
        'max_gap_days_in_archived_subset': result.stacks[0]['max_gap_days'],
        'independent_burst_case': dict(granule_id=burst.granule_id,
                                      acquisition_date=burst.acquired_at.isoformat(),
                                      direction=burst.direction, relative_orbit=burst.relative_orbit,
                                      full_burst_id=burst.full_burst_id, burst_index=burst.burst_index,
                                      parent_slc_id=burst.parent_slc_id),
        'scope_limit': 'Independent historical metadata cases. Not live API, authenticated availability, '
                       'a paired ASC/DESC stack, or a real SLC-to-burst acquisition run.'
    }
    output = root / 'reports/qa/archived_metadata_validation.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print(output)


if __name__ == '__main__':
    main()

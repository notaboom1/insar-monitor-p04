# Actual Sentinel-1 metadata, with no measured image samples

Contains modified Copernicus Sentinel data 2020.

Copernicus Sentinel data 2020 (precise orbit product generated 2021).

The two data files retain exact bytes from
[isce-framework/s1-reader at 5a78c32608b493df32ae9c336d85af88b092aab5](https://github.com/isce-framework/s1-reader/tree/5a78c32608b493df32ae9c336d85af88b092aab5/tests/data).
`PROVENANCE.json` records their original paths, Git blob IDs, SHA-256 hashes
and byte counts. The repository Apache license is retained in
`S1_READER_LICENSE.txt`; its original test-data description is retained in
`UPSTREAM_TEST_DATA_README.md`.

The upstream authors replaced every measurement TIFF in the small SAFE ZIP
with an empty file. Annotation/orbit parameters are actual data. No SLC signal
has been invented or substituted, and this is not an image processing test
scene. The verification harness checks the empty TIFF condition explicitly.

The [European Commission's Copernicus Sentinel legal notice](https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice)
permits lawful reproduction, distribution and modification of Sentinel data,
with source attribution and its stated terms. These data are provided without
any express or implied warranty, including suitability for a particular use.
The [official Copernicus Data Space terms](https://dataspace.copernicus.eu/terms-and-conditions)
identify that notice as the governing terms for Sentinel data. This fixture
does not change those terms or the original upstream repository license.

The source handoff includes these 6,754,224 bytes for offline metadata checks.
The runtime wheel need not contain them. The optional developer downloader
`tools/fetch_upstream_metadata.py` can fetch the same two hash-pinned inputs
from their original source if a test-data copy is missing.

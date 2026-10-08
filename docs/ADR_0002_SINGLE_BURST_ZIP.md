# ADR 0002: Bound the first data ingestion to one official ASF burst ZIP

Status: implemented, live-provider verification pending. Date: 2026-10-07.

The M0.1 `acquire` wrapper invoked external burst2safe for a whole epoch with no resumable
cache or allocation preflight. Its success test was only presence of `manifest.safe`.
For this pilot that is too weak and bypasses the new download controls.

Use ASF's documented `/{parent}/{subswath}/{polarization}/{index}.zip` representation for one
explicitly selected burst. Validate URL/plan identity, stream/cache/resume the archive,
extract in private staging and publish only after offline SAFE checks. The endpoint is
not an arbitrary polygon crop. Source indices come from metadata, not fullBurstID guessing.

This changes only the small ingestion pilot. It does not replace the approved future
ISCE2 / StaMPS / MintPy architecture or the future multi-burst burst2safe integration.
There is no extra catalogue image-library dependency; TIFF/XML validators are an `io` extra.

The old unbounded `acquire` action fails with a migration instruction instead of bypassing
limits. One downloaded burst is never labelled a complete acquisition or stack. Direct
multi-burst packaging, scheduling and SAR processing remain out of scope.

A strong ETag + If-Range + matching Content-Range protects resume. ETag is NOT treated as an
MD5 checksum. Weak/no validator, ignored Range, and 416 do not allow blind append/completion.
Credentials are never forwarded to signed S3 redirects or stored in receipts. Local SHA256
is an integrity check, not a provider digital signature or cache-freshness guarantee.

## Primary references

- ASF Burst Extractor API, formats and authorization: https://sentinel1-burst-documentation.asf.alaska.edu/
- ASF upstream authentication bootstrap: https://raw.githubusercontent.com/ASFHyP3/burst2safe/develop/src/burst2safe/download.py
- ASF catalogue parameters: https://docs.asf.alaska.edu/api/keywords/
- HTTP validators/ranges: https://www.rfc-editor.org/rfc/rfc9110.html#name-if-range
- TIFF reader: https://github.com/cgohlke/tifffile

Documentation/API support is separate from actual deployment validation. See the failed live
evidence and actual passed local tests in `reports/m02/`.

# InSAR Monitor - M0.2 / 0.3.0

Sentinel-1 metadata discovery, stack screening and **bounded single-burst SAFE ingestion**.
No simulated production scenes, generated deformation values, PS/SBAS processing or forecast module.

**Current validation boundary:** local tests pass. The live ASF pipeline has NOT passed in the build environment:
DNS resolution failed, and no Earthdata credentials were available. A protocol test against a real local HTTP
server is not a test against ASF. Full evidence: `docs/VALIDATION.md`, `reports/m02/`.

## Install

Python 3.11+ is declared; Linux x86_64 / Python 3.13.5 was actually tested.
Windows/macOS and clean online dependency resolution are not verified.

```bash
python -m venv .venv
```

Activate on Windows PowerShell with `.\.venv\Scripts\Activate.ps1`, on bash/zsh with
`source .venv/bin/activate`. Then:

```bash
python -m pip install -c requirements-runtime.lock -c requirements-io.lock -e ".[test,geodesy,io]"
python -m pytest -q
```

`io` adds only `tifffile` and `defusedxml`; it does not add GDAL, ISCE or burst2safe.
For metadata only: `python -m pip install -c requirements-runtime.lock -e .`.
The constraints files are tested reference versions, not cross-platform hash locks.

## First real check on your own machine

```bash
insar-monitor doctor --output work/doctor.json
insar-monitor live-check examples/fairbanks_request.json --output work/live-01
```

`live-check` requires a NEW output directory. It performs a real SLC search, real burst search,
subset preparation, integrity checks and offline replay of those new provider responses.
It uses a small historical AOI/time window, not today's data. It never loads test fixtures.
A failure returns exit code 1 and retains diagnostic evidence. No download occurs by default.

Earthdata credentials are required ONLY for data extraction. Use an Earthdata token in the
`EARTHDATA_TOKEN` environment variable, or a local `.netrc` (Unix mode 600) for
`urs.earthdata.nasa.gov`. Username/password environment variables are supported as a last choice.
Do not send passwords/tokens in chat or commit them. The program never writes a `.netrc` itself.
See `docs/QUICKSTART_UK.md` for token entry without showing it in terminal output.

After local credential configuration, a separate explicit command requests ONE burst:

```bash
insar-monitor live-check examples/fairbanks_request.json --output work/live-02 --download-one-burst
```

If metadata passes but the download fails, retain `work/live-02/subset.json`. Retry the exact
same planned burst without repeating all metadata searches:

```bash
insar-monitor preflight-burst work/live-02/subset.json --stack 0 --epoch 0 --burst 0 --output work/downloads
insar-monitor download-burst work/live-02/subset.json --stack 0 --epoch 0 --burst 0 --output work/downloads
```

## Existing discovery workflow

```bash
insar-monitor search examples/fairbanks_request.json --output work/slc.json
insar-monitor prepare-subset work/slc.json --output work/subset.json
insar-monitor preflight-burst work/subset.json --output work/downloads
insar-monitor download-burst work/subset.json --stack 0 --epoch 0 --burst 0 --output work/downloads
```

Indices are zero-based: **one selected burst within one swath/epoch**, not all bursts in the
acquisition or stack. No automatic full-SLC fallback is implemented. Plans with integrity,
identity, completeness or preparation errors are rejected before any data download.

The remote request uses ASF's documented `file_type=zip` to obtain a single-burst SAFE,
not a fabricated polygon crop API. Source URLs are derived only from matching catalogued
parent/swath/polarization/index. EDL session cookies are established via the upstream
bootstrap pattern; live credential/session compatibility remains unverified here.

## Receipt, cache, resume

Each completed download has a `result.json`, including selection, plan/code hashes, package
versions, archive hash, measured asset-response body bytes, SAFE file hashes and validation
results. Failed operations have separate FAILED evidence under `<output>/runs/`.

Downloads stream to `.part`. Safe byte-range resume requires a verified partial hash, known
length and a strong ETag. A changed/ignored Range restarts rather than appends. Weak/no ETag
also restarts. Corrupt caches fail explicitly. OS locks prevent simultaneous writers to the
same entry; a process crash releases the lock. The `.lock` file itself may remain.

A completed ZIP cache hit is SHA256-checked and causes no network request. It proves local
integrity, not a new provider availability/freshness check. Repeating the same completed
selection revalidates the existing SAFE without creating another data copy.

By default the ZIP cache and validated SAFE are both retained. This supports repeatability
but is not minimal possible disk use. No global cache eviction, cross-plan SAFE deduplication,
multidownload scheduler or auto-removal of user data is implemented.

Hard configured archive/unpacked bounds plus a free-space reserve are checked before work.
The transfer budget is enforced on received asset-body chunks; HTTP/TLS/auth/poll overhead is
not included, and an arriving chunk can cross the budget before cancellation. Reported sizes
are NOT measured total network traffic, peak RAM or platform-wide peak disk consumption.

## SAFE validator

```bash
insar-monitor validate-safe path/to/product.SAFE --output work/safe-validation.json
```

This command validates a LOCAL single-burst SAFE without network. With no catalogue selection,
`expected_identity_checked=false`. `download-burst` additionally compares the downloaded SAFE
with the selected catalogue identity.

Checks: safe ZIP paths/types/size/CRC, manifest local references/sizes/checksums, product and
auxiliary headers, orbit and time identity, one-burst dimensions and valid-sample masks,
geolocation grid sanity, uncompressed complex TIFF strips and bounded I/Q sample reads.

Supported pilot: one IW measurement TIFF, one burst, uncompressed strips, complex int16 or
complex float. Tiled/compressed TIFF and multi-burst/multi-swath SAFE are explicitly unsupported
by this validator. Structural success is **not** InSAR readiness or an ESA XSD certificate.
Calibration/noise vector semantics, exact AOI valid-sample coverage, full parent-SLC sample
comparison, orbit refinement, ESD, coregistration, phase and deformation accuracy remain unvalidated.

## Configuration and local UI

Copy/edit `config.example.toml`, use `insar-monitor --config config.toml ...`.
Settings precedence: defaults < TOML < `INSAR_*` / `INSAR_DOWNLOAD_*` environment.
Credentials and arbitrary remote endpoints are not accepted via HTTP API input.

```bash
python -m uvicorn insar_monitor.api:app --host 127.0.0.1 --port 8000
```

Metadata UI: `http://127.0.0.1:8000/ui/`. It is unchanged from M0.1: bbox/GeoJSON inputs and
metadata table, not a full interactive mapping app. Downloads remain explicit CLI operations.
The SAR processing endpoint still returns 501. No production authentication or worker queue.

## Migration from 0.2.0

Metadata result/plan schemas remain 0.2. Pure `geometry.py`, `reference.py`, `network.py` stay
byte-identical to M0.1. The unbounded legacy `acquire` subprocess is disabled; use
`preflight-burst` / `download-burst`. This deliberate restriction prevents silently fetching an
entire epoch. The legacy `burst2safe_command` builder is retained for future multi-burst work.

## Evidence and scope

Current validation: `docs/VALIDATION.md`. Previous increment: `docs/VALIDATION_M01.md`.
New protocol tests use explicit synthetic SAFE bytes only inside tests. The existing attributed
ASF historical metadata fixture is retained and not relabelled as live data or real radar pixels.

Stop point: close the live catalogue + authenticated single-burst SAFE check before implementing
multi-burst packaging, ISCE coregistration or PS/SBAS.

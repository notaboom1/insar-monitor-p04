# 0.3.0 / M0.2 - 2026-10-07

- Add explicitly bounded single ASF burst ZIP acquisition, EDL session handling, strong-ETag resume,
  SHA256 cache, disk preflight and crash-releasing locks.
- Add staged ZIP extraction and offline single-burst SAFE/XML/complex-TIFF validation.
- Add doctor, live-check, preflight-burst, download-burst and validate-safe CLI commands.
- Retire the unbounded legacy acquire subprocess; catalogue/metadata plan schema 0.2 retained.
- Add optional IO dependencies only; no ISCE/PS/SBAS/forecast module added.
- Live attempt FAILED at SLC_SEARCH due to environment DNS; no EDL credentials or real SAFE obtained.
- Existing mathematical modules remain byte-identical. Exact tests in docs/VALIDATION.md.

---

# 0.2.0 / M0.1

Audit-first hardening and Sentinel-1 metadata pipeline only.

- Preserve geometry/reference/network kernels byte-for-byte from M0.
- Add validated settings, structured logging, bounded ASF REST transport and raw-run evidence.
- Correct boundary-only intersection, strict geographic input validation and satellite-case normalization.
- Add distinct orbit/polarization stacks, acquisition slice union, time/coverage policy and deterministic selection.
- Link selected SLC metadata to catalogued ASF bursts, validate layout/epoch coverage and block unsafe preparation.
- Add explicit offline replay, minimal isolated web client and CLI entry points.
- Add archived real ASF metadata samples with pinned source provenance and expanded tests.
- Keep real live failures visible. No fake-scene fallback and no new PS/SBAS computation.

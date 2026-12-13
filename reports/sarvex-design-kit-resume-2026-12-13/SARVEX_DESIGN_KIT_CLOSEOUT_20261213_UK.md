# SARVEX design-kit continuation — 2026-12-13

## Delivered

- Continued the local project-first desktop workflow and SARVEX design-kit integration already present on branch `codex/fix-asf-extraction-path-errors`.
- Committed the satellite service and guided-mode corrections locally as `3a0b2f7`; nothing was pushed.
- Added two ArcGIS map choices: World Imagery satellite imagery and the Static Basemap Tiles hybrid layer with labels. Both use the same-origin backend proxy; the API key stays out of browser URLs and project manifests. New projects default to satellite imagery, and the chosen map view is stored with the project.
- Corrected the user-mode record so it no longer claims a generated engine rule version. Guided mode now says that this build does not choose scientific parameters automatically; `automatic_decisions` stays `null` until an implemented recommender exists.

## Verification

- Focused desktop/service/project tests: **16 passed** (`test_desktop_workflow_api.py`, `test_local_projects.py`, `test_desktop_credentials.py`, `test_desktop_services.py`).
- `node --check` passed for `geo-map.js`, `project-workflow.js`, and `app.js`.
- `git diff --check` passed; Git only reported existing CRLF/LF normalization notices.
- Browser smoke test used an isolated local fixture service that replaced ArcGIS metadata and tile responses. Satellite and hybrid-with-labels modes rendered the fixture; the hybrid choice survived a page reload and reopening the project. The fixture explicitly reported that no external provider request was made. No real ArcGIS key, Earthdata token, ASF search, download, or processing run was used.
- `native-release-inputs.json` in this folder records the prior 27/27 release-source preflight at revision `d6e2f92`; it is not evidence of a Portable/Setup build from the current source revision.

## Open requirements and limits

- The guided form still lacks a validated scientific recommender for selecting PS/SBAS options from the data, connected network, and resource limits. The UI now discloses this instead of recording a placeholder rule as if it were generated advice.
- Earthdata browser OAuth is not configured in this build: the required application registration and redirect URI are absent. The existing Burst Extractor route also needs its `asf-urs` cookie, so a passing bearer-token check alone does not establish download readiness. The private ASF stack runtime is absent from this checkout.
- A user-owned ArcGIS Location Platform key with World Imagery and Static Basemap Tiles access is required for live map tiles. The smoke test validated local routing and mode persistence, not real-provider entitlements, imagery quality, or billing behavior.
- No current-source Windows Portable or Setup package was built or accepted. `dist/` currently contains only a Python wheel, and the local build tools queried for Portable/Setup (`makensis`, `zig`, `cl`, `msbuild`, `ninja`) were unavailable.
- Scientific readiness remains `NOT_VALIDATED`; scientific acceptance remains false. No real SAR observations were newly searched, downloaded, or processed.

## Official service references

- [ArcGIS World Imagery MapServer service data](https://developers.arcgis.com/rest/basemap-styles/service-data/)
- [ArcGIS Static Basemap Tiles](https://developers.arcgis.com/rest/static-basemap-tiles/)
- [ArcGIS HTTP authorization headers](https://developers.arcgis.com/documentation/security-and-authentication/reference/http-authorization-headers/)
- [NASA Earthdata user tokens](https://urs.earthdata.nasa.gov/documentation/for_users/user_token)

## Continuation update — 2026-12-13

- Implementation and regression coverage for this continuation were committed locally as 7d4ab87; no push was made.

- Added a Python 3.11-safe junction check shared by the local processing modules. Python 3.11 has no `Path.is_junction()`; the compatibility helper uses it when available and otherwise checks Windows reparse metadata conservatively. A live local `/api/capabilities` request now returns HTTP 200; ASF is reported as `PRIVATE_ASF_RUNTIME_MISSING_OR_INVALID` instead of failing during capability discovery.
- Project runs now retain a fingerprint of processing-relevant inputs. The project list reports result freshness (`CURRENT`, `STALE`, `UNKNOWN`, or `NONE`), and job submission can reject a stale project revision before queueing. The project editor now persists acquisition selections and all supported job-form controls, and blocks navigation when saving fails.
- Added georeferenced result-map support for explicitly described EPSG:4326 affine grids, map-style controls, an LOS overlay with opacity, and pixel selection. Unsupported or incomplete georeferencing is not placed on geographic tiles. When no ArcGIS key is configured, the UI labels the OpenStreetMap fallback as schematic.
- An isolated browser smoke test created a project, saved an AOI and PS/Advanced settings, reloaded the page, and reopened the saved project with those selections restored. No processing job was launched. The result screen with no products showed no fabricated chart or map layer.
- The bundled Fernandina real-data case completed locally without network access or MintPy. It contains 36 epochs, 102 interferograms, and a 32 × 32 crop; its time series matched the pinned upstream estimates. This is regression evidence only: the output retains `scientific_readiness=NOT_VALIDATED` and `scientific_acceptance=false`.
- Focused compatibility, project, workflow, result-map, and burst tests: **77 passed** with one Starlette/AnyIO deprecation warning. The real Fernandina regression test: **1 passed**. Python compilation, JavaScript syntax checks, and `git diff --check` passed.
- Desktop restart/recovery integration checks: **5 passed**. They cover a real HTTP job/result/map/time-series round trip with synthetic test input, incomplete-job recovery, cancellation recovery, worker crash recovery, and recording a lost job owner.
- Manual browser verification with the bundled Fernandina sample created one local SBAS job (36 epochs, 102 IFGs, 32 × 32), then displayed its radar-grid LOS raster and a clicked pixel's 36-date time series. The grid has no WGS84 affine transform, so the UI correctly kept it off geographic basemaps. After reloading the page and restarting the isolated app, the completed project and result reopened with exactly one job and no rerun.
- Fixed two project-resume gaps found during browser verification: preset buttons now persist the method and form values to the active project, and opening a saved project selects its useful stage from its persisted inputs/runs/results. Browser checks confirmed the preset project reopened at SBAS settings with its input, reference pixel, and coherence restored, while a completed project reopened at the result viewer.
- JavaScript syntax checks and `git diff --check` passed after these final fixes. No browser automation submitted an additional job during the recovery checks.

## Remaining acceptance limits

- The browser OAuth application registration and redirect URI are not configured. No user Earthdata token or ArcGIS key was used. Live provider entitlement, authenticated ASF search/download, and the private ASF assembly runtime remain unverified or unavailable.
- Windows Portable and Setup acceptance was not performed on this source revision. The earlier 27-input release preflight belongs to revision `d6e2f92`, not the current source.
- The map was smoke-tested with the schematic OpenStreetMap fallback. Live satellite tiles and provider billing/access were not validated. The guided mode still has no scientific parameter recommender, and advanced controls remain limited to the exposed specification and supported form fields.
- No external acquisition was downloaded or processed. Scientific readiness remains `NOT_VALIDATED`; scientific acceptance remains false.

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

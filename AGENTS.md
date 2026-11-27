# InSAR Monitor: instructions for Codex

## Project context and current boundary

This is an existing project, not a greenfield architecture task. Preserve the approved design.
Application baseline: M0.2, Python package version 0.3.0. The handoff adds documentation,
explicit TODO modules and repository checks, not a new SAR algorithm or a new architecture.

The runtime already implements ASF SLC/BURST metadata discovery, AOI validation, separate
ascending/descending relative-orbit stack screening, subset planning, evidence/replay,
bounded single-burst download with cache/resume, and a limited SAFE validator.
`geometry.py`, `reference.py`, `network.py` are numerical primitives, NOT a complete InSAR pipeline.
The existing static UI is in `src/insar_monitor/web/`. `frontend/` is only the planned
React/Next.js client, not a second working UI. Production services do not yet exist.

Historical M0.2 evidence: 256 passed, 2 opt-in live tests skipped in ordinary pytest.
The separately attempted live validation FAILED on DNS. No real burst ZIP or radar samples
were acquired; Earthdata authorization and actual provider SAFE compatibility remain unverified.
Do not turn this historical failure into a current success or claim scientific validation.
Fresh handoff checks are in `reports/handoff/` and `docs/HANDOFF_VALIDATION_UK.md`.

## Sources and reading order

For initial onboarding read README.md, TODO.md (P0), and docs/CODEX_HANDOFF_UK.md.
For architectural boundaries consult docs/ARCHITECTURE_APPROVED_UK.md (authoritative design,
unaltered), docs/ARCHITECTURE_UK.md (the same core design retained from the package), and
ALREADY APPROVED docs/ADR_0002_SINGLE_BURST_ZIP.md (the bounded one-burst pilot).
Use docs/VALIDATION.md and reports/m02/ for historical M0.2 validation limits.
Use docs/IMPLEMENTATION_STATUS.md for file ownership and actual vs planned functionality.
Do not re-read all documents for a typo fix; read the sources relevant to the requested change.
When the sources do not settle a contract, document the gap instead of inventing it.

## Non-negotiable boundaries

- Keep the modular Python/FastAPI control plane; no heavy SAR inside HTTP handlers.
- Keep the approved classic chain: ASF bursts -> multi-burst burst2safe -> ISCE2 topsStack
  -> StaMPS for classic PS or MintPy for SBAS -> geodesy/quality/publication.
  The implemented one-burst ZIP pilot is not a replacement for the later multi-burst integration.
- PostgreSQL/PostGIS, Celery/RabbitMQ, object storage and separate processor containers stay
  planned; do not silently substitute SQLite, Redis, a different SAR engine or a new framework.
- Preserve current module paths and public CLI/API contracts unless a demonstrated defect
  requires a minimal change. Do not move the existing working code to match an imagined tree.
- TODO modules contain `IMPLEMENTED = False` and no success-returning algorithms. They are
  not wired into routes/workers. Replace a placeholder only within an authorized task and
  add meaningful tests; do not create mock processing to fill an architecture diagram.
- Do not implement optional engine alternatives or forecasting ahead of the live acquisition gate.

## Scientific/data rules

Never generate production scenes, random PS, fake coherence, displacement or forecast values.
Synthetic examples belong ONLY in explicit tests. Archived metadata fixtures are historical,
not a live provider response and not a complete catalogue. Failed live calls must fail, not
return an empty success or fall back to fixtures. Replay is explicitly requested and labelled.

Separate ASC/DESC and relative orbits. Slices of one acquisition are not separate epochs.
Do not invent remote polygon-crop endpoints or silently download complete SLC scenes.
One burst is not a full AOI/epoch/stack. Metadata/structural checks are not phase validation.

LOS is not vertical. Preserve units, signs, reference datum/epoch, spatial support, observed
dates and covariance scope. North motion is not independently recovered from only two LOS.
Internal reference consistency does not prove physical stability. Keep raw signed arrays
immutable; positive values are not automatically errors; zero and NoData are different.
Do not invent thresholds or a millimetre-accuracy claim. Retain accepted/rejected inputs,
checksums, versions, diagnostic logs, reason codes and independent validation limitations.

## Dependencies, credentials, execution

Use pyproject.toml as the dependency source. requirements-runtime.lock and requirements-io.lock
are reference constraints, not portable hash-locked guarantees. SAR/MATLAB dependencies must
live in their own processor images, not in the API environment. Do not add frontend or worker
dependencies until implementing the corresponding approved component.

Never print, commit or include Earthdata credentials, `.netrc`, `.env`, auth cookies or signed
URLs in reports. Use local environment/.netrc only. Do not read those secret files into the
agent context. Missing credentials require the user to configure them locally, not send them
in chat. Preserve HTTPS checks, allowed hosts, credential redirect boundaries, size/time/disk
limits, archive path checks and explicit download selection.
No automatic full-stack downloads, paid jobs, external publication or destructive cache cleanup.
Metadata-only search is separate from data download. Request explicit authorization before
an authenticated download unless the task already authorizes that bounded operation.

## Commands from repository root

```bash
python -m venv .venv
# Activate the environment for your OS; see README.md.
python -m pip install -r requirements-dev.txt
python scripts/check_project.py --report work/project-check.json
python -m pytest -q
python -m uvicorn insar_monitor.api:app --host 127.0.0.1 --port 8000
```

Optional network checks, only when the task requests live validation:

```bash
insar-monitor doctor --output work/doctor.json
insar-monitor live-check examples/fairbanks_request.json --output work/live-codex-01
```

`live-check` needs a NEW output directory. No SLC download occurs by default. See the README
for the separate authorized one-burst command. Never relax tests just to get a green run.
Do not run scripts/browser_smoke.py during ordinary offline checks: it needs optional
Playwright/Chromium and writes historical qa paths; use a new output path for new evidence.

## Delivery discipline

Start with the first unfinished P0 task in TODO.md, not a new feature module.
Preserve historical reports; write fresh evidence under work/ or a new reports directory.
Do not claim Windows/macOS/Docker/live/scientific checks unless they actually ran and passed.
Record the commands, environment, passed/failed/skipped counts and validation boundary.
For each increment report Completed / Validation / Problems / Next step, list changed files,
and stop at the requested scope. No automatic advance to the next large module.
Update TODO.md and docs/IMPLEMENTATION_STATUS.md when a capability actually changes.
FILES.md/HANDOFF_MANIFEST.json describe the delivered snapshot; update them when preparing
a new handoff, but do not rewrite historical M0.2 manifests as if they were current evidence.


## Review sequence and run admission (2026-11-24)

Follow [the scoped fix sequence](reviews/p04_deep_review/prompts/00_MASTER_FIX_SEQUENCE_UK.md),
[run admission rules](reviews/p04_deep_review/prompts/01_RUN_ADMISSION_RULES_UK.md),
and [the review appendix](reviews/p04_deep_review/AGENTS_APPENDIX_UK.md).
The 2A through 2F increments are recorded in docs/REVIEW_PROGRESS.md. The user has
authorized continuation through the remaining review checks in this session; continue
in scoped increments and record any environment or scientific blockers.
See [the progress log](docs/REVIEW_PROGRESS.md) for actual commands and unresolved gates.
Neither that log nor the initial readiness snapshot implements automatic admission.
Full processing and scientific release remain blocked until their executable checks exist
and their required current evidence passes. Preserve immutable inputs and historical evidence.

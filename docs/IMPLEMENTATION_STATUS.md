# Стан реалізації та відповідність погодженій архітектурі

Snapshot: M0.2 / 0.3.0 + Codex handoff. Це не нова архітектура.

## CDSE provider increment

`src/insar_monitor/providers/cdse.py` is now an explicit, independent CDSE
Sentinel-1 Burst adapter. It supports public OData burst search, platform and
ASCENDING/DESCENDING filters, AOI intersection, bounded OData pagination, UUID
metadata validation, local credential to Keycloak token exchange, one-burst and
explicit two-orbit pair downloads. Redirects are disabled
and replayed only to allowlisted CDSE hosts with the bearer token preserved.
The trusted redirect policy includes HTTPS subdomains of the official
`dataspace.copernicus.eu` domain used by the burst service.
Archive size, content type, ZIP magic, SHA-256, and temporary-file publication
checks are enforced. No automatic ASF fallback, full-SLC download, or
scientific/SAFE validation claim was added.

The CLI exposes `cdse-search`, `cdse-download-burst`, and
`cdse-download-orbit-pair`; credentials are read
from local `CDSE_*` environment variables or hidden terminal prompts and are
never written to evidence. `validate-burst-archive` reuses the SAFE structural
validator and requires a selected scene identity. Contract coverage is in
`tests/test_cdse.py`; one retrieved S1B burst has passed this validator, without
claiming scientific readiness. P0.3 evidence, archive/hash/SAFE byte counts, CRC and
I/Q spot-read limits are recorded in `docs/P0_VALIDATION_20261008_UK.md` and
`work/p03-20261008/cdse-single-burst-validation.json`.

An explicit ASC/DESC CDSE pair was subsequently downloaded and structurally
validated from the user's AOI search. Both ZIP CRC checks and catalogue identity
cross-checks passed. Per-burst SAFE/TIFF reports and limitations are recorded in
`docs/CDSE_ORBIT_PAIR_VALIDATION_20261008_UK.md`. This remains two individual
bursts, not a complete multi-burst AOI acquisition or a scientifically validated
cross-orbit InSAR pair.

P0.4 environment verification on 2026-10-08: a fresh `.venv-p04` was created with
Python 3.12.14 and `requirements-dev.txt` installed successfully from the local
package cache. `pip check` reported no broken requirements; `scripts/check_project.py`
passed and the full suite passed (321 passed, 3 skipped) from that clean environment.
The repository report is `work/p04-check-clean-20261008-final.json`. Browser smoke passed
both in installed Chrome (`work/p04-browser-smoke-20261008-final/`) and in the Playwright-
managed Chromium (`work/browser-smoke-20261008T115250Z/`) without a system-browser override.
The first GitHub run passed Windows and Docker but failed Ubuntu and macOS. The Ubuntu
log showed CSP blocking `page.wait_for_function` because it evaluates a JavaScript string;
the script now waits with a Playwright text locator instead. This fix passed local
Playwright smoke on managed Chromium (`work/browser-smoke-20261008T133236Z/`), with
`pip check`, `scripts/check_project.py`, and pytest (321 passed, 3 skipped) also passing.
No live search or download was attempted. The script accepts fresh output paths and uses
a unique `work/` directory by default. Playwright is pinned as the `browser` optional
extra included in `requirements-dev.txt`; it is installed only in the ignored local
`.venv-p04`. The default Windows temporary directory was inaccessible to the sandbox,
so bootstrap, tests, and browser process launch needed an approved elevated runner.
`.github/workflows/p04-validation.yml` defines the Python/browser test matrix for
Ubuntu, Windows and macOS plus a separate Docker build. The user's second GitHub Actions
run (commit `533471c`) passed, but a later commit exposed that the workflow invoked the
duplicate `scripts/browser_smoke.py`, which still used the CSP-blocked JavaScript wait.
Commit `36a5869` fixed that executed copy. GitHub Actions run #4 passed all
Linux/Windows/macOS Python/browser jobs and the Docker image build, closing the remote
platform matrix and Docker checks. This successful run is the remote evidence for the
final smoke-test source.
P0.4 is complete.
P1.1 is in progress. An offline `prepare-multiburst` command now validates the
integrity-checked subset plan, requires a passing metadata-footprint AOI check, verifies
one complete stack/epoch, checks burst/granule identity and contiguous identifiers, and
prepares an explicit all-granule request for the upstream `burst2safe` CLI. It does not
execute the command or download data. Bounded execution/cache quotas, annotation-based
cross-slice continuity, parent-SLC sample comparison, and valid-sample AOI coverage remain
open; `scientific_readiness` stays `NOT_VALIDATED`.
On Python 3.12.14, the nine new offline contract tests pass, the full suite passes
(329 passed, 3 skipped), and `scripts/check_project.py` passes. The suite required a
short Windows temp path to stay below the machine's path-length limit. No authenticated
download, SAFE assembly, or live provider check was run in this increment.
The next offline increment adds `prepare-multiburst-pair`, which validates a
reference/secondary candidate from one stack and prepares separate `burst2safe` argv
for both epochs. It rejects cross-direction/cross-relative-orbit mixing, mismatched
ordered full-burst IDs, cross-polarization pairs, reversed acquisition chronology, and
epochs spanning over two minutes. ASCENDING and DESCENDING remain independent stacks;
they are not paired into one interferogram. The JSON status remains
`MULTIBURST_PAIR_PREPARED_NOT_EXECUTED` / `NOT_VALIDATED`; no download or SAFE assembly
is executed. Four new offline contract tests pass, 13 total in `tests/test_multiburst.py`.
Annotation-level cross-slice continuity and valid-sample AOI coverage remain open.
The next increment adds offline `validate-multiburst-safe` for one assembled SAFE and
`validate-multiburst-pair` for the two assembled epochs. They check ordered burst IDs and
times, annotation/header identity, dimensions and complex TIFF layout, per-burst valid-sample
vectors, manifest/checksums, and matching pair layout. Both report structural validation only;
neither proves parent-SLC equality, spatial continuity, AOI valid-sample coverage or InSAR
readiness. CI run #6 passed the single-epoch validator, run #7 passed the pair validator,
and run #8 passed the CLI-level pair-plan test on Linux/Windows/macOS plus Docker build.
Seven targeted synthetic tests pass locally for this validator increment. CI confirms the
code contract, not provider output or science. No real multi-burst SAFE was assembled or
checked, and `burst2safe` is not installed in the current local environment. Continuing
toward spatial-continuity/AOI coverage requires a real assembled SAFE and explicit measurable
acceptance criteria; processor readiness remains blocked until those checks exist.

The next increment adds the explicit CLI command `assemble-multiburst-pair`. It executes
the two prepared `burst2safe` granule lists sequentially with `shell=False`, local inherited
credentials only, a new-output-path requirement, deadline/disk-reserve/output-size guards,
and no retained upstream console logs. It validates each resulting SAFE and then the pair;
failure reports retain safe reason text and partial outputs without recording credentials.
No HTTP route starts this network action. The upstream executable must be installed in a
separate SAR environment and supplied on PATH or via `--executable`. Local targeted tests:
54 passed, 1 skipped, with six pre-existing archive-cleanup tests deselected after they hit
Windows `WinError 5`; the checker passes. Cross-platform CI has not yet run for this increment.
No authenticated acquisition or actual SAFE assembly was performed. Parent-SLC equality,
spatial continuity, AOI valid-sample coverage, phase/ESD and InSAR readiness remain open.
Усі runtime-файли початкового M0.2 залишені на місці; порівняння hashes записано в
reports/handoff/preservation.json. Повний перелік кожного файла: FILES.md.

| Погоджений шар | Реально наявне | Явний TODO | Джерело |
|---|---|---|---|
| Frontend | src/insar_monitor/web/{index.html,app.js,style.css}, FastAPI /ui/ | frontend/src/: React/Next.js, map, rich results | A1/G1 |
| API/control | api.py, cli.py, models.py, config.py, logging_setup.py | projects.py, execution.py, artifacts.py; planned routes | A1/A2 |
| Acquisition | aoi.py, catalogue.py, http_source.py, stacks.py, planning.py, subset.py, providers/cdse.py (limited) | multiburst.py; ASF/CDSE multi-burst fallback orchestration | B1/D |
| Single-burst IO | download_config.py, transfer.py, ingestion.py, safe_validation.py | real provider acceptance; full epoch/layout validation | ADR_0002/B1 |
| Provenance | provenance.py, replay.py, diagnostics.py | durable distributed run registry | A2 |
| SAR processing | network.py лише graph QA; endpoint 501 | processing/{preprocessing,isce2,sbas,mintpy,stamps,ps,auto}.py | B2-B5/C |
| Geodesy | geometry.py: чисельна LOS inversion; reference.py: internal screening | controls.py, quality.py, geodesy/*.py | E/F/G2 |
| Storage | локальні manifests/cache | storage/{postgres,object_store,timeseries}.py, migrations/ | A3 |
| Workers | немає daemon/queue | workers/{scheduler,sar,geodesy,forecast}.py | A1/A2 |
| Publication | metadata table/JSON у current UI | publication.py, results frontend | G1 |
| Forecasting | немає | forecasting/{models,evaluation}.py | G3 |
| Deployment | deploy/Dockerfile для metadata API | окремі SAR images, production orchestration/security | A4 |

## Значення статусів

`IMPLEMENTED_LOCAL`: реальний виконуваний код наявний у межах M0.2; перевірений локально,
але не означає closed live/provider/phase/science gate.
`IMPLEMENTED_LIMITED`: справжня вузька чисельна або compatibility функція; не весь погоджений шар.
`TODO`: тільки docstring/comments і marker, немає алгоритму/контейнера/успішного результату.
`TODO_NAMESPACE`: importable namespace майбутнього пакета, не реалізована служба.
`TEST`: automated tests; synthetic edge cases не підмінюють production data.
`SOURCE_DOCUMENT` / `HISTORICAL_EVIDENCE`: незмінні передані джерела/попередні журнали.
`IMPLEMENTED_TOOL`: локальні засоби перевірки структури handoff, не InSAR calculations.

## Незакриті межі та відомі дрібні неузгодження

Немає успішного live ASF/авторизованого burst SAFE в попередніх доказах, немає PS/SBAS.
`scientific_readiness` залишається NOT_VALIDATED. Будь-які успіхи поза цим потребують нових evidence.
Старий `/health.stage` і description API містять M0.1 як scope metadata HTTP API;
package/API version дорівнює 0.3.0. Це успадкований текст, не proof of M0.1-only source.
Handoff його не змінює та не збільшує номер функціональної версії.

`acquire.py` містить лише legacy command builder та явну відмову для unbounded acquire.
`download-burst` є чинним bounded шляхом; не видаляти запобіжники заради старого command.

TODO-модулі не імпортуються жодним чинним runtime module і не реєструють маршрути/worker.
У них немає прихованих dependency imports або тестових fixtures. Порожні TypeScript modules
не вважаються готовими React components. Повні external engines не встановлюються в API venv.

Детальні числові результати повторної перевірки цього snapshot: docs/HANDOFF_VALIDATION_UK.md.

## Нова перевірка P0.1/P0.2 — 07.10.2026

Windows 10 / Python 3.12.14: встановлено незмінені pinned dependencies;
301 passed, 3 skipped; repository checker, CLI help, pip check і localhost HTTP smoke
успішні. Виправлено два Windows-дефекти: зіставлення SAFE manifest paths та UTF-8
читання completed receipt для кириличних шляхів. Додано regression tests.
Повний dev/io environment потребує Python 3.12+ через tifffile; metadata runtime
зберігає оголошену вимогу Python 3.11+ (окремо тут не перевірений).

Новий live gate PASSED: 7 SLC metadata records, 6 BURST records, 3 ASC/094 epochs,
2 integrity-checked replays з повним збігом результатів і поточного code hash.
DESC не відібраний, requested_directions_satisfied=false. Це успіх metadata pipeline
для доступного ASC-стеку, не підтвердження повноти BOTH або East/Up.
Earthdata відсутній, радарних ZIP/SAFE не отримано; scientific_readiness=NOT_VALIDATED.
Старі звіти незмінні. Деталі: P0_VALIDATION_20261007_UK.md;
evidence: work/p0-20261007/ та work/live-codex-20261007-03/.

P0.3, наступна спроба 07.10.2026: користувацький token-запуск завершився
AuthenticationRequired, 0 asset bytes; старі журнали не містять точної причини.
Локальний helper тепер підтримує --auth password для cookie-login; runtime зберігає
безпечні reason codes/HTTP status без секретів. 305 passed, 3 skipped після зміни.
Фактична Earthdata авторизація і burst SAFE залишаються непідтвердженими.
Докладно: work/p03-20261007/AUTH_DIAGNOSIS.md.

Після двох незалежних HTTP 401 виправлено callback password OAuth на ASF bulk-download
endpoint `https://auth.asf.alaska.edu/login` замість застарілого cumulus callback;
`auth.asf.alaska.edu` додано до allowlist. Код компілюється, project checker PASSED.
Повний privileged pytest повторно не запускався: automatic approval review тимчасово
заблокував зовнішні/поза-sandbox команди через usage limit; sandbox прогін мав 6 passed
і setup PermissionError через Windows temp restrictions. Попередній повний прогін до
цього однопунктового callback fix: 308 passed, 3 skipped.

Після підтвердження браузерного входу та повторного HTTP 401 виправлено ще один
інтеграційний дефект: password bootstrap тепер повторює актуальний ASFSession flow —
спочатку `POST /api/users/find_or_create_token`, потім BasicAuth OAuth GET для
створення `asf-urs` cookie. Токен читається лише в пам'ять; redirect для POST
заборонений, а BasicAuth надсилається тільки на URS. Додано contract coverage для
двох кроків, помилкового JSON і відсутнього access token. Повна локальна перевірка
після зміни: **310 passed, 3 skipped**, `scripts/check_project.py` PASSED,
`py_compile` PASSED. P0.3 ще не закритий: потрібен новий локальний `--auth-only`
запуск користувача.

Історичний проміжний варіант password bootstrap використовував прямий URS OAuth
маршрут ASF HyP3 SDK з callback `cumulus.asf.alaska.edu`; після повторного 401 він
замінений описаним вище актуальним ASFSession двокроковим flow. `BasicAuth`
залишається обмеженим точним URS host. Додано `check_authentication()` та
`--auth-only` у локальний helper; відмови записують лише allowlisted host/status.
Фактичний вхід за виправленим маршрутом ще потребує локального запуску користувачем.

Після нової спроби користувача з двокроковим flow знову отримано HTTP 401 на
`urs.earthdata.nasa.gov`; старий report не містив етапу запиту. Додано безпечне
поле `auth_stage` (`EARTHDATA_TOKEN`, `ASF_OAUTH_COOKIE` або `ASF_BURST`) до
наступних evidence, щоб відокремити відмову Earthdata від ASF cookie/EULA.
Нова спроба зафіксувала `EARTHDATA_TOKEN` + HTTP 401; production ASF application
вже авторизований і production ASF EULA прийнятий у браузері; додаткові MERIS/
Sentinel угоди не є причиною 401. Наступна дія — виправити truthful Study Area
профілю на `Land Processes`, повторно ввійти в Vertex і перевірити `--auth-only`.

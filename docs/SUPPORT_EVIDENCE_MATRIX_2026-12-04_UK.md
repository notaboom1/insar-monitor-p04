# Матриця доказів — A03–A06, ESD overlap preflight і V1–V4, 2026-12-04

## Стан

- Робоча база: main commit 8fe34f671c6db963c262552d42097f3e2686fc6a; hosted V4 worker matrix пройшов на цьому SHA.
- Поточний checkout має локальні незакомічені CI fixes для V4 fixtures/package acceptance та native-SBAS PyInstaller source fingerprint.
- Науковий статус: **`scientific_readiness=NOT_VALIDATED`**, **`scientific_acceptance=false`**.
- Перевірялися тільки синтетичні дані. Реальні SAR дані та незалежна точність не перевірялися.
- Для A03–A06/ESD: Python 3.12.16, цільові регресії: **10 passed**. Повний root pytest не запускався.
- Для V1: цільові HTTP acceptance тести пройшли на Python 3.12.16; останній окремий rerun підготовленого SBAS профілю також перевірив повну covariance.
- Для V4: фактичний локальний worker-набір — 12 passed; hosted V4 worker matrix пройшов у run 47385543876, але package acceptance зупинився на вже створеній evidence-папці. Native desktop/P0.4 runs 47385544207 і 47385544216 виявили date-only/UTC-instant test-fixture mismatch.
- Для native SBAS: Windows і Linux builds завершилися успішно у run 47385544315, але executable replay завершився WinError 3: frozen runtime шукав відсутній native_sbas_workflow.py у _internal/insar_monitor/processing. Локальний фікс додає п’ять source files як PyInstaller data і перевіряє byte parity; hosted rerun очікується.

## Зміни та докази

| Scope | Зміна | Перевірка | Межа доказу |
|---|---|---|---|
| A03 | Нормалізація scene jobs не створює `pairs: null` чи `connections` за замовчуванням. SBAS зберігає явно подані pairs/connections; PS не приймає їх і лишається на measured reference-star network. | `test_scene_network_normalization_is_idempotent_and_kind_specific` — повторне нормування default/explicit `scene_sbas` та `scene_ps`. | Не запускали повну scene SAFE/SLC обробку через installed worker у цьому increment. |
| A04 | Parent ESD prior перевіряється на повну requested scope, зберігає канонічну таблицю та SHA-256; кожен stack child отримує лише свій exact pair. Scene manifest записує scope по swath та ідентичність evidence. | `test_three_epoch_esd_stack_dispatches_exact_child_prior_and_keeps_parent_table` — реальний synthetic `process_stack`, звичайний і `ps_only`; `test_scene_esd_parent_scope_subsets_distinct_acquisition_ids_per_swath` — різні acquisition IDs для swaths. | Synthetic fixture only; не підтверджує наукову валідність ESD prior чи оцінки. |
| ESD overlap preflight | До submit перевіряються вибрані matching adjacent burst IDs і позитивна тривалість overlap окремо в обох acquisitions. Інвентар preflight показує перевірені інтервали; автоматичного переходу на geometry немає. | `test_esd_preflight_admits_only_adjacent_bursts_with_positive_metadata_overlap` — single-burst/disjoint selections блокуються; adjacent overlap приймається; geometry лишається окремим вибором. | Перевіряється metadata topology, не фазова когерентність чи достатність реальних ESD зразків. |
| A05 | PS sidecar описує фінальні HDF5 datasets у `mm` і `mm/year`; для відмінних вхідних одиниць зберігаються input units, contract hash та conversion lineage. | `test_safe_ps_queue_completion_and_observation_csv_use_final_mm_contract` — actual synthetic SAFE worker у standard і tiled режимах; HDF5 truth, completion descriptor і CSV перевірені. `test_prepared_ps_queue_observation_export_and_scene_sidecar_resolution` перевіряє prepared PS path. | Synthetic SAFE/prepared stacks only; не є real-data PS validation. |
| A06 | CSV route споживає hash-verified completion descriptor і product contract, резолвить job-relative SAFE/scene geometry та hash-bound prepared geometry (SBAS і PS), перевіряє зміни sidecar/geometry/product і виводить timestamp, coordinates, reference, LOS, datum, component та fit mask. | Prepared SBAS/PS мають реальні локальні workers і HTTP export; SAFE SBAS/PS також проходять worker/HTTP export. Scene-style SBAS/PS relative-path routes перевірені на completed product fixtures. Усього — 6 профілів маршруту, хоча scene fixtures не запускали scene processor. | CSV — експортування вибраного спостереження, не самостійний науковий observation bundle або повна covariance model. Scene fixtures підтверджують route/path handling, не повний scene execution. |
| V1 | Додано `insar-observation-bundle/1` з content SHA-256, точним вибором PS point ID або SBAS pixel, часовим планом з product labels/UTC instants, повним hash-bound geometry/time contract, source/receipt/product inventory, вимірами координат і LOS geometry, datum/support та явною uncertainty scope. JSON/HDF5 і CSV походять з одного normalized snapshot. | Цільовий набір endpoint acceptance: **5 passed** для prepared SBAS/PS, SAFE SBAS/PS (PS standard і tiled) та scene-style SBAS/PS route fixtures. Окремий rerun prepared SBAS з `store_covariance=true`: **1 passed**, включно з перевіркою covariance між native HDF5, bundle JSON та типізованим HDF5 export. Перевірено hash parity, HDF5 canonical JSON round-trip, CSV values, verified product binding, точний PS ID/date subset і відхилення змін geometry, sidecar contract та final HDF5 bytes. | Лише синтетичні дані. Scene-style cases перевіряють route/path handling на завершених product fixtures, але не запускають scene worker. Source identities беруться з перевірених receipts; final product та geometry bytes повторно перевіряються. Відповіді є hash-addressed snapshots, не persisted reports; V2 persistence не починався. Наукова готовність лишається `NOT_VALIDATED`. |

## V1: Verified native-product observation adapter

- Endpoints: `/api/jobs/{job_id}/observations.bundle.json`, `/api/jobs/{job_id}/observations.bundle.h5` та сумісний `/api/jobs/{job_id}/observations.csv`.
- PS bundle вимагає канонічний signed-int64 decimal `point_id`; SBAS bundle вимагає одну пару `row`/`column`. Повторний `date_label` query параметр фіксує часову підмножину в порядку продукту; типовий план бере весь axis, але не більш як 512 епох на один bundle.
- Bundle містить `bundle_sha256` над canonical JSON core, job request/result/pipeline receipt identities, engine receipt і final product hashes, verified geometry/time contract та asset hashes, source/engine hashes, units/sign/reference, valid flags та component datum. HTTP-відповідь також повертає `X-Insar-Bundle-Sha256`.
- HDF5 вміщує exact canonical JSON bytes і типізовані arrays з тим самим bundle hash. CSV серіалізується лише з нормалізованого bundle.
- Відсутня PS displacement σ та joint covariance позначаються `NOT_PROVIDED`; PS velocity fit standard error відокремлено від temporal covariance. SBAS per-pixel standard deviations і повна pixel covariance передаються, коли їх є у verified HDF5 output, з одиницями/scope.
- Acceptance пройшов для prepared SBAS/PS, SAFE SBAS/PS та scene-style route fixtures. JSON/HDF5/CSV використовують один bundle hash; у prepared SBAS додатково зіставлено pixel covariance з native HDF5 і типізованим HDF5 export. Tamper cases відхиляють зміну geometry, sidecar contract та final product bytes.
- Межі acceptance: сцени не оброблялися scene worker-ом; оригінальні джерела не перечитуються/не хешуються під час export, їхня ідентичність прив'язана до engine receipts. Тести синтетичні, без real-data або незалежного scientific acceptance.

## Цільові набори

Команди запускалися через `.venv312` з `-p no:cacheprovider` і коротким системним temp path. A03–A06/ESD цільовий набір дав **10 passed**. Окремий V1 endpoint набір дав **5 passed**; після ввімкнення covariance підготовлений SBAS acceptance було повторено окремо: **1 passed**.

Перевірені A03–A06/ESD вузли:

- `tests/test_native_pipeline.py::test_scene_network_normalization_is_idempotent_and_kind_specific`
- `tests/test_native_pipeline.py::test_scene_esd_parent_scope_subsets_distinct_acquisition_ids_per_swath`
- `tests/test_native_pipeline.py::test_three_epoch_esd_stack_dispatches_exact_child_prior_and_keeps_parent_table` — 2 параметри
- `tests/test_native_pipeline.py::test_esd_preflight_admits_only_adjacent_bursts_with_positive_metadata_overlap`

Перевірені V1 вузли:

- `tests/test_native_desktop.py::test_http_observation_export_reads_verified_prepared_sbas_contract_and_geometry` — prepared SBAS із covariance та tamper checks
- `tests/test_native_desktop.py::test_prepared_ps_queue_observation_export_and_scene_sidecar_resolution` — prepared PS та scene-style route fixture
- `tests/test_native_desktop.py::test_safe_sbas_queue_observation_csv_reads_hash_bound_geometry_and_exact_time`
- `tests/test_native_desktop.py::test_safe_ps_queue_completion_and_observation_csv_use_final_mm_contract` — standard і tiled

Отже, V1 endpoint acceptance закрито на синтетичних профілях. Це не замінює повний scene-worker acceptance, повний root suite або незалежну наукову приймальню.

## V2 progress

- Implemented product-bound PS and final native SBAS numerical profiles plus immutable reports; exact scopes and limits are in [V2_COMPARISON_RUNNER_UK.md](V2_COMPARISON_RUNNER_UK.md).
- `tests/test_comparison.py`: **27 passed** on synthetic products, including numerical PASS/FAIL, exact grid/time/sign/datum admission, support/exclusions, reference rebasing, product/job/receipt/geometry tampering, deterministic reports, and GNSS engine-artifact PASS/BLOCKED cases.
- Combined focused command `tests/test_comparison.py tests/test_native_sbas_workflow.py tests/test_quality_scientific.py`: **99 passed, 1 skipped**. Separate V1 prepared-SBAS observation-export regression: **1 passed**. Full root suite was not run.
- Environment: Python **3.12.16**, `.venv312`; `-p no:cacheprovider` and a new system temp directory avoided the repository junction's pytest temp ACL errors.
- Exact commands: `.venv312\Scripts\python.exe -m pytest -p no:cacheprovider -q tests\test_comparison.py tests\test_native_sbas_workflow.py tests\test_quality_scientific.py --basetemp="C:\Users\Юрченко Микола\AppData\Local\Temp\pytest-insar-v2-20261204-11"`; separate regression: `.venv312\Scripts\python.exe -m pytest -p no:cacheprovider -q tests\test_native_desktop.py::test_http_observation_export_reads_verified_prepared_sbas_contract_and_geometry --basetemp="C:\Users\Юрченко Микола\AppData\Local\Temp\pytest-insar-v2-20261204-12"`.
- GNSS `insar-relative-los/2` binds a declared engine artifact SHA-256 to verified manifest bytes. The old manifest fixture still yields evaluator PASS / V2 BLOCKED until that identity exists.
- SBAS `run.json` and HDF5 now bind a canonical source/runtime fingerprint. Product identities are hash-bound, not independently attested; an external third-party SBAS product adapter and V3 CLI/desktop path remain open. Scientific readiness remains `NOT_VALIDATED`.

## V4: Actual desktop worker and comparison acceptance

- `tests/test_v4_scene_worker.py` створює тестові SAFE, POE, DEM і manifest fixtures, потім запускає реальні child workers `scene_sbas` та `scene_ps`. Перевіряються preflight, queue completion, output contract, map/pixel open, JSON/HDF5/CSV parity, позитивні числові reference assertions та rejection після зміни geometry. Scene PS має standard і tiled параметри.
- Prepared SBAS і PS та SAFE SBAS і PS мають actual queue worker acceptance; PS standard/tiled гілки включені. Разом покрито шість product job kinds, а не лише prepared Fernandina приклад.
- Resume acceptance обмежений completed native SBAS product: повторне виконання повторно перевіряє HDF5 перед повторним використанням receipt; tampered product відхиляється.
- Actual prepared SBAS candidate/reference worker jobs створюють завершений background comparison report із `NUMERICAL_PASS`. Це лише чисельний synthetic comparator result; він не змінює `scientific_readiness=NOT_VALIDATED` і `scientific_acceptance=false`.
- Локальний Windows набір: **12 passed in 105.91s**. Використано `.venv312` (Python 3.12.16), `-p no:cacheprovider` та короткий temp path `C:\Users\Юрченко Микола\AppData\Local\Temp\v4-final-20261204`. Склад набору зафіксований у `.github/workflows/native-desktop-acceptance.yml`.
- Hosted workflow 47385543876 побудував portable ZIP/NSIS artifacts та пройшов V4 worker matrix для exact SHA. Acceptance перервався на повторному New-Item; локальний YAML fix використовує -Force. Targeted локальний rerun після виправлення UTC fixture дав 3 passed.
- Реальні non-holdout SAFE/POE/DEM та незалежні scientific priors у цьому проході не використовувалися. Повний repository root pytest не запускався.

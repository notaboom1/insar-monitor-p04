# Матриця підтримки та доказів — аудит ядра 2026-12-03

## Висновок

C01–C05 виправлено локально; додатково скориговано межу tiled-ICU gauge constraints і відтворено точний burst-0 unwrap на збережених partial IFG/coherence/mask. Реальний ESD лишається заблокованим неоднозначністю. Exact-input ICU тепер завершується, але результат має лише близько 29.5% валідних фазових пікселів і 1,679 окремих gauge-компонентів; незалежного unwrap reference немає. Це не приймання продукту.

- Науковий стан: **scientific_readiness=NOT_VALIDATED**, **scientific_acceptance=false**.
- Репозиторій: branch main, source HEAD 6f3c2f69b835657342238281b51cf07dd5f0c116; зміни 21 tracked file лишилися локальними, commit/push не робилися.
- Дані: holdout не використовувався; нових завантажень не було.
- Python 3.12, Windows, .venv312. Повний root pytest після змін не запускався. `tests/test_icu_tiled.py`: 13 passed. Спільний запуск `tests/test_icu.py tests/test_native_pipeline.py`: 59 passed, 1 failed, 15 subtests; єдине падіння — `PermissionError` під час створення HDF5 partial-файлу в ACL-limited temp runner.

## C01 — Перевірка result/tile contracts і component references

Додано сувору семантичну перевірку метаданих результату й тайлів, спільну валідацію, потокові перевірки HDF5 та узгодження datum/reference для компонентів; відповідні PS зміни віддзеркалено у vendored engine.

Перевірка: tests/test_native_pipeline.py — 41 passed; vendored PS engine suite — 311 passed, 6 skipped. Дані доводять регресійні контракти коду, але не точність зовнішнього processor.

## C02 — SBAS понад 256 епох

Прибрано застарілий hard cap 256 епох, залишено явні resource limits і потокову обробку. Інтеграційна регресія охоплює 300 епох / 597 IFG.

Перевірка: tests/test_native_sbas_export.py — 15 пройшли.

## C03 — Узгодження partial multilook cells

Останні неповні рядок/стовпець не потрапляють до результату, коли не можуть утворити повний заданий looks-block; grid і маски мають один footprint.

Перевірка: tests/test_ps_stack_adapter.py — 5 пройшли, включно з 7×9 та looks 3×7.

## C04 — Capability і provenance в reference gates

Reference-comparison і real-corpus gate тепер вимагають типізовані capability scopes та точну прив’язку evidence до run/provenance. Додано негативні й позитивні випадки.

Перевірка: tests/test_real_corpus_gate.py — 13 passed. Реальний independent comparison не запускався: pinned reference для цієї пари відсутній.

## C05 — PS temporal support preflight

Додано конфігурований мінімум temporal support, унікальність і порядок осі дат, rank перевірки та preflight SAFE/prepared-stack headers до повного читання sample planes.

Перевірка: tests/test_native_pipeline.py — 41 passed; це та сама suite, що наведена в C01, тож кількості не сумуються.

## Додаткові технічні перевірки

py_compile для змінених Python модулів і git diff --check пройшли. Повний root pytest не перезапускався. Windows ACL обмеження для звичайних pytest temp directories обходилося в цільових запусках через сумісний тимчасовий runner.

## Non-holdout real SLC pilot

Scope: S1A, IW SLC, ASCENDING relative orbit 88, IW1/VV, 2025-09-07 → 2025-09-19, два впорядковані bursts.

- Reference SAFE manifest SHA-256: d90e12382f32ea072759018307ceb633e5a8b5c506c9e44be99907832965ac1f; measurement TIFF: a3d934ea49b03ac45fbab12155da07dc7becef4aec4dfde37a85a1edfc74da97.
- Secondary SAFE manifest SHA-256: 4a4e3ce7116dbc9556801e94b0726374c538fe29fdc49cd98fa12adafde1acc3; measurement TIFF: 43d3c30bb3a8be997df72d9726e278ec83b536fba0f7dd3ce49c89a0c8fbbb44.
- POE 2025-09-07 SHA-256: a63d166323fc7cc7cb1eef4d8544f34faab55277cb2e445980cc98e937e6c640; POE 2025-09-19: 57458a8dfcb4a67455c18becbb989d16bf8e283a2938d5d575661cfc08e9f4c1.
- DEM: ellipsoidal H, raw source SHA-256 5d4730fa15d913d224781e2d0648753795b4f52abd0d2b4ed5be7768e745110f; used GeoTIFF SHA-256 82478f87ff0363c5d075e045359a40a6969401122717dce17a1279e61c8b619b, pixel-for-pixel equal to source DEM.
- Frozen full pre-run manifest SHA-256 414d0cd3cecd9258ffbbc96623592720db8810b0bb8122c03f4fc44dc82dbeca; pre-declared geometry-only manifest SHA-256 3286f219bfc851be37652784ab73ac6eeb0d63ec1b12f5d86cd02e539b1cceb9.

Bounded read_safe / read_burst reads covered both bursts and dates, 64 rows each at rows 700–763. Each center window had 1,304,768 valid pixels of 1,442,624 (90.444%) and all decoded complex samples were finite. The additional rows 0–63 windows in the JSON preserve the smaller edge support due to SAFE valid-sample masks. This confirms reader operation only.

### ESD attempt

Failed closed before producing pair products: ESD_AMBIGUITY, because measured sensitivities require max_abs_shift < 0.00921489473 px, against the frozen engine development default 0.1 px. The default was not changed after observing the run. The bound is a development setting, not a scientific threshold.

Окремий read-only sensitivity profile перевірив 57,769 збережених samples; 15,599 eligible, із них 15,593 мають |sensitivity| ≥ π/0.1 rad/px. Для eligible samples межа відсутності ambiguity має median 0.05075 px і minimum 0.0092149 px; |sensitivity| median 61.90 rad/px, p99 69.60, p99.9 87.98, максимум 340.93. Це пояснює масштаб спрацювання frozen 0.1 px guard, але не задає нову ESD межу. Bound не звужувався, samples не відкидалися.

### Geometry-only diagnostic

A separate pre-declared run used the same SAFE/POE/DEM and other frozen settings, with coregistration set to geometry because ESD had stopped. It completed burst-0 resampling and generated partial pair products, then failed during tiled ICU unwrap after about 14 min 40 s:

ICU_TILE_MIXED_GAUGE: Tiles 1 and 5 need different integer offsets for the same overlap component pair.

Partial burst-0 IFG shape is 1500×22541; 24,077,802 of 33,811,500 samples are marked valid. Looked products are 500×3220 (looks 3×7); 1,146,587 of 1,610,000 cells are valid and have finite coherence. Coherence range is 0.04810–0.99855, mean 0.38467. These values describe partial outputs from a FAILED run and were not independently cross-validated. Burst 1 was not processed; no unwrapped phase or component map was published.

Початковий guard відхилив mixed integer gauge в overlap. Нижче записано точний локальний cause analysis і повторний запуск після вузького виправлення області constraint. Початковий failed run та його partial arrays не змінювалися і не вважаються прийнятим output.

### Tiled-ICU constraint correction and exact-input replay

У збереженій pair-діагностиці component pair 106/23 мав 750 спільних samples: 749 вимагали offset 0, один — +1 cycle у глобальному пікселі (320,1800). Це перший рядок extent нового tile 5 (extent починається на row 320); його owner-core охоплює rows 384–499 і columns 896–1791. Outlier лежить у halo по обох координатах і не потрапляє до output core.

`icu_unwrap_tiled` тепер визначає constraints у перетині owner-core нового tile з extent попереднього tile; локальні індекси обох масивів залишаються відрахованими від повних extents. Змішані integer offsets у цій області й fractional residuals усе ще зупиняють публікацію. Тести також перевіряють owner-core corruption, ignored new-tile halo corruption, явні seam cuts і спільний результат для різних tile layouts.

Заморожений exact-input replay завершив усі 8 tiles без зміни порогів:

- 16 tile-pair diagnostics, 0 mixed component pairs; максимальний fractional residual 1.83e-7 rad.
- 428 прийнятих overlap constraints, 11 graph cycle checks; 14 component pairs мали недостатньо samples.
- 24 явно виключені seam pixels; максимальна помилка retained wrapped edge 7.79e-7 rad.
- 474,868 валідних фазових пікселів із 1,610,000 looked cells (29.5%), 1,679 gauge-компонентів і 8,072 унікальні residue cells. Phase finite-mask точно збігається з nonzero component mask; native+seam branch-cut map позначає 124,123 пікселі.
- Розмір компонента: median 28 px, p90 131 px, maximum 151,016 px; 1,453 із 1,679 компонентів мають ≤100 px. Це фрагментований результат і він не дає підстав переносити спільний displacement datum між усіма компонентами.

Це лише інженерне відтворення tiled engine на partial arrays із failed geometry-only run. Висока фрагментація компонентів і 29.5% phase coverage потребують пояснення/порівняння; completion не підтверджує правильність фази, ESD, геометрії, flattening або displacement. Незалежний pinned unwrap/reference для exact pair відсутній. Scientific acceptance лишається false.

Regression evidence: `work/audit-core-20261203/post-change/real-pair-pilot/icu-owned-core-replay-diagnostics.json`, `pre-run-icu-owned-core.json`, `icu-owned-core-run-manifest.json`, `replay_icu_owned_core.py`. Повний output з картами залишився в bounded `_codex_test_tmp/.../run-icu-owned-core/`.

Попередній full-scene ICU та tiled ICU з одним tile на тих самих масивах були біт-у-біт однакові за фазою, component labels і branch cuts. Це підтверджує залежність проблеми від розбиття на кілька tiles у тому самому engine; це не зовнішнє підтвердження фази.

Точковий tiled suite пройшов: **13 passed**. Додатковий спільний ICU/native-pipeline run завершився **59 passed, 1 failed, 15 subtests**; єдине падіння `test_actual_safe_stack_exports_every_burst_into_sbas` — Windows `PermissionError` під час створення `.inputs.partial-*/ifgramStack.h5.partial` у workspace temp directory. Окрема спроба повтору з direct short `--basetemp` зупинилася ще у fixture setup: pytest отримав `Access denied` під час `scandir` каталогу basetemp, тож тіло тесту повторно не виконалося. Потрібен сумісний temp/ACL профіль; інші 59 тестів пройшли.

## Evidence files

Small, hash-preserving run records are under work/audit-core-20261203/post-change/real-pair-pilot/:

- pre-run-esd.json, pre-run-geometry.json
- esd-run-summary.json, esd-engine-manifest.json
- pre-run-esd-sensitivity-profile.json, esd-sensitivity-profile.json,
  profile_esd_sensitivity.py
- geometry-run-summary.json, geometry-engine-manifest.json, geometry-events.ndjson
- real-pair-diagnostics.json, real-sample-read.json
- icu-owned-core-replay-diagnostics.json, pre-run-icu-owned-core.json,
  icu-owned-core-run-manifest.json, replay_icu_owned_core.py
- pytest-native-pipeline-acl-rerun.xml records the direct retry blocked at fixture setup.

Large partial numerical arrays remain in the bounded temporary run directory under _codex_test_tmp/insar-core-20261203/pilot-s1a-iw1-20250907-19/; they were not copied into the repository.

## Наступні кроки

1. З’ясувати ESD sensitivity/bound на цій парі через незалежний shift prior або pinned stage reference. До такого доказу не звужувати ESD bound після факту.
2. Отримати pinned незалежний unwrap/phase reference для exact pair; пояснити розподіл 1,679 gauge-компонентів, 29.5% coverage, 124,123 branch-cut pixels і seams. Engine completion без цього evidence не є прийманням.
3. Повторити один Windows native-pipeline тест із HDF5 PermissionError у сумісному temp/ACL профілі; direct `--basetemp` retry тут не пройшов fixture setup, тому не маскувати цей тест.
4. До нового production pair run заморозити exact manifest, стадії, masks, межі помилок і coverage; виконати `tools/compare_reference.py` та `tools/real_corpus_gate.py` на тому самому run-ID pair.
5. Окремо отримати real multi-date PS і SBAS/full-chain evidence для non-holdout corpus.
6. Лишати scientific readiness NOT_VALIDATED, доки немає незалежної приймальні й розв’язання неоднозначності абсолютного фазового datum.

# p04: поглиблене рев’ю коду і план завершення модулів

Дата: **1 листопада 2026 року**. Об’єкт: `insar-monitor-p04-main (1).zip`.
SHA256: `31e6d7ea814f4824425bd5084911878f508bec50f42ef94a70a7d870f00ac0d0`.

## 1. Висновок і межа відповідальності

Архітектуру не потрібно замінювати. Проблеми зосереджені у втрачених інваріантах між уже створеними шарами, неповному контракті виконання/артефактів, двох неоднаково захищених provider paths і незавершеній інтеграції science modules. Є конкретні відтворені дефекти, які треба закрити до нового великого запуску. Проте виправлення програмних дефектів не доводить однозначність циклів або фізичну відповідність SAR↔GNSS.

**Цей пакет не встановлює причину останнього дводенного ZEGV/CBW1 run.** Код та дані його позарепозиторної робочої копії не входять у цей ZIP, що прямо зазначено в `docs/GPT_PRO_REVIEW_SCOPE_UK.md`. Не прирівнювати p04 до іншого checkout. NOT_VALIDATED може означати коректний недостатній/негативний науковий висновок, а не аварію програми.

Це рев’ю всього переданого зрізу, не формальна верифікація кожного можливого шляху. Усі **328 файлів** інвентаризовано та перевірено за hashes; усі **185 Python-файлів** розібрано AST. Поглиблено прочитані робочі data/processing contracts, I/O, validators, чисельні primitives, provider adapters, native runners, діагностики та взаємодії UI. Стандартну suite виконано; окремі негативні шляхи відтворені. Не всі historical documents, third-party engine code або кожна test branch вручну доводилися рядок за рядком. Метод для кожного файла наведено в `REVIEW_COVERAGE.md`.

**Жодний із 328 оригінальних файлів не змінено.** Нові probes, reports і prompts лежать окремо. Важкий SAR, live provider access, Windows native execution, повний browser E2E та незалежну фізичну валідацію тут не запускали. Жодного mock processing не додано до програми.

## 2. Що реально виконано

| Перевірка | Результат | Межа доказу |
|---|---|---|
| Свіжий baseline suite | **581 passed, 5 failed, 5 skipped**, exit1 | Локальний Linux/Python3.13.5, не чиста установка |
| Повтор із coverage | Ті самі 581/5/5 | Package statement coverage, не branch coverage |
| Coverage | **4065/5075 = 80.10%** | Scripts не входять у знаменник `--cov=insar_monitor` |
| `processing/preprocessing.py` | **0/321 statements** | Стандартна suite не виконує цей module |
| `pair_review.py` | **0/147 statements** | Стандартна suite не виконує цей module |
| Нові Python negative probes | **17/17 описаних спостережень відтворено** | Частина є умовними ризиками/питаннями контракту, не17 доведених причин SAR failure |
| Новий JavaScript probe | **1/1 stale-state race відтворено** | Actual app.js у Node VM з test-only DOM, не real browser |
| Попередні probes | Повторно виконано 7 checks | Включають позитивний checksum-rejection control і чистий математичний приклад |
| Source integrity | **328/328 незмінні** | SHA256 порівняння original files |
| Wheel vs source | **10 different, 14 absent** | Пакування не є одним поточним snapshot |

П’ять failures: чотири через відсутній `asf_search`, один через старе очікування status SAFE. `requests` у цьому середовищі встановлений, тому результат відрізняється від Windows-прогону користувача. Skip-и:2 opt-in live ASF tests і3 Windows launcher tests. Вони не є успішними live/Windows перевірками. Деталі dependencies у `evidence/environment.json`, commands і traceback у `baseline.txt`/`coverage_run.txt`.

Нові probes використовують тільки явно синтетичні локальні bytes/SAFE/metadata, HTTPX MockTransport і власні короткі тестові процеси. Це нормальні software tests, але вони **не містять SAR-вимірювань**. Факт `reproduced=true` означає відтворення проблемної поведінки поточного коду, не passing scientific gate. Після виправлення відповідна поведінка має зникнути, а repository regression test має перевіряти правильний новий контракт.

## 3. Рівні висновків

**REPRODUCED**: фактично викликаний код проявив описану поведінку. **STATIC_VERIFIED**: висновок безпосередньо випливає з контрольного потоку/файлів, але відповідний native workflow не запускався. **STATIC_RISK/CONDITIONAL/CONTRACT_QUESTION**: умови ризику описані, реальний input або engine convention потребують підтвердження. **Gxx**: погоджений модуль відсутній чи не інтегрований, це не прихований physics bug.

P0 тут означає «закрити до допуску дорогого повного запуску/роботи з незмінними входами», не CVSS або твердження про remote exploit. P1 блокує відповідну capability; P2 впливає на керованість, продуктивність або інтерфейс. Optional CDSE не повинен блокувати ASF-only профіль, якщо вимкнений явно.

## 4. Реєстр

| ID | Пріоритет | Доказ | Пункт |
|---|---|---|---|
| D01 | P0 | REPRODUCED | CLI може перезаписати вхідний SAFE власним звітом |
| D02 | P0 | REPRODUCED_AND_STATIC | Execution-completed оголошується раніше за перевірку результатів |
| D03 | P1 | REPRODUCED | CLI порівняння parent-SLC повертає 0 навіть при розбіжностях |
| D04 | P0 | REPRODUCED | AOI coverage рахується за bursts, які вже відкинуті з плану |
| D05 | P0 | REPRODUCED | Preprocessing не зберігає інваріанти перевіреного стека |
| D06 | P1 | REPRODUCED | Preprocessing приймає довільний CRS і вироджену affine-сітку |
| D07 | P1 | REPRODUCED | Multi-burst admission довіряє problems=[] замість порога coverage |
| D08 | P1 | REPRODUCED | Code provenance не бачить змін вкладених модулів |
| D09 | P1 | STATIC_VERIFIED | Wheel і source мають різний код під однією версією |
| D10 | P1 | STATIC_VERIFIED | Виконувані залежності приховані в ignored work/ і exec-generated code |
| D11 | P1 | REPRODUCED | Timeout зупиняє parent, але залишає дочірній процес |
| D12 | P1 | STATIC_RISK | ESD читає спільні sidecar logs без однозначного run binding |
| D13 | P1 | REPRODUCED | Невдалий local asset import залишає непоновлюваний cache entry |
| D14 | P1 | REPRODUCED | CDSE metadata перетворює некоректні числа й приймає непослідовні дати |
| D15 | P1 | REPRODUCED | CDSE не виконує заявлені межі тіла відповіді й deadline |
| D16 | P1 | REPRODUCED | CDSE може перезаписати файл, який з’явився під час download |
| D17 | P2 | REPRODUCED | ASF max_requests і request_count не враховують retries |
| D18 | P1 | REPRODUCED | Метрика circular phase error використовує арифметичне середнє |
| D19 | P2 | REPRODUCED_CONTRACT_QUESTION | Deburst mapping виключає останній stored row |
| D20 | P1 | REPRODUCED_CONDITIONAL | Zero-Doppler guess може залежати від часового поясу машини |
| D21 | P1 | REPRODUCED | Runtime наукові перевірки написані через assert |
| D22 | P1 | REPRODUCED | Parent sample comparator не вимагає комплексного SLC layout |
| D23 | P2 | EXECUTED_TEST_FAILURE | Оголошені dependencies і тестовий статус не узгоджені з кодом |
| D24 | P1 | MEASURED_GAP | Два критичні runtime модулі не охоплені стандартною suite |
| D25 | P2 | STATIC_RESOURCE_RISK | Малі обмежені масиви все ще дозволяють надто дорогий brute-force search |
| D26 | P2 | STATIC_PLATFORM_RISK | PowerShell wrapper змінює cwd після перевірки відносних input paths |
| D27 | P2 | STATIC_VERIFIED | Зведення містить hardcoded test count без зв’язку з новим запуском |
| D28 | P2 | REPRODUCED_TEST_DOM | Асинхронний UI не прив’язує subset response до поточного search |
| G01 | GATE | UNIMPLEMENTED_OR_UNINTEGRATED | Немає інтегрованого durable execution/checkpoint layer |
| G02 | GATE | UNIMPLEMENTED_OR_UNINTEGRATED | Science ledger не є виконуваним quality evaluator |
| G03 | GATE | UNIMPLEMENTED_OR_UNINTEGRATED | Core processor adapters і PS/SBAS workflows не завершені |
| G04 | GATE | UNIMPLEMENTED_OR_UNINTEGRATED | Не інтегровані GNSS controls, datum, collocation і reference validation |
| G05 | GATE | UNIMPLEMENTED_OR_UNINTEGRATED | Повний application profile не має погоджених persistence/publication layers |
| G06 | GATE | UNIMPLEMENTED_OR_UNINTEGRATED | AUTO, production map UI та forecasting - окремі необов’язкові гілки |

## 5. Детальні findings

### D01. CLI може перезаписати вхідний SAFE власним звітом

**P0 · REPRODUCED**

**Де:** `src/insar_monitor/cli.py:284-300`; `src/insar_monitor/cli.py:347-400`; `src/insar_monitor/provenance.py:18-28`.

**Доказ:** `R15_CLI_OVERWRITES_INPUT`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Викликано справжній CLI validate-safe на синтетичному SAFE, з --output, що вказує на його manifest.safe. Валідація завершується, потім загальний atomic_json замінює XML JSON-звітом. Захист alias є в окремій raster-команді, але не є загальним правилом.

**Можливий наслідок.** Пошкодження первинних даних або доказів перевірки. Атомарність запису не означає безпечність вибору адресата. Це відбувається за помилково вибраного шляху output, а не при кожному звичайному запуску.

**Мінімальне виправлення / завершення.** Перед будь-яким записом побудувати read-set і write-set. Відхиляти output, що збігається з input/manifest/receipt або лежить усередині незмінного SAFE чи source snapshot; врахувати resolve, symlinks/junctions і case semantics ОС. Нові evidence-файли створювати без перезапису. Не міняти глобально atomic_json на write-once: службові checkpoint updates потребують окремого контракту.

**Необхідний regression proof.** validate-safe output=manifest.safe; output=input JSON; aliases через relative/symlink/case; existing report; повторний легітимний checkpoint update. До й після негативного тесту hashes усіх входів однакові.


### D02. Execution-completed оголошується раніше за перевірку результатів

**P0 · REPRODUCED_AND_STATIC**

**Де:** `scripts/run_same_platform_geometric_phase.py:60-76`; `scripts/run_calern_three_burst_esd_control.py:69-82`; `scripts/continue_same_platform_snap_control.py:29-44`.

**Доказ:** `previous_findings_rechecked:zero_exit_missing_outputs`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Справжній geometric runner після підміни тільки зовнішнього engine boundary на exit 0 повертає COMPLETED із порожнім output_sha256. У кількох runners статус успіху записується до читання/хешування продуктів; наступний exception його не скидає.

**Можливий наслідок.** Відсутній, неповний або старий результат може стати вхідним для наступного етапу. NOT_VALIDATED зберігається, але execution-status уже недостовірний.

**Мінімальне виправлення / завершення.** У погодженому execution/artifacts шарі спочатку перевіряти обов’язковий artifact contract, тільки тоді атомарно завершувати stage. Будь-яка помилка постобробки дає FAILED і ненульовий exit. Success receipt пов’язати з exact input/stage key, не тільки glob файлів.

**Необхідний regression proof.** exit0/no outputs; zero-length/stale/partial DIMAP; wrong raster bands; exception after provisional report; restart after publish-before-receipt crash; позитивний обмежений engine run.

**Межа висновку.** Не всі runners мають цей дефект: run_same_platform_snap_control.py явно встановлює FAILED. Уніфікація має зберегти правильну поведінку, а не переписати все.


### D03. CLI порівняння parent-SLC повертає 0 навіть при розбіжностях

**P1 · REPRODUCED**

**Де:** `scripts/compare_parent_slc_bursts.py:1002-1048`; `scripts/check_bounded_xml_resume.py:77-102`; `scripts/p11_metadata_preflight_20261012.py:143-162`.

**Доказ:** `R10_PARENT_MISMATCH_EXIT_ZERO`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** main() compare_parent_slc_bursts безумовно повертає 0 після запису report. На контрольному результаті з одним mismatched sample повернувся 0. Деякі інші report-скрипти аналогічно повертають 0 для PARTIAL/INCOMPLETE.

**Можливий наслідок.** Оркестратор, що трактує exit 0 як проходження порівняння, продовжить pipeline після негативного результату. У report інформація про mismatch є; вона не прихована.

**Мінімальне виправлення / завершення.** Відокремити успішне створення звіту від проходження перевірки. Для verification CLI задокументувати ненульові коди FAIL/BLOCKED/INCONCLUSIVE або повертати структурований decision, який execution зобов’язаний прочитати. Самого process exit недостатньо за будь-якого варіанта.

**Необхідний regression proof.** zero mismatches; один mismatch; unsupported TIFF; incomplete evidence; explicit report-only mode не може задовольнити gate.

**Межа висновку.** Це підтверджена неоднозначність machine contract, не доказ, що сам JSON помилково показує sample equality.


### D04. AOI coverage рахується за bursts, які вже відкинуті з плану

**P0 · REPRODUCED**

**Де:** `src/insar_monitor/subset.py:38-87`; `src/insar_monitor/planning.py:1-82`.

**Доказ:** `R12_DISCARDED_BURST_COVERAGE`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** build_burst_plan дедуплікує альтернативні продукти, але by_epoch і footprint union у prepare_subset беруть первісний products. На трьох синтетичних epochs OLD покриває весь AOI, NEW половину; у виконуваний план вибрано NEW, а coverage усіх epochs дорівнює 1.0. План має PREPARED_METADATA_ONLY.

**Можливий наслідок.** Підготовка може дозволити завантаження/обробку стека, чий фактично вибраний набір не покриває заявлений AOI. Parent/contiguity checks теж використовують ширший набір, ніж granule_ids плану.

**Мінімальне виправлення / завершення.** Після детермінованого вибору створити один канонічний accepted product set. Coverage, parent SLC binding, contiguity, size accounting і acquisition membership рахувати тільки з нього. Зберегти rejected versions з причинами, не використовувати їхню геометрію для доповнення accepted coverage.

**Необхідний regression proof.** OLD full/NEW half; reverse ordering; різні processing dates; discarded parent SLC; duplicate fullBurstID; selected union незалежно перераховується і збігається зі звітом.


### D05. Preprocessing не зберігає інваріанти перевіреного стека

**P0 · REPRODUCED**

**Де:** `src/insar_monitor/processing/preprocessing.py:62-91`; `src/insar_monitor/processing/preprocessing.py:231-262`; `src/insar_monitor/processing/preprocessing.py:357-372`.

**Доказ:** `previous_findings_rechecked:mixed_swath_polarization_and_burst_layout`, `previous_findings_rechecked:no_annotation_or_manifest`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** prepare_inputs приймає IW2/VV і IW1/HH з різними layouts. Acquisition schema не має direction/relative orbit/binding до validated plan. Два набори лише SLC_BURST bytes без annotation/manifest також отримали INPUTS_VERIFIED.

**Можливий наслідок.** Новий preprocessing boundary може обійти сумісність, яку раніше перевірив catalogue planner. Хеш довільних bytes підтверджує тільки їх тотожність, не готовність SAR input.

**Мінімальне виправлення / завершення.** Обов’язкові plan_id/hash, accepted acquisition IDs, direction/relative orbit/polarization/swath/layout та SAFE receipts. Повторна перевірка при вході до engine. Multi-platform support задає явна processor policy; не вводити безпідставне правило one satellite only.

**Необхідний regression proof.** mixed orbit/direction/pol/swath/layout; missing primary annotation; stale SAFE receipt; plan swap; допустимий multi-platform case; невідома сумісність дає BLOCKED.

**Межа висновку.** У цьому архіві не знайдено інтеграції prepare_inputs у штатний SAR runner. Це дефект готовності модуля, не встановлена причина відсутнього ZEGV run.


### D06. Preprocessing приймає довільний CRS і вироджену affine-сітку

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/processing/preprocessing.py:119-132`; `src/insar_monitor/raster_support.py:24-38`.

**Доказ:** `previous_findings_rechecked:singular_grid`, `previous_findings_rechecked:invalid_crs`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** crs=THIS_IS_NOT_A_CRS і geotransform=[0,0,0,0,0,0] пройшли до INPUTS_VERIFIED. Контроль checksum mismatch при цьому правильно відхиляється.

**Можливий наслідок.** DEM/маски можуть бути семантично непридатними для геометрії попри коректний SHA256. Перевірка лише непорожнього CRS не є геопросторовою валідацією.

**Мінімальне виправлення / завершення.** Використати вже наявні правила raster_support: розбір CRS, finite coefficients, невироджена affine, dimensions/bounds. Узгодити declared grid із фактичними headers DEM/masks. Height datum і фактична geoid conversion лишаються окремими gates.

**Необхідний regression proof.** invalid CRS; singular/nearly singular affine за документованою tolerance; rotated valid grid; mismatched mask/DEM; NoData і units; прочитані headers суперечать JSON.


### D07. Multi-burst admission довіряє problems=[] замість порога coverage

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/multiburst.py:143-154`; `src/insar_monitor/multiburst.py:198-210`.

**Доказ:** `R09_ZERO_COVERAGE_ACCEPTED`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** План із коректно перерахованим local hash, coverage 0/0 і problems=[] приймається як MULTIBURST_REQUEST_PREPARED_NOT_EXECUTED. Перевіряється лише інтервал [0,1], не min_coverage_fraction.

**Можливий наслідок.** Неправильно сформований або вручну відредагований plan проходить downstream boundary. Hash підтверджує локальну цілісність, не істинність геометричного висновку.

**Мінімальне виправлення / завершення.** Повторно перевірити coverage policy і selected-product geometry; binding policy version до plan. Поріг не копіювати константою, а читати з перевіреної конфігурації. Не називати recomputable hash підписом провайдера.

**Необхідний regression proof.** coverage=0 при threshold=.99; missing/NaN policy; forged problems=[]; mutated selected product; threshold boundary; допустимий частковий AOI тільки за явним іншим scope.


### D08. Code provenance не бачить змін вкладених модулів

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/provenance.py:31-33`.

**Доказ:** `R01_NESTED_CODE_HASH`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** code_hash використовує glob("*.py") лише в корені package. Зміна processing/isce2.py у тестовій копії залишила hash незмінним. Providers, geodesy, workers і scripts не охоплені.

**Можливий наслідок.** Однаковий provenance code hash може означати різний виконуваний код. Надійне інвалідовування майбутніх compute checkpoints на цій основі неможливе.

**Мінімальне виправлення / завершення.** Версійований source snapshot identity: відсортовані relative paths і bytes потрібного code/config/resources дерева, commit і dirty diff, package build, engine digest. Явно описати exclusions. Stage key залежить від усіх його семантичних inputs, а не timestamp.

**Необхідний regression proof.** Зміна nested module/script/resource/config змінює identity; перестановка обходу не змінює; cache/report outputs не входять рекурсивно в code hash; installed wheel містить ту саму реалізацію.


### D09. Wheel і source мають різний код під однією версією

**P1 · STATIC_VERIFIED**

**Де:** `pyproject.toml:1-36`; `src/insar_monitor/controlled_pair.py:20-36`; `README.md:304-320`.

**Доказ:** `wheel_source_comparison.json`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Свіже побайтове порівняння: 10 package files відрізняються, 14 файлів source відсутні у wheel 0.3.0. controlled_pair шукає helper через parents[2]/scripts, який не є packaged resource.

**Можливий наслідок.** Установка wheel і editable checkout можуть давати різні результати. Installed workflow залежить від структури репозиторію.

**Мінімальне виправлення / завершення.** Зберегти один canonical checkout, узгодити build identity; rebuild або вилучити застарілий wheel з активної поставки. Перенести helper до installable entry point/resource чи перевірюваного explicit path. Smoke test поза checkout без PYTHONPATH.

**Необхідний regression proof.** build/install clean wheel; imports і helper discovery поза source; compare source/package manifest; version+source digest+module.__file__ у run evidence.

**Межа висновку.** README позначає wheel як старий handoff. Це не доказ, що останній run використовував старий пакет.


### D10. Виконувані залежності приховані в ignored work/ і exec-generated code

**P1 · STATIC_VERIFIED**

**Де:** `scripts/check_calern_provider_deramp.py:1-12`; `scripts/check_common_ground_radar_mapping.py:1-32`; `scripts/run_official_orbit_geometry_diagnostic.py:1-44`; `scripts/verify_controlled_pair_offline.py:1-54`; `.gitignore:24-34`.

**Доказ:** `static_python_inventory.json`, `external_code_references.json`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Крім двох відсутніх import helpers, є читання й exec префіксів .py з work/, відрізаних за текстовими маркерами. Деякі скрипти виконують file I/O/перетворення на module import, а не тільки у main.

**Можливий наслідок.** Чиста Git-копія не відтворює діагностику. Syntax compilation не знаходить dynamic dependencies. Масове імпортування scripts або їх --help може мати побічні ефекти.

**Мінімальне виправлення / завершення.** Відокремити executable helper code від data, перенести доступний код у tracked modules без зміни алгоритму. Недоступні helpers не вигадувати: оголосити BLOCKED до отримання саме їхніх bytes. Забрати exec-by-text-marker, захистити entry points main guard, CLI/config для paths.

**Необхідний regression proof.** AST dependency inventory; subprocess --help тільки для side-effect-free entry points; no filesystem/network/processing on import; fresh checkout без work/; explicit missing-input error замість ModuleNotFoundError.


### D11. Timeout зупиняє parent, але залишає дочірній процес

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/multiburst_runner.py:61-98`; `scripts/run_calern_three_burst_esd_control.py:16-30`.

**Доказ:** `R13_DESCENDANT_PROCESS_SURVIVES`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** На POSIX у тесті створено власну process group: parent породжує child, _stop(parent) завершує тільки parent, child лишається живим. Тест сам прибирає цю групу у finally.

**Можливий наслідок.** Після таймауту Java/WSL/native descendants можуть продовжувати споживати RAM/CPU або писати output. Повторний запуск накладається на незавершений старий.

**Мінімальне виправлення / завершення.** У execution supervisor керувати process tree: POSIX session/group, Windows Job Object або контейнерна межа. TERM/grace/KILL, очікування всіх descendants і перевірка release. Не вбивати чужі процеси за ім’ям/портом.

**Необхідний regression proof.** child/grandchild; ignore TERM; timeout/cancel; parent exit first; Windows окремо; жодних writes після terminal receipt. Preserve bounded stdout/stderr замість DEVNULL.

**Межа висновку.** Реальний Windows/SNAP run не виконувався. Доведено POSIX helper behavior, Windows-гілка потребує свого acceptance test.


### D12. ESD читає спільні sidecar logs без однозначного run binding

**P1 · STATIC_RISK**

**Де:** `scripts/run_calern_three_burst_esd_control.py:14-30`; `scripts/run_calern_three_burst_esd_control.py:69-81`; `src/insar_monitor/multiburst_runner.py:72-98`.

**Доказ:** `SOURCE_EXCERPTS.md`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Runner використовує спільний HOME/.snap/var/log/IW1_*_shifts.json. У цьому шляху немає перевірки свіжості перед копіюванням. Інші direct-ESD scripts перевіряють mtime, але паралельні однакові pairs усе одно потребують run binding. Native worker stdout/stderr у multiburst runner відкидаються.

**Можливий наслідок.** Можливе приєднання старих shifts до нового graph/inputs або втрата причини помилки. Тотожність pair names не доводить тотожність experiment.

**Мінімальне виправлення / завершення.** Per-run writable home/sidecars, immutable shared read-only caches, graph/input/engine hashes у receipt. Перевіряти required sidecars після завершення, не лише час файла. Зберігати redacted bounded native logs.

**Необхідний regression proof.** pre-existing same-pair shifts; two simultaneous runs; no fresh sidecar; changed graph with same product names; failed native process. Не чистити глобальний SNAP HOME інших задач.

**Межа висновку.** Stale-file contamination останнього run не доведена: його HOME і sidecars у ZIP відсутні.


### D13. Невдалий local asset import залишає непоновлюваний cache entry

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/burst_assets.py:36-74`.

**Доказ:** `R04_POISONED_LOCAL_IMPORT`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Невалідний XML створює cache root/import.part й відхиляється. Повторний виклик із правильним XML бачить root.exists(), переходить у offline fetch і відмовляє через incomplete cache. Ремонт тим самим API неможливий.

**Можливий наслідок.** Один зірваний import блокує правильний retry. Можливі ручні видалення кешу й зайві повторні завантаження.

**Мінімальне виправлення / завершення.** Per-key lock до перевірки стану, власний staging, publish після validation+receipt; explicit states incomplete/corrupt/complete. Дозволити контрольоване відновлення/карантин лише своїх неповних entries, не мовчки знищувати вхідні файли.

**Необхідний regression proof.** invalid then valid import; quota/deadline interruption; concurrent importer/fetcher; crash between rename and receipt; source changed during copy; complete cache reuse.


### D14. CDSE metadata перетворює некоректні числа й приймає непослідовні дати

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/providers/cdse.py:136-193`.

**Доказ:** `R06_CDSE_INVALID_METADATA`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** BurstId=-3.7 перетворюється на -3, relative orbit=999.8 на 999; timezone-naive start після end приймається. from_record перевіряє enum-и, але не ці інваріанти.

**Можливий наслідок.** Неправильна ідентичність/час можуть потрапити в diagnostics або окремий provider workflow. Це не доказ отримання таких значень від реального CDSE.

**Мінімальне виправлення / завершення.** Strict integer validation без truncation і bool-as-int, допустимі bounds, start<end, explicit UTC. При неповній provider metadata статус unresolved/BLOCKED; не вираховувати відсутній orbit навмання. Узгодити з загальною Scene моделлю.

**Необхідний regression proof.** fractional/negative/out-of-range IDs; naive timestamps; inverted times; valid provider formats; unsupported mode; поля null не прирівнювати до підтвердженого значення.


### D15. CDSE не виконує заявлені межі тіла відповіді й deadline

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/providers/cdse.py:236-252`; `src/insar_monitor/providers/cdse.py:258-303`; `src/insar_monitor/providers/cdse.py:378-410`; `src/insar_monitor/providers/cdse.py:469-563`.

**Доказ:** `R07_CDSE_EAGER_RESPONSE`, `R08_CDSE_DEADLINE`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** JSON max_bytes перевіряється після eager client.get() і читання response.content. При ліміті 1024B тестова відповідь 131072B прочитана вся до відмови. Download із deadline=.001s завершився успіхом після ~.03s затримки; deadline не використовується як end-to-end budget.

**Можливий наслідок.** На великих/повільних відповідях споживання RAM/мережі/часу перевищує policy. Request socket timeout не є загальним deadline. Disk reserve також треба застосувати в цьому provider path.

**Мінімальне виправлення / завершення.** Спільний перевірений streaming budget/deadline contract без перенесення ASF endpoint assumptions у CDSE. Облік усіх HTTP attempts/auth/redirect/body bytes, перевірка remaining до request і під час chunks, disk preflight, bounded JSON/token bodies.

**Необхідний regression proof.** chunked no-length; oversized body; slow chunks; repeated redirects/polls; global deadline; aggregate paired download budget; disk exhaustion. Наявність CDSE не робить його обов’язковим для ASF-only run.


### D16. CDSE може перезаписати файл, який з’явився під час download

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/providers/cdse.py:469-483`; `src/insar_monitor/providers/cdse.py:527-563`.

**Доказ:** `R16_CDSE_PUBLISH_OVERWRITES`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Перед request перевіряється output.exists(), але потім POSIX rename замінює файл, який інший writer створив під час transfer. Сценарій відтворено. На старті також безумовно видаляється output.part.

**Можливий наслідок.** Race на однаковому output може знищити чужий результат/partial. Поточний коментар про відмову перезаписувати не відповідає POSIX поведінці.

**Мінімальне виправлення / завершення.** Per-output lock, унікальний owned partial, атомарне no-clobber publish та перевірений receipt. Переіснуючий partial не видаляти без ownership/recovery policy. Не вважати попередню exists() достатнім захистом.

**Необхідний regression proof.** concurrent creation during request; two writers; stale partial not owned by run; failed transfer; POSIX/Windows platform tests; unchanged bytes existing destination після відмови.


### D17. ASF max_requests і request_count не враховують retries

**P2 · REPRODUCED**

**Де:** `src/insar_monitor/http_source.py:41-88`; `src/insar_monitor/http_source.py:98-128`.

**Доказ:** `R05_ASF_RETRY_REQUEST_BUDGET`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** max_requests=1, retries=2 і відповіді 503/503/200 дали три фактичні HTTP attempts та request_count=1. Лічильник збільшується лише після успішного _get на temporal window.

**Можливий наслідок.** Admission і telemetry недооцінюють навантаження/кількість запитів. Retry/deadline загалом обмежені іншими settings, тому це не нескінченний цикл.

**Мінімальне виправлення / завершення.** Ввести єдиний attempt counter на transport boundary, який інкрементується перед кожною відправкою; окремо logical window/page count. Exhaustion має позначати incomplete/failed, а не complete empty result.

**Необхідний regression proof.** 429/503/timeout; counter на failed final attempt; subdivision+retries; max_requests=1; no more attempts after cap.


### D18. Метрика circular phase error використовує арифметичне середнє

**P1 · REPRODUCED**

**Де:** `src/insar_monitor/phase_diagnostics.py:32-74`.

**Доказ:** `R02_CIRCULAR_MEAN`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Для wrapped errors +179° і -179° поле circular_phase_error_rad.mean_signed дорівнює 0, хоча circular mean має напрям біля ±π. Використано np.mean(error).

**Можливий наслідок.** Зведення near-zero mean може ввести в оману під час аналізу знаку/кон’югації. RMS у тому самому результаті правильно великий, близько 3.124 rad, тому це не доведений універсальний auto-PASS.

**Мінімальне виправлення / завершення.** Уточнити контракт: arithmetic mean wrapped residual підписати саме так, а circular mean обчислювати через unit phasors; повертати resultant length і undefined/INCONCLUSIVE для низької концентрації. Не змінювати sign/conjugation сирих даних лише за цією метрикою.

**Необхідний regression proof.** ±179°, невеликі ±1°, uniform phases, antipodal phases, wrapped boundary, known conjugate/reversed temporal order; test назв і одиниць звіту.


### D19. Deburst mapping виключає останній stored row

**P2 · REPRODUCED_CONTRACT_QUESTION**

**Де:** `src/insar_monitor/deburst_diagnostics.py:6-42`.

**Доказ:** `R03_DEBURST_TERMINAL_ROW`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Для start=0, nlines=10, dt=1 рядок з часом9 не має candidate, тоді як rows0 і8 мають. End визначається як (nlines-1)*dt, а membership використовує <end.

**Можливий наслідок.** Можлива помилка inclusive/exclusive domain і border support. Якщо intended processor contract навмисно відкидає terminal row, це повинно бути описане, а не вважатися невідомою втратою даних.

**Мінімальне виправлення / завершення.** Спершу узгодити time domain за фактичним native annotation/deburst output. Відокремити index-validity, physical overlap та half-open intervals. Не замінювати < на <= без перевірки дублювання seam.

**Необхідний regression proof.** first/last sample; exact endpoint; ±epsilon; noninteger timing offset; overlap seam duplicate candidates; реальний невеликий native case.

**Межа висновку.** Це відтворений крайовий сценарій і питання контракту, не доказ помилки SNAP або конкретного ROI.


### D20. Zero-Doppler guess може залежати від часового поясу машини

**P1 · REPRODUCED_CONDITIONAL**

**Де:** `scripts/check_calern_phase_reference_budget.py:17-23`; `scripts/check_calern_height_geometry.py:32-39`.

**Доказ:** `R17_NAIVE_ORBIT_GUESS`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** datetime.fromisoformat(guess).timestamp() для naive guess дає різницю 10800s між UTC і Europe/Kyiv на літній даті. Відтворено саме цей вираз. Вихідний helper зі SCENES не входить до ZIP.

**Можливий наслідок.** За naive input початкова оцінка orbit interpolation/zero-Doppler буде залежати від TZ. Якщо input уже містить offset, цей ризик не реалізується.

**Мінімальне виправлення / завершення.** Контракт aware UTC для SAR/orbit/GNSS times. Відхиляти naive строки або конвертувати їх тільки за явно задокументованою source convention. UTC, GPS/TAI і leap offsets не змішувати.

**Необхідний regression proof.** TZ=UTC/Europe-Kyiv/DST однакові aware instants; naive input відхилено; SAR UTC vs GNSS stated timescale; no hardcoded 18s correction без provenance.

**Межа висновку.** Невідомо, чи реальні відсутні SCENES мають naive timestamps. Не оголошувати часову помилку останнього запуску встановленою.


### D21. Runtime наукові перевірки написані через assert

**P1 · REPRODUCED**

**Де:** `scripts/check_calern_troposphere.py:1-30`; `scripts/check_calern_gnss_reference.py:1-33`; `scripts/check_calern_phase_reference_budget.py:1-30`.

**Доказ:** `R14_ASSERT_GUARDS_OPTIMIZED`, `static_python_inventory.json`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** У source/scripts поза tests є 143 assert; не всі небезпечні. Для реального troposphere.parse зі штучними 288 records неправильної станції звичайна компіляція дає AssertionError, optimize=1 приймає всі288.

**Можливий наслідок.** Scientific/data guards зникають під python -O/PYTHONOPTIMIZE. Режим запуску тоді змінює допустимі входи без зміни даних.

**Мінімальне виправлення / завершення.** Зовнішні inputs, hashes, units, station identity, masks, dimensional compatibility перевіряти explicit if/typed exception/reason code. Assert залишити для внутрішніх недосяжних інваріантів і tests.

**Необхідний regression proof.** Однакове відхилення bad station/hash/NoData під normal і optimized interpreter; не виконувати SAR для тесту; report FAILED із reason code.


### D22. Parent sample comparator не вимагає комплексного SLC layout

**P1 · REPRODUCED**

**Де:** `scripts/compare_parent_slc_bursts.py:502-555`; `scripts/compare_parent_slc_bursts.py:900-964`.

**Доказ:** `R11_PARENT_REAL_RASTER_LAYOUT`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** validate_raster_layout приймає float32, один real sample/pixel,32 bits. Подальша тотожність dtype двох джерел не доводить, що вони є I/Q. Основний safe_validation має сильніші перевірки.

**Можливий наслідок.** Рівність двох detected/real rasters може бути представлена як перевірка SLC sample preservation без необхідної передумови. Сам comparator побайтову/чисельну рівність рахує, але scope proof слабкий.

**Мінімальне виправлення / завершення.** Вимагати підтримуваний complex TIFF SampleFormat/IQ representation, bands/stride/endianness і semantic binding до validated SAFE/parent. Не дублювати несумісний permissive parser; перевикористати вже перевірений контракт.

**Необхідний regression proof.** real float32 rejected; supported CInt16/IQ accepted; swapped I/Q; conjugation; endian; padding/strip boundaries; array equality не підвищує scientific_readiness.


### D23. Оголошені dependencies і тестовий статус не узгоджені з кодом

**P2 · EXECUTED_TEST_FAILURE**

**Де:** `pyproject.toml:1-36`; `tests/test_safe_validation_m02.py:320-335`; `.github/workflows/p04-validation.yml:1-62`.

**Доказ:** `baseline.txt`, `baseline.xml`, `environment.json`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Свіжий baseline:581 passed,5 failed,5 skipped. Чотири падіння від missing asf_search; одне від очікування SAFE_VALIDATED замість SINGLE_BURST_SAFE_STRUCTURALLY_VALIDATED. requests тут встановлено, тому Windows результат користувача інший.

**Можливий наслідок.** Локальна/CI suite не є зеленою в описаному наборі deps. Відсутня залежність не є scientific failure і не має маскуватись зміною наукового gate.

**Мінімальне виправлення / завершення.** Явні diagnostics/test extras для потрібних scripts, окремі engine environments. Уточнити SAFE status test без втрати NOT_VALIDATED. Відтворити clean Python3.12/3.13 або задокументувати фактично підтримувану матрицю. Не масово додавати все до API runtime.

**Необхідний regression proof.** clean install supported extras; workspace pytest і installed wheel smoke; required tests не importorskip через забуту dependency; усі skips з machine-readable reason.


### D24. Два критичні runtime модулі не охоплені стандартною suite

**P1 · MEASURED_GAP**

**Де:** `src/insar_monitor/processing/preprocessing.py:1-40`; `src/insar_monitor/pair_review.py:1-45`.

**Доказ:** `coverage.json`, `coverage_run.txt`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Свіже package statement coverage:4065/5075=80.10%. preprocessing:0/321; pair_review:0/147. Попередні великі test counts не означають, що ці межі перевірялися. Scripts не входять у знаменник --cov=insar_monitor.

**Можливий наслідок.** Контракти, через які мають проходити science inputs/diagnostics, можуть змінюватися без жодного failing regression test. Загальний % не є science accuracy.

**Мінімальне виправлення / завершення.** Пріоритезувати boundary/negative/integration tests і requirement-to-test map. Ввести module readiness evidence з actual test IDs, не довільний поріг загального coverage. Окремо перевірити supported script CLI paths.

**Необхідний regression proof.** D05/D06 негативні кейси; pair_review schema/GNSS selection rejection/unit-cycle consistency; no accepted_los on ambiguous report; tests + source identity у readiness receipt.


### D25. Малі обмежені масиви все ще дозволяють надто дорогий brute-force search

**P2 · STATIC_RESOURCE_RISK**

**Де:** `src/insar_monitor/amplitude_diagnostics.py:16-49`.

**Доказ:** `static_python_inventory.json`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** 255×255 template і511×511 search проходять caps. Перебирається257²=66049 windows, кожне з65025 elements:4294836225 element-visits для одного проходу, до додаткових finite/norm/correlation операцій.

**Можливий наслідок.** Фіксований cap RAM не гарантує cap CPU/time, особливо при повторенні на багатьох targets/epochs. Це математична оцінка складності, не виміряна причина дводенного run.

**Мінімальне виправлення / завершення.** Оцінювати work budget=(H-h+1)(W-w+1)hw, мати cancellation/deadline. Спершу benchmark bounded cases і профіль фактичного run; оптимізація/FFT або інший погоджений еквівалент лише з parity tests, без зміни metric.

**Необхідний regression proof.** Worst allowed dimensions відхиляються/явно дозволяються resource policy; small exact parity; bounded cancellation; telemetry elapsed/peak RSS; no giant benchmark у звичайній suite.


### D26. PowerShell wrapper змінює cwd після перевірки відносних input paths

**P2 · STATIC_PLATFORM_RISK**

**Де:** `scripts/validate_multiburst_pair_windows.ps1:24-55`.

**Доказ:** `SOURCE_EXCERPTS.md`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** ReferenceSafe/SecondarySafe/Plan перевіряються через Test-Path у поточному cwd, потім Push-Location(projectRoot) і ті самі невирішені строки передаються Python.

**Можливий наслідок.** Запуск wrapper з іншого каталогу може знаходити inputs під час preflight, але передавати не ті адреси процесору після зміни cwd.

**Мінімальне виправлення / завершення.** Resolve-Path усіх inputs один раз до Push-Location, зберегти canonical paths; output теж визначити однозначно. Не покладатися на caller cwd або hardcoded workstation roots.

**Необхідний regression proof.** Windows: paths relative to different cwd, spaces, Cyrillic, UNC; invocation з project root; відсутній input відхиляється до запуску.

**Межа висновку.** PowerShell у цьому середовищі не запускався. Це статично встановлений path-resolution ризик, не фактичний Windows reproduction.


### D27. Зведення містить hardcoded test count без зв’язку з новим запуском

**P2 · STATIC_VERIFIED**

**Де:** `scripts/summarize_amplitude_correspondence.py:28-37`.

**Доказ:** `SOURCE_EXCERPTS.md`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Summary вписує tests:{passed:31} буквально. Скрипт читає старі локальні reports і не виконує ці31tests та не посилається на immutable test-run receipt.

**Можливий наслідок.** Число може виглядати як свіжа перевірка нового коду. Це та сама пастка, від якої попереджає review scope; scientific_readiness при цьому лишається NOT_VALIDATED.

**Мінімальне виправлення / завершення.** Tests evidence має бути imported історичним записом із source/test/environment hash і часом або фактичним новим run. Позначати HISTORICAL_EVIDENCE; не підставляти counts у fresh summary без binding.

**Необхідний regression proof.** Changed source робить старий proof stale; відсутній test receipt дає unknown, не31; історичні reports зберігаються без редагування.


### D28. Асинхронний UI не прив’язує subset response до поточного search

**P2 · REPRODUCED_TEST_DOM**

**Де:** `src/insar_monitor/web/app.js:1-74`.

**Доказ:** `ui_race.json`, `reproduce_ui_race.cjs`. Усі Rxx містяться в evidence/reproductions.json, крім R18 у evidence/ui_race.json; попередні checks у previous_findings_rechecked.json.

**Спостереження.** Справжній app.js виконано в Node VM з мінімальним test-only DOM і контрольованими promises. Після SEARCH_A → pending subset A → SEARCH_B → відповідь subset A актуальна discovery є SEARCH_B, а показаний/exportable subsetPlan належить SEARCH_A.

**Можливий наслідок.** При зміні запиту під час попереднього subset request UI може показати план старого пошуку поруч із новими сценами. Це display/state risk, не доведена помилка SAR обробки.

**Мінімальне виправлення / завершення.** Request IDs/AbortController або monotonic generation, response-plan binding до displayed discovery hash, invalidation кнопок/export при новому search. Не переписувати UI у React тільки заради цього дефекту.

**Необхідний regression proof.** Старий повільний subset повертається після нового search; rejected result не відображається/не експортується як поточний; explicit loading/error/empty states.

**Межа висновку.** Це детермінований тест стану actual JavaScript із test-only DOM, не візуальна перевірка браузера і не реальний ASF query. Окремий diagnostic_report.js вже правильно використовує generation guards; його можна взяти за локальний приклад.


### G01. Немає інтегрованого durable execution/checkpoint layer

**GATE · UNIMPLEMENTED_OR_UNINTEGRATED**

**Де:** `src/insar_monitor/execution.py:1-13`; `src/insar_monitor/artifacts.py:1-13`; `src/insar_monitor/workers/scheduler.py:1-13`; `src/insar_monitor/workers/sar.py:1-13`.

**Доказ:** вихідні TODO-модулі та статичний реєстр.

**Спостереження.** Execution/scheduler/artifacts залишаються TODO. Наявні standalone runners і download resume не становлять загального SLC→IFG→inversion recovery. Переобчислення незмінного дорогого stage при зміні звіту не має бути нормою.

**Можливий наслідок.** Повний відповідний профіль запуску не можна називати готовим.

**Мінімальне виправлення / завершення.** Реалізувати погоджені execution/artifact boundaries, content-bound checkpoints, leases/idempotency/cancel і run admission. Не додавати нову архітектуру оркестрації замість погодженої.

**Необхідний regression proof.** Окремий module prompt містить executable acceptance cases та evidence requirements.

**Межа висновку.** Це запланована, але незавершена функціональність, а не прихована заміна фізичних даних.


### G02. Science ledger не є виконуваним quality evaluator

**GATE · UNIMPLEMENTED_OR_UNINTEGRATED**

**Де:** `src/insar_monitor/quality.py:1-13`; `scripts/check_p11_closeout.py:1-60`.

**Доказ:** вихідні TODO-модулі та статичний реєстр.

**Спостереження.** Quality module TODO, check_p11_closeout створює OPEN science gates і literal p11_status=OPEN. Це чесний historical evidence ledger, але він не може сам закрити scientific gate після нового обчислення.

**Можливий наслідок.** Повний відповідний профіль запуску не можна називати готовим.

**Мінімальне виправлення / завершення.** Версійовані observable/scope/uncertainty/held-out evidence і рішення PASS/FAIL/INCONCLUSIVE/BLOCKED/NOT_APPLICABLE. Розділити admission до діагностичного пілота та scientific publication.

**Необхідний regression proof.** Окремий module prompt містить executable acceptance cases та evidence requirements.

**Межа висновку.** Це запланована, але незавершена функціональність, а не прихована заміна фізичних даних.


### G03. Core processor adapters і PS/SBAS workflows не завершені

**GATE · UNIMPLEMENTED_OR_UNINTEGRATED**

**Де:** `src/insar_monitor/processing/isce2.py:1-13`; `src/insar_monitor/processing/mintpy.py:1-13`; `src/insar_monitor/processing/stamps.py:1-13`; `src/insar_monitor/processing/ps.py:1-13`; `src/insar_monitor/processing/sbas.py:1-13`.

**Доказ:** вихідні TODO-модулі та статичний реєстр.

**Спостереження.** Файли є, але IMPLEMENTED=False. SNAP/ISCE metadata probes та standalone control products не підмінюють перевірені adapters, які повертають узгоджені artifacts.

**Можливий наслідок.** Повний відповідний профіль запуску не можна називати готовим.

**Мінімальне виправлення / завершення.** По одному завершувати ISCE2 common frontend, потім окремо MintPy/SBAS і StaMPS/PS; реальний обмежений acceptance dataset і pinned engine environment. Режим SBAS не має чекати PS або forecasting.

**Необхідний regression proof.** Окремий module prompt містить executable acceptance cases та evidence requirements.

**Межа висновку.** Це запланована, але незавершена функціональність, а не прихована заміна фізичних даних.


### G04. Не інтегровані GNSS controls, datum, collocation і reference validation

**GATE · UNIMPLEMENTED_OR_UNINTEGRATED**

**Де:** `src/insar_monitor/controls.py:1-13`; `src/insar_monitor/geodesy/datum.py:1-13`; `src/insar_monitor/geodesy/collocation.py:1-13`; `src/insar_monitor/geodesy/reference_validation.py:1-13`.

**Доказ:** вихідні TODO-модулі та статичний реєстр.

**Спостереження.** Чисельні geometry.py/reference.py існують, але фізичний binding SAR-target↔GNSS, temporal/spatial common support і незалежні validation observations не реалізовані як загальний модуль.

**Можливий наслідок.** Повний відповідний профіль запуску не можна називати готовим.

**Мінімальне виправлення / завершення.** Імпорт із units/frame/timescale/covariance/physical ties, заморожені SAR decisions до held-out GNSS, спільний contrast/datum. Unknown ties або branch ambiguity не приховувати під близьким pixel.

**Необхідний regression proof.** Окремий module prompt містить executable acceptance cases та evidence requirements.

**Межа висновку.** Це запланована, але незавершена функціональність, а не прихована заміна фізичних даних.


### G05. Повний application profile не має погоджених persistence/publication layers

**GATE · UNIMPLEMENTED_OR_UNINTEGRATED**

**Де:** `src/insar_monitor/storage/postgres.py:1-13`; `src/insar_monitor/storage/object_store.py:1-13`; `src/insar_monitor/storage/timeseries.py:1-13`; `src/insar_monitor/publication.py:1-13`; `src/insar_monitor/projects.py:1-13`.

**Доказ:** вихідні TODO-модулі та статичний реєстр.

**Спостереження.** Поточні локальні manifests/CLI придатні для bounded diagnostics, але не замінюють PostGIS, durable jobs, object store, immutable product registry і publish lifecycle повної програми.

**Можливий наслідок.** Повний відповідний профіль запуску не можна називати готовим.

**Мінімальне виправлення / завершення.** Завершувати в погоджених modules після execution/schema contracts; local unit/pilot не вимагати production deployment. FULL_APP потребує інтеграційних tests persistence і restart.

**Необхідний regression proof.** Окремий module prompt містить executable acceptance cases та evidence requirements.

**Межа висновку.** Це запланована, але незавершена функціональність, а не прихована заміна фізичних даних.


### G06. AUTO, production map UI та forecasting - окремі необов’язкові гілки

**GATE · UNIMPLEMENTED_OR_UNINTEGRATED**

**Де:** `src/insar_monitor/processing/auto.py:1-13`; `src/insar_monitor/forecasting/models.py:1-13`; `src/insar_monitor/forecasting/evaluation.py:1-13`.

**Доказ:** вихідні TODO-модулі та статичний реєстр.

**Спостереження.** AUTO і forecasting ще TODO; основний React/Next.js frontend теж TODO, наявний static metadata UI працює в іншому обсязі. Це не причина провалу окремого явно вибраного SBAS run.

**Можливий наслідок.** Повний відповідний профіль запуску не можна називати готовим.

**Мінімальне виправлення / завершення.** AUTO дозволяти тільки з реальним pilot evidence й реалізованими доступними adapters. Forecasting не є gate жодного InSAR-validation профілю. UI не повинен приховувати NOT_VALIDATED та provenance.

**Необхідний regression proof.** Окремий module prompt містить executable acceptance cases та evidence requirements.

**Межа висновку.** Це запланована, але незавершена функціональність, а не прихована заміна фізичних даних.

## 6. Що вже зроблено добре і що не можна зламати

Основний ASF transport уже має host-scoped secrets, byte/disk checks, контроль ETag/Range і перевірку локальних hashes. SAFE validation не обмежується наявністю manifest: є path/CRC/metadata/complex-TIFF checks. Каталог розділяє напрямки й relative orbit; slices не рахуються незалежними датами. `raster_support` розділяє grid/NoData, а `pair_review` не дозволяє назвати GNSS-selected branch незалежною SAR-перевіркою.

`geometry.py` виконує реальну чисельну inversion з conditioning/covariance у межах заявленої моделі. `reference.py` не називає internal consensus зовнішньою фізичною опорою. `esd_block_diagnostics.py` чесно називає weights/spread sensitivity, не confidence interval. `diagnostic_report.js` має generation guards і binding до report digest: це корисний локальний зразок для D28, а не причина переписувати весь frontend.

Не прибирати NOT_VALIDATED, не перетворювати unavailable data на zero або empty success, не міняти LOS sign/conjugation без конкретного доказу, не додавати всі optional SAR dependencies у API runtime. Первинні signed arrays не змінюються display filters.

## 7. Наукові критерії, яких не замінює зелена suite

### 7.1 Цілі фазові цикли

Математичний контроль попереднього рев’ю повторно виконано: для incidence matrix B і closure operator C, CB=0. Тому y та y+2πBk мають однакові wrapped спостереження й temporal closures. Навіть усі435 пар і4060 трикутників для30 синтетичних epochs не відрізнили такі гілки понад rounding error. Це не висновок щодо відсутніх реальних ZEGV спостережень.

Новий gate має фіксувати додаткові SAR constraints і припущення, які роблять branch ідентифікованою, та їхню незалежну перевірку. Якщо дві branches еквівалентні за доступними спостереженнями, правильне рішення INCONCLUSIVE/AMBIGUOUS, не нескінченне повторення all-pairs і не вибір за GNSS RMS.

### 7.2 ESD і coregistration

Block spread, weighted mean, deletion sensitivity і agreement двох processors не є самі по собі оцінкою фізичної точності після correction. Потрібен frozen fit, post-correction residual на відкладеній підтримці, model of correlated errors і обґрунтування перенесення overlap shift на target area. Звичайне збільшення кількості samples не гарантує відповідного зменшення uncertainty.

### 7.3 GNSS і ASC/DESC

Порівнювати треба ту саму величину з однаковими reference epoch, temporal/spatial contrast, geometry і datum. Найближчий pixel не автоматично GNSS monument. Два різні radar targets можуть описувати один рух за підтвердженої кінематичної моделі; буквально один phase center не є універсальною вимогою. Невідомий фізичний зв’язок не може бути silently assumed.

Контрольні GNSS, які використовувалися для tuning/branch selection/reference estimation, не є незалежною validation set без окремого розділення. Covariance повинна включати спільну reference та інші відомі cross-correlations. Невідомі доданки залишаються unknown або bound, не нуль.

### 7.4 Програма і незалежний експеримент

Standalone MintPy або SNAP може виконати корисний експеримент. Це не доводить, що весь application pipeline має correct inputs, durable execution, verified artifacts і science release gates. Завершення окремих модулів із prompts має прибрати саме цей розрив. Воно не створює відсутні фізичні контрольні дані.

## 8. Порядок робіт без зайвого дорогого повторення

1. Canonical snapshot і baseline. Спочатку input safety, truthful execution/exit і accepted-data contracts: D01-D07.
2. Відтворюваність, helpers, deps, source identity; supervisor/checkpoint/cancel і cache recovery. Не починати нову science гілку до цього.
3. Завершити executable quality/admission protocol, preprocessing і bounded ISCE2 pilot. Відокремити програмні відмови від коректного недостатнього science evidence.
4. Реальна обрана time-series branch (SBAS або PS), reference/controls, за потреби E/U. FULL_SBAS не чекає PS, CDSE чи forecast; FULL_APP додатково потребує погодженої інфраструктури.
5. Тільки після виміряного bounded E2E pilot, позитивного admission, frozen plan і окремої команди користувача - повний прогін. Перевірені незмінні стадії reuse, не rerun через новий звіт.

Prompts 00-20 містять конкретні files, prerequisites, tests і definition of done. Вони є **запропонованими завданнями для завершення вже погоджених меж**, а не твердженням, що ці функції вже написані. Цей review pack не підмінює project source і не встановлює автоматичний admission сам по собі.

## 9. Що потрібно для діагнозу саме дводенного run

Компактний evidence bundle: точний checkout/commit+dirty diff і всі виконувані external helpers; frozen argv/config; stage dependency graph; actual start/stop/exit/timeout; engine versions; bounded native logs; artifact manifest/checksums; resources per stage; native masks/support/geometry conventions; phase candidate table; ESD fit і post-correction outputs; GNSS association і uncertainty inputs. Не потрібні одразу всі повні SLC. Не включати credentials або presigned URLs.

Без цього не можна приписати його failure D01-D28 або оцінити, чи два дні витрачено на CPU, I/O, повторені stages чи коректне відхилення недостатніх даних.

## 10. Відтворення й первинні джерела

Вихідний код і exact excerpts: `SOURCE_EXCERPTS.md`. Пер-file inventory і методи: `REVIEW_COVERAGE.md`. Свіжі журнали/probes: `evidence/README_UK.md`. Machine-readable findings і module tasks: `FINDINGS.json`, `MODULE_PROMPTS.json`.

Зовнішня довідка використана лише для уточнення мовної/процесної семантики, не як заміна архіву: офіційна Python3.13 документація `assert` (https://docs.python.org/3.13/reference/simple_stmts.html#the-assert-statement), datetime.timestamp (https://docs.python.org/3.13/library/datetime.html#datetime.datetime.timestamp), subprocess (https://docs.python.org/3.13/library/subprocess.html). Ключові D11/D20/D21 тут додатково перевірені локальними probes. Жодного висновку про actual SAR accuracy із цих джерел не зроблено.

# Windows quickstart — bundled Native Desktop

> Portable ZIP і Setup 0.3.0 зібрано з pinned CI toolchain та прийнято на Windows для exact source `c3e254e7d5b6a9f55e8b695a0a43453b4733d3ac` у [workflow run 47576290445](https://github.com/notaboom1/insar-monitor-p04/actions/runs/47576290445). Пройшли private runtime, браузерні потоки, встановлення/видалення та збереження user data. Candidate-derived synthetic SBAS adapter route є лише software smoke; це не незалежна наукова перевірка й не повна матриця шести PS/SBAS маршрутів. Точні hashes: [evidence](reports/validation-workflow-r7-20261205/exact-package-acceptance-c3e254e.json). Перший числовий pilot заблокований через відсутність campaign input, повного незалежного MintPy export та замороженої policy/support: [manifest](docs/FIRST_NUMERICAL_PILOT_MANIFEST_2026-12-05_UK.json).

## Запуск

**Portable:** розпакуйте ZIP у постійну теку та запустіть `InSARMonitor.exe`.

**Встановлення:** запустіть `InSARMonitor-<version>-windows-x86_64-Setup.exe` для поточного користувача. Окремі Python, conda, WSL, MATLAB або Docker для bundled desktop не потрібні.

Програма відкриє локальну сторінку. Worker слухає лише `127.0.0.1`; введені файли залишаються на цьому комп’ютері. SAFE, орбіти, DEM, MintPy export і незалежні reference дані користувач надає самостійно.

## Підтримувані локальні задачі

- `ps` і `sbas` — підготовлені PS stack або розгорнуті SBAS IFG/HDF5.
- `safe_ps` і `safe_sbas` — локальні Sentinel-1 SAFE, DEM, орбіти та явна конфігурація burst. Для ESD потрібен scope-matched prior; preflight вимагає суміжного вибраного burst overlap. Для односмугової роботи явно вибирайте geometry coregistration.
- `scene_ps` і `scene_sbas` — підготовлені локальні manifests у спільній заданій географічній сітці.

Перед постановкою кожної задачі перевірте preflight: він має показати точні acquisitions, bursts/scene grid, ресурсну оцінку та помилки. `COMPLETED` означає завершення обчислювального контракту; це не наукове приймання.

## Exploratory та confirmatory запуск

За замовчуванням прапорець **«Зафіксувати validation protocol до confirmatory candidate»** вимкнено. У цьому exploratory режимі preflight і завершена обробка не прив’язують protocol; такий кандидат не можна використати для confirmatory numerical comparison. Source browser smoke перевірив запуск прикладу Fernandina без bind-запитів і з незмінними вхідними байтами; це перевірка UI/worker, не наукова валідація.

Кнопка **«Скинути форму»** повертає поля та protocol-план до початкових значень. **«Відкрити приклад Fernandina»** перемикає форму в exploratory режим, знімає прапорець і прибирає вставлений bound JSON та Protocol ID. Якщо policy або plan вручну змінювали, перевірте їх перед наступним confirmatory запуском або скористайтеся скиданням форми.

## Зафіксувати перевірку до запуску

Відкрийте блок preregistration і задайте унікальний `Protocol ID`, frozen numeric policy й observation plan **до** додавання candidate у чергу. Увімкніть прапорець перед submit. Якщо ID, policy чи plan порожні, UI блокує відправлення до bind і queue. Після успішної прив’язки normalized JSON з protocol `/2` зберігається у формі, прапорець вимикається, а повторне подання того самого bound JSON зберігає той самий protocol SHA без нового bind. Зміна candidate inputs або плану потребує нового protocol. Протокол фіксує SHA-256 candidate, policy, plan, вибраної підтримки, виключень, preflight inventory та processing scope. Для exploratory/post-hoc продуктів confirmatory comparison недоступний; їх не слід трактувати як preregistered результати.

Plan фіксує точні PS `point_ids` або SBAS `grid_id` і raster pixels, datum anchor та reference date. Шаблони й опис полів: [examples/desktop](examples/desktop/README_UK.md). Поточна реалізація дозволяє порожній список наперед заявлених виключень; непорожній список поки блокується. Фактичні exclusions, що виявились під час зіставлення, записуються у звіт.

## Порівняти завершені продукти

У панелі **Порівняти завершені продукти** виберіть preregistered candidate і відповідний незалежний reference:

- PS приймає hash-bound `independent_ps_reference` descriptor.
- SBAS приймає окремий native SBAS продукт або визначений `insar-mintpy-sbas-reference/1` export із `timeseries.h5`, `velocity.h5`, mask, geometry/time contract, source/config hashes, pinned engine identity та receipt.

Часові осі, CRS/grid, units, LOS sign, datum, reference epoch/pixel і masks мають бути сумісними. Adapter відхиляє відсутні або суперечливі метадані. Local receipt і engine SHA перевіряються, але не є цифровим підписом зовнішнього виробника.

Підсумкові продукти, request, preflight та журнали зберігаються в:

```text
%LOCALAPPDATA%\InSARMonitorDesktop\jobs\<job-id>\
```

Comparison reports — у `%LOCALAPPDATA%\InSARMonitorDesktop\comparison-reports\`. Вибране спостереження можна експортувати через UI у CSV; JSON/HDF5 bundle endpoints повертають перевірений snapshot продукту. Сторінка звіту повторно перевіряє його content hash.

## Відтворення comparison через приватний runtime

Для CLI використовуйте Python саме з того пакета, що містить candidate, а не системний Python:

```powershell
$bundle = "$env:LOCALAPPDATA\Programs\InSARMonitorDesktop"
& "$bundle\python\python.exe" -I -m insar_monitor.cli compare-products `
  'C:\data\comparison-request.json' `
  --reports-dir 'C:\data\comparison-reports'
```

Звіт фіксує PASS/FAIL/BLOCKED числового порівняння та джерела. Статус програми лишається `scientific_readiness=NOT_VALIDATED`, `scientific_acceptance=false`; synthetic acceptance не встановлює фізичну точність.

## Межі першої наукової кампанії

Маніфест першої обмеженої кампанії фіксує required files, metadata, protocol fields і команду запуску. Статус `BLOCKED_INPUTS_NOT_SUPPLIED`: немає реального prepared candidate input, повного незалежного MintPy export та заморожених owner policy/support. Metadata-only fixture pinned MintPy writer створено, але він не містить числових даних і не є reference. Пілот не запускався. Шість повних comparison маршрутів у приватному Portable/Setup runtime також ще не пройшли окреме приймання.

GNSS evidence builder винесено в наступний deliverable; він не підміняє незалежний SBAS reference і не входить у першу numeric product-comparison кампанію. Upgrade install, підпис видавця, clean-machine acceptance та release publication не підтверджені цим source-аудитом.

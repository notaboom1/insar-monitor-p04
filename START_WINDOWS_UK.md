# Windows quickstart — bundled Native Desktop

> Ця інструкція описує source-кандидат аудиту 2026-12-05. Його новий portable/Setup ще не зібрано та не прийнято. Раніше зібраний пакет 0.3.0 не містить нових SAFE/scene comparison маршрутів і validation protocol `/2`. Evidence та наступні gate-и наведені в [матриці](docs/SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md).

## Запуск

**Portable:** розпакуйте ZIP у постійну теку та запустіть `InSARMonitor.exe`.

**Встановлення:** запустіть `InSARMonitor-<version>-windows-x86_64-Setup.exe` для поточного користувача. Окремі Python, conda, WSL, MATLAB або Docker для bundled desktop не потрібні.

Програма відкриє локальну сторінку. Worker слухає лише `127.0.0.1`; введені файли залишаються на цьому комп’ютері. SAFE, орбіти, DEM, MintPy export і незалежні reference дані користувач надає самостійно.

## Підтримувані локальні задачі

- `ps` і `sbas` — підготовлені PS stack або розгорнуті SBAS IFG/HDF5.
- `safe_ps` і `safe_sbas` — локальні Sentinel-1 SAFE, DEM, орбіти та явна конфігурація burst. Для ESD потрібен scope-matched prior; preflight вимагає суміжного вибраного burst overlap. Для односмугової роботи явно вибирайте geometry coregistration.
- `scene_ps` і `scene_sbas` — підготовлені локальні manifests у спільній заданій географічній сітці.

Перед постановкою кожної задачі перевірте preflight: він має показати точні acquisitions, bursts/scene grid, ресурсну оцінку та помилки. `COMPLETED` означає завершення обчислювального контракту; це не наукове приймання.

## Зафіксувати перевірку до запуску

У блоці preregistration задайте унікальний `Protocol ID`, frozen numeric policy й observation plan **до** додавання candidate у чергу. Відповідь повертає protocol `/2` із SHA-256 candidate, policy, plan, вибраної підтримки, виключень, preflight inventory та processing scope. Candidate не можна порівняти confirmatory за іншими policy/plan. Для exploratory/post-hoc продуктів статус звіту буде видимий як `UNBOUND_EXPLORATORY`.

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

За аудитом можна почати обмежене numerical дослідження з **prepared PS/SBAS**: потрібні реальні входи, незалежний зовнішній reference та вручну зафіксовані policy/selection до запуску. Це окремо від незакритого приймання нового SAFE/scene маршруту в portable/installed Windows artifact. Даних кампанії й незалежного reference у цій робочій теці немає; цей quickstart не містить наукового результату.

GNSS evidence builder винесено в наступний deliverable; він не підміняє незалежний SBAS reference і не входить у першу numeric product-comparison кампанію. Upgrade install, підпис видавця, clean-machine acceptance та release publication не підтверджені цим source-аудитом.

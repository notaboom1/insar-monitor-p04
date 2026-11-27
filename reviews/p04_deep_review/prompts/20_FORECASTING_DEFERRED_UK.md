# 20. Окреме завершення forecasting після прийнятого InSAR продукту

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

Окремий дозвіл користувача; достатні actual time series та їхня якість. Не передумова жодного InSAR gate.

## Основні файли

forecasting/models.py; forecasting/evaluation.py; workers/forecast.py; immutable forecast artifacts; publicationstatus.

Пов’язані findings: G06. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Не починай forecasting паралельно з виправленням InSAR science gates. Після окремого дозволу реалізуй спочатку persistence/linear trend/Kalman baselines. Інші вже погоджені ARIMA, SVR, Random Forest, XGBoost, LSTM, GRU, TCN і Transformer додавай з реальним data/evaluation обґрунтуванням, не списком порожніх classes.
Inputs versioned: accepted або явно conditional deformation series. Reference changes, actual dates і masks не приховуй інтерполяцією. Forecast не переписує measurements.
Rolling-origin/blocked temporal validation має контролювати leakage. Ретроспективна InSAR reprocessing може використати майбутні SAR epochs; backtest повинен відповідати information available at forecast time.
Horizon, training window, uncertainty/calibration, source version і comparison with baseline явні. Insufficient data дає INCONCLUSIVE/NOT_SUPPORTED, не випадковий прогноз. Forecast не виправляє погану SAR reference або phase branch.

## Обов’язкові негативні й регресійні перевірки

Future leakage; reference version change; missing epochs; unsuitable horizon; no hold-out; model worse than baseline; mutation of measurements; uncalibrated uncertainty.

## Реальний acceptance

Реальні time series з кількома rolling-origin folds і фактичним порівнянням baseline/model. Не збільшувати production dataset синтетичними observations для прихованого acceptance.

## Definition of done

Окремий реальний forecast module із чесним scope. Його неготовність не блокує InSAR science pipeline.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

# 05. ASF acquisition, local import, cache/resume і multi-burst assembly

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02-04; structural SAFE validators; для отримання payload окремо дозволений byte budget і локальні credentials.

## Основні файли

transfer.py; burst_assets.py; ingestion.py; multiburst.py; multiburst_runner.py; controlled_pair.py; safe_manifest_paths helper; corresponding tests.

Пов’язані findings: D01, D07, D11, D13; G01. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Не ламай наявні strong-ETag resume, host-scoped credentials, payload hashes і source identity. Об’єднай local import/fetch concurrency під per-key lock. Incomplete/corrupt entries мають explicit recovery/quarantine, а не root.exists→permanent failure. Owned staging publish only after payload validation і receipt.
Для selected bounded layout отримай рівно потрібні TIFF/XML/metadata, без автоматичного full-scene fallback. Порахуй known/unknown bytes і conservative disk needs; actual transferred/cached/disk bytes окремо. Orphan partial cleanup тільки за ownership і documented recovery.
Складання через погоджений burst2safe/local2safe виконується в окремому environment, offline після acquisition; explicit argv/version, no shell. Використай supervisor з03, не власний неспостережуваний Popen.
Multi-burst success потребує semantic order/identity/layout checks, cross-burst metadata consistency, CRC/hash, primary annotation mapping і selected-sample equality. Тотожність samples не означає наукову точність або прийняте повне AOI.
Pair assembly може reuse epoch за exact identity, але не перезаписувати reference чи результат іншої задачі. При cache hit журнал показує відсутність нової мережі, а не вигадану економію за estimates.

## Обов’язкові негативні й регресійні перевірки

Invalid XML then valid retry; corrupt completed cache; no ETag/weak ETag; 200 vs206; content-range mismatch; full disk; interruption; two importers; wrong parent/epoch; assembly no outputs; file aliases; stale receipt.

## Реальний acceptance

Один дозволений реальний layout із мінімально потрібними adjacent bursts: fresh assemble, validate, compare bounded/all samples за заданим budget; повтор без мережі; контрольований обрив і resume. Не завантажувати весь стек автоматично.

## Definition of done

Acquisition/assembly repeatable, payloads real, saved artifacts verified, budgets measured, retry/reuse works. Непідтверджена native compatibility не позначається complete.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

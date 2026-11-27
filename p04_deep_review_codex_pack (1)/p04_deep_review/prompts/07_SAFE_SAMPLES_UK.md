# 07. SAFE/annotation/raster/sample-preservation validation

Ти виконуєш тільки цей модуль у вже погодженій архітектурі. Прочитай AGENTS.md, відповідні розділи погодженої архітектури, AUDIT_UK.md, FINDINGS.json та 01_RUN_ADMISSION_RULES_UK.md. Перевір актуальність findings у поточному checkout. Не замінюй existing architecture/framework/engine і не переписуй historical evidence.

Дозвіл на зміни коду не є дозволом на великий download або full SAR run. Використовуй лише дозволені дані й bounded acceptance scope. Якщо engine, credentials, ties або dataset недоступні, покажи BLOCKED integration/science gate; не оголошуй модуль повністю завершеним. Синтетичні inputs дозволені тільки в tests.

## Передумови

02,04,05; typed existing SAFE status не змінювати на беззмістовне SAFE_VALIDATED.

## Основні файли

safe_validation.py; safe_support.py; sample_equality.py; raster_support.py; raster_diagnostics.py; scripts/compare_parent_slc_bursts.py; related tests.

Пов’язані findings: D03, D06, D19, D21, D22. Це межі задачі, не наказ змінити кожний файл. Новий regression test або малий helper додається у відповідний existing package.

## Що довести до завершення

Підтримуваний SAFE scope описати явно: single/multiburst, exact primary annotation association, accepted raster encodings. Вибирай primary XML через manifest/measurement/header binding, не перший glob чи noise/calibration XML.
Перевір complex I/Q SampleFormat, dimensions, endian/strips/block bounds, masks first/last valid samples, timing/burst order. Detected raster не приймається навіть коли два arrays рівні. Units/NoData/valid zero samples розділяй явно.
Порівняння parent/derived samples фіксує mapping/source identity і містить counts, mismatches, supported windows/full-scan scope. Exit/report decision однозначні. Блоковий read не втягує весь SLC в RAM; metadata/decompression budgets реальні.
Boundary deburst last-row case спочатку звір з actual processor domain. Structural support, exact sample equality, observed registration і deformation accuracy мають різні statuses.
Replace external-input assert checks явними exceptions. Keep corruption detection, CRC, safe paths, XML limits і science NOT_VALIDATED. Не знімати checks для одного легітимного provider variant: додати precise supported case і regression fixture.

## Обов’язкові негативні й регресійні перевірки

real float32 masquerades SLC; swapped IQ/conjugation; malformed XML/manifest links; repeated ./ path normalization; corrupt strips; wrong annotation; NoData zero; terminal rows/seams; normal vs-O; source/output alias.

## Реальний acceptance

Один retained real SAFE і parent comparison з bounded proof, окремий multiburst assembly preservation. Відсутність повного parent може обмежити proof scope; це не автоматично source equality PASS.

## Definition of done

Валідатор приймає задокументовані real formats і правильно відхиляє bad cases; reports неможливо сприйняти як загальну scientific certification.

## Результат цього інкременту

Покажи diff, змінені public contracts, actual commands, test IDs і passed/failed/skipped, source/environment/engine identity, input/artifact hashes та залишені gates. Readiness підвищуй лише в підтвердженому scope. Звіт: Completed / Validation / Problems / Next step. Не запускай наступний модуль або full run автоматично.

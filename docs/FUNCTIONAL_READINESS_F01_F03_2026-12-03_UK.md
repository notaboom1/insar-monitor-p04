# Реалізація F01–F03: кроки до валідації

Дата: 03.12.2026  
База: `main` на `a56a3b0aca8ee0ba450963f3a4dc7253213db054`  
Статус: локальні зміни, ще не закомічені.

## Виконано

### F01 — явний prior і ESD preflight

- ESD тепер вимагає явний prior, прив’язаний до точних reference/secondary acquisition IDs формату `YYYYMMDDTHHMMSS`. Без нього native SAFE job блокується; geometry coregistration лишається явним варіантом без ESD.
- `esd_maximum_shift` діє як верхня межа для prior, а не як самостійне свідчення грубого вирівнювання. Центр prior застосовується до оцінки, half-width обмежує залишкову поправку; накопичений зсув перевіряється проти всього заявленого інтервалу.
- До ESD fit надсилається та записується діагностика: кількість відібраних/допустимих зразків, розподіл абсолютної чутливості, ambiguity limit, ширина prior і запас до межі неоднозначності. Stack зберігає події за датою, включно з відмовою fit.
- Prior та його джерело — декларація. Наявність `evidence_path` прив’язує файл до input fingerprints, але не засвідчує незалежність або правильність джерела.

Контракт задається в `pair_config.esd_prior`:

```json
{
  "schema_version": "isce2-s1-esd-prior/1",
  "axis": "secondary_azimuth_sampling_row",
  "source": {
    "kind": "external_estimator",
    "method": "опис методу незалежного грубого оцінювання",
    "reference": "ідентифікатор звіту або джерела",
    "created_utc": "2026-12-03T10:00:00+00:00"
  },
  "pairs": [
    {
      "reference_acquisition_id": "20250101T050000",
      "secondary_acquisition_id": "20250113T050000",
      "center_pixels": 0.0,
      "half_width_pixels": 0.01
    }
  ]
}
```

Значення мають походити з незалежного джерела для кожної пари. Не звужувати bound після перегляду ESD результату. Це не змінює висновок аудиту щодо реальної пари ZEGV: без обґрунтованого prior її ESD запуск не приймається.

### F02 — qualification у SAFE native job і окремий звіт

- SAFE job може містити top-level `qualification_policy`. До початку обчислення preflight записує `qualification_request` із policy SHA-256, scope, capability list і часом підготовки; він зберігається в normalized request і повторно перевіряється worker-ом перед обробкою.
- Native worker передає policy та заморожений request до `process_stack`. Звіт залишається обмеженим заявленими capability та exact run; результат SAFE → PS/SBAS і далі не встановлює повну наукову прийнятність.
- CLI `isce2-s1 qualify <run> --policy <file> --evidence <file>` і `POST /api/jobs/{job_id}/qualification` створюють hash-versioned sidecar. Він містить SHA-256 вихідного manifest і native job receipt; файли manifest/job receipt не переписуються.

### F03 — SAFE preflight до черги

- `POST /api/preflight` та кнопка «Перевірити SAFE план» читають локальні SAFE annotation/manifest, TIFF headers, орбіту й DEM, але не читають SLC samples і не запускають resampling.
- План показує acquisition IDs, дати, місії/орбіти, swath/polarization, burst grids, відповідність burst-ів між SAFE, reference date, network pairs, looks, PS temporal support і консервативну оцінку дискового обсягу за поточною формулою stack.
- Перед queue submit виконується той самий preflight. Помилки exact burst map, геометричної відповідності, reference/date, ESD prior чи policy фіксуються до SLC resampling. `selected_bursts` заморожується в normalized request відповідно до точного burst settings map.

## Перевірки

- Компіляція Python-модулів, `node --check` для desktop JS і `git diff --check` успішні.
- Цільова перевірка ESD/sidecar/SAFE preflight: **55 passed, 8 subtests passed**.
- Спроба повного прогону `test_native_pipeline.py` і `test_native_desktop.py` дала **58 passed, 13 failed**. Більшість відмов пов'язані з `PermissionError` sandbox під час створення HDF5 `.partial` export-файлу або відкриття desktop OS lock `queue.lock`. Також знайдений у тому прогоні форматний дефект SAFE PS temporal-report виправлений; відповідний preflight проходить у цільовій перевірці. Потрібен повтор повних наборів у штатному ізольованому Windows runner.
- У цій роботі не запускали реальний SLC pilot. Усі нові ESD чисельні перевірки працюють на synthetic fixtures.

## Що далі

1. Підготувати незалежний prior для кожної пари реального SAFE stack-а та перевірити, чи його повна ширина вкладається в чутливісну ambiguity межу без підгонки після результату.
2. Повторити повні Windows native pipeline/desktop тести у штатному runner.
3. Виконати обмежений реальний SAFE pilot з перевіркою вихідних manifest, hash provenance, ESD діагностик і незалежного порівняння.
4. Після цього перейти до F04: hash-bound geometry/time contract для географічної та GNSS валідації.

Інженерна готовність і чисельні тести не є науковою валідацією. `scientific_acceptance` для незвірених з незалежним референсом результатів лишається `false`.

# PS-InSAR Engine 0.2.0 — перевірка інтеграції

Дата: 2026-12-01

Версія engine: `0.2.0`

Джерело: `E:\project_insar\workspace\psinsar_windows_source_0.2.0\psinsar_windows`

## Підтверджено

- `SOURCE_MANIFEST.json` із наданої папки та vendored-копії мають однаковий
  `source_files_sha256`: `b377c3e1c8759b7706c6a32bd34c7a730755f10b35bc74c344f6fb6fde0d2d32`.
- Адаптер від SAFE/ISCE2 до PS Stack, API/job runner і UI мають окремі
  інтеграційні коміти. Цільові API, адаптера та scene-stack тести пройшли:
  `14 passed`; окремий frozen-worker path test: `1 passed`.
- Windows PyInstaller worker зібрався в Python 3.12.14, NumPy 2.3.5,
  SciPy 1.17.0, h5py 3.16.0. C++ kernels свідомо вимкнені (`-SkipNative`),
  бо CMake і Visual Studio Build Tools відсутні.
- У worker suite пройшов `301 passed` за 94.83 с. Сам frozen EXE пройшов
  runtime check, synthetic known-truth, звичайний і tiled runs, tiled resume
  та NDJSON-протокол із Unicode-шляхом та обмеженим `PATH`.
- Synthetic known-truth результат: 180/180 стабільних вибраних точок;
  velocity RMSE 0.026 mm/year, p95 абсолютної похибки 0.054 mm/year,
  time-series RMSE 0.089 mm, height RMSE 0.091 m. Ці метрики стосуються лише
  згенерованих відомих даних.
- Заморожений host після перевстановлення у staged layout відкрив `/health`
  (`prepared_ps_stack_processing_available=true`, `NOT_VALIDATED`) та `/ui`
  (HTTP 200). API job на synthetic stack завершився `COMPLETED`; API віддав
  HDF5, CSV, GeoJSON і quality JSON, а також 25 із 180 точок і часовий ряд із
  42 епох. Статус результату: `INTERNAL_CONSISTENCY_ONLY` /
  `NOT_INDEPENDENTLY_VALIDATED`. Це перевіряє frozen host → bundled worker →
  API продукти, але не реальні SAR-дані.
- Оновлений Inno Setup інсталятор зібрано: `build/release-psinsar-windows-20261201/`
  (`InSAR-Monitor-Setup-0.3.0-x64.exe`, приблизно 82 MB). Host і worker EXE
  перевірені в staged install layout. Повторне встановлення фінального EXE у
  цій керованій Windows-сесії відкотилося: політика середовища відхилила запис
  uninstall key у HKCU та ярликів Desktop/Start Menu. Тому саме фінальний
  інсталятор у цій сесії не підтверджено як встановлений.

## Не підтверджено

- Реальні PS спостереження є: ZEGV–STWK S1A DESC37 IW3 VV, 19 дат,
  2025-01-19—2025-09-16, 457 кандидатів і 378 утриманих вузлів. Водночас
  `ps_network_observations.npz` із `work/real-quality-ps-inputs-02` перевірено
  engine inspector-ом; це не canonical stack (`manifest_json is missing`).
  Наявні `mintpy_timeseries.h5`, velocity та mask HDF5 — продукти/діагностики,
  а не готовий вхідний wrapped-phase stack `psinsar.stack/1`. У підготовлених
  ISCE2-даних відсутній backing-файл повного coregistered SLC для VRT, а
  поточний пакет не надає перевірений per-epoch mask/NoData контракт і signed
  topographic phase derivative для engine. Ці вхідні дані не синтезувалися.
- Реальний SAFE/SLC → adapter → PS engine запуск, зіставлення зі StaMPS,
  незалежна фізична/geodetic валідація та наукове приймання не виконані.
  Науковий статус лишається `NOT_VALIDATED`; StaMPS parity не встановлена.
- Чисту VM, встановлення фінального EXE в непідконтрольному managed ACL,
  cancel/resume/restart recovery та API запуск на реальному стеку не перевірено.
  Доступ до UI був HTTP-smoke test; візуальний screenshot-огляд не завершений
  через timeout інструмента комп’ютерного керування.
- Візуальна перевірка браузерного workbench не завершилась через timeout
  інструмента комп’ютерного керування; підтверджені HTTP 200 і наявність UI
  markup/script, але не screenshot-огляд.

## Що потрібно для завершення

1. Відновити відсутні backing coregistered SLC та підготувати повний
   `psinsar.stack/1` із перевіреними phase derivative, geometry і NoData/mask
   semantics; після цього виконати run через adapter.
2. Надати незалежні StaMPS результати й однаково визначений reference/datum;
   завершити незалежну geodetic оцінку для scientific acceptance.
3. Перевірити фінальний інсталятор на чистій Windows VM із дозволеним записом
   uninstall metadata/ярликів і повторити реальний API run, cancel, resume,
   restart recovery та перевірку продуктів. Native kernels потребують CMake і
   Visual Studio C++ Build Tools.

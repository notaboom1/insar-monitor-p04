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

## Не підтверджено

- `ps_network_observations.npz` із `work/real-quality-ps-inputs-02` перевірено
  engine inspector-ом; це не canonical stack (`manifest_json is missing`).
  Наявні `mintpy_timeseries.h5`, velocity та mask HDF5 — продукти/діагностики,
  а не вхідний wrapped-phase PS stack. Наданий engine source manifest прямо
  зазначає, що пакет не містить реальних спостережень.
- Реальний SAFE/SLC → adapter → PS engine запуск, зіставлення зі StaMPS,
  незалежна фізична/geodetic валідація та наукове приймання не виконані.
  Науковий статус лишається `NOT_VALIDATED`; StaMPS parity не встановлена.
- Батьківський `InSAR-Monitor-Setup-0.3.0-x64.exe` не зібраний: на машині
  немає Inno Setup `ISCC.exe`. Host freezer, повний Inno installer і запуск
  встановленої програми не пройшли end-to-end smoke test. Recipe міститься в
  `packaging/host.spec`, `packaging/insar_monitor.iss` та
  `tools/package_windows.ps1`.
- Візуальна перевірка браузерного workbench не завершилась через timeout
  інструмента комп’ютерного керування; підтверджені HTTP 200 і наявність UI
  markup/script, але не screenshot-огляд.

## Що потрібно для завершення

1. Підготувати реальний PS stack, що відповідає `psinsar.stack/1`, або надати
   SAFE/SLC/ISCE2 виходи для адаптера, а також незалежні StaMPS результати й
   опис однакового reference/datum.
2. Зібрати installer на Windows із Inno Setup 6; для native engine додатково
   потрібні CMake та Visual Studio C++ Build Tools.
3. Встановити отриманий EXE на чисту Windows VM та повторити API run, cancel,
   resume, restart recovery і перевірку артефактів на реальному стеку.

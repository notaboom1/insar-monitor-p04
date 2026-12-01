# Зміни

## 0.2.0

- `process_scene_pair` і `process_scene_stack`: multi-burst / IW1-IW2-IW3
  злиття на одну GeoGrid; окремі SAFE списки для кожного swath.
- Спільні epoch/swath фазові зв'язки, provenance виміряних перекриттів,
  component gauges і фактичні temporal closure rasters.
- Порт native ISCE3 ICU замість обмеження основного workflow residue-free
  unwrap; окремий tiled driver із цілочисельними seam/cycle перевірками.
- `PairConfig.unwrap_method` типово `icu_tiled`. `max_unwrap_pixels` у цьому
  режимі є межею одного native tile. Глобальний `icu` доступний явно.
- Обчислення shadow/layover/local incidence та окремої невідомої видимості.
  `terrain_visibility=True` за замовчуванням. Неповне DEM-покриття може
  обмежити підтримку, яка раніше не проходила таку перевірку.
- Atmospheric delay inputs для окремих дат та 3D weather ray integration. Геометрична
  й атмосферна фаза зберігаються окремо; сумарна поправка застосовується раз.
- Пакетний RAW decoder із bounds-checked C Huffman, історією PRI/RANK,
  range compression і native bistatic backprojection.
- Evidence-based наукова кваліфікація exact run, dataset/plane scope,
  hashes, pre-run policy, числові метрики та actual Windows receipts.
- Scene host adapter для існуючих підготовок і перевірки спожитих ресурсів.
- Потоковий HDF5-export без повнорозмірних geometry casts/finiteness scans.
- Windows DLL має сім C ABI exports; ABI1 для попередніх функцій збережено.
- Додано bpack/bitstruct. Runtime pins узгоджено з перевіреним host.
- Розширено installed/frozen self-test, Windows CI та source handoff.

Історичні звіти версії 0.1.0 збережено в `reports/v0.1.0/`.
Поточні наукові й Windows твердження визначаються `reports/VALIDATION_UK.md`,
а не старими звітами або номером версії.

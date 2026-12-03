# ISCE2 S1 Embedded 0.4.0: наукова та Windows-кваліфікація

Це **вбудовуваний модуль**, а не самостійний інсталятор. Готовий wheel містить
Windows x64 native DLL із попереднього, ABI-сумісного release 0.3.0. Нативне
ядро у версії 0.4.0 не змінювалось, зміни стосуються Python-калібрування,
підбору AUX і регресійних тестів. Науковий статус не підвищено автоматично.

## Що змінилось

- S1C/D: три обов'язкові вимірювальні RF-шляхи `TxCal`, `RxCal`, `EpdnCal`,
  а також `TxCalIso` для потрібної поляризації. Для контрольних RAW-пакетів
  використано 12+8/20/20 позицій за S1CD-PL-ASD-IN06-0013, §9.2.1.
- Для S1A/B збережено окрему п'ятишляхову формулу; S1C/D використовують
  окрему формулу. Для всіх 4 комбінацій H/V і co-/cross-pol у S1C та S1D
  виконано тест калібрування; додатково S1C/D H/V пройшли повне
  `focus_raw` на **синтетичних** закодованих Level-0 пакетах.
- Ненульовий `azimuthTimeBias` підтримує явні конвенції
  `add_to_processing_epoch`, `subtract_from_processing_epoch` або
  `reject_nonzero`. Поправку застосовано в часовому масиві фактичних імпульсів
  рівно один раз. Знак **ще не підтверджено незалежним IPF-еталоном**.
- `isce2_s1.aux_selection` реалізує локальний `LatestValCover`:
  перевіряє платформу, ICID, початок терміну дії, час генерації та SHA-256.
  Не вгадує ці поля з імені XML. Потребує метаданих реального каталогу
  AUX у JSON-маніфесті.
- `tools/real_corpus_gate.py` вимагає реальних reference comparison files,
  оголошеного coverage та числових допусків. Не приймає синтетичні масиви
  за реальні, зберігає `scientific_acceptance=false`.

## 1. ExtendedFlat / ExtendedTapered

ESA AUX_PP1 визначає `rrfSpectrum` як перелік типів, але не повний числовий
спектр/параметри країв, амплітудну форму, фази й нормування конкретної версії
IPF. Саме лише значення `ExtendedFlat` або `ExtendedTapered` **недостатнє**,
щоб відтворити біт-у-біт той фільтр. Модуль не підміняє точну реалізацію
довільно обраним Hann/Tukey. Натомість приймає фактичну числову RRF як
`reference_filter_file` із перевіркою обов'язкових ідентичностей та хешів або
незалежні `absolute_scale_file` RCS-еталони. Без еталонного оператора
`require_absolute_scale=True` зупиняє радіометричний запуск.

**Для закриття:** отримати точний алгоритм і параметри з відповідної версії
IPF **або** документований reference filter для кожної застосованої replica
та його незалежну перевірку за відомими відгуками. Не можна оголосити цю
межу закритою тільки тестом на синтетичному вікні.

## 2. S1C/D та azimuthTimeBias

Синтетичні тести та роздільні шляхові формули виконані. Реальний mission
RAW/SLC з актуальними AUX_INS/AUX_PP1/AUX_CAL (і перевіреними ICID,
LatestValCover, leap seconds) ще не пройшов IPF parity. Для ненульового
`azimuthTimeBias` потрібно перевірити знак за незалежним еталоном геолокації
або IPF; у метаданих зберігається
`azimuth_time_bias_external_ipf_parity_verified=false`.

Важливо: Sentinel-1C змінив калібрувальний baseline 2026-02-03 (sensing
приблизно з 15:14 UTC, datatake 00C6EE). Неправильні AUX спричиняють
систематичну радіометричну похибку, навіть якщо всі unit-тести зелені.

## 3. Native Windows та інсталятор застосунку

Запустити на фізичному Windows x64 або GitHub Actions `windows-2022`:

```powershell
./tools/build_windows.ps1 -Python python -Output 'build\s1-release-040' -FreezeSmokeHost
```

Цей сценарій **реально** перекомпілює DLL у MSVC, проганяє повний pytest,
встановлює wheel у чисте середовище з Unicode/пробілами в шляху,
виконує `windows-evidence` і заморожує smoke-host через PyInstaller.
Збережіть `windows-tests.xml`, `installed-self-test.json`,
`installed-windows-execution/` та інформацію про повний інсталятор host.

У поточному Linux-середовищі ці Windows-запуски не виконано. Факт
cross-build і перевірки PE-формату **не дорівнює** Windows execution.

## 4. Реальні ISCE2/IPF порівняння

Зберіть власні еталонні `.npy` з pinned ISCE2, реальними SAFE/EOF/DEM та
узгодженою геометрією; для RAW додайте оригінальний IPF продукт із тієї самої
сцени й калібрувальних даних. Зафіксуйте наперед числові допуски.

```powershell
python tools/compare_reference.py --manifest validation/scene_pair.json --thresholds validation/limits.json --output validation/pair-report.json
python tools/real_corpus_gate.py --matrix validation/matrix.json --output validation/matrix-report.json
```

Приклад формату матриці **без вигаданих результатів**:

```json
{
  "schema_version": "1.0",
  "kind": "ISCE2_S1_REAL_REFERENCE_MATRIX",
  "required_coverage": [
    {"platform": "S1C", "workflow": "raw_focusing"},
    {"platform": "S1A", "workflow": "slc_pair"}
  ],
  "comparisons": [
    {"platform": "S1C", "workflow": "raw_focusing", "manifest": "real/s1c_raw.json", "thresholds": "limits/raw.json"},
    {"platform": "S1A", "workflow": "slc_pair", "manifest": "real/s1a_pair.json", "thresholds": "limits/ifg.json"}
  ]
}
```

У comparison manifest поле `reference` та `candidate` мають однаково задавати
`mission/platform`, workflow/capability, типи продуктів, унікальні acquisition
IDs/count, swath/burst coverage та впорядкований stage sequence. `run_id` для
двох сторін різні; для кожного required stage декларується SHA, final-stage
SHA має дорівнювати SHA порівнюваного complex array, а complex/mask output
hashes звіряються з файлами. Проміжні stage hashes лишаються заявленими в
manifest і окремо інструментом не автентифікуються. Усі обов'язкові metrics задаються наперед
для workflow; `three_swath_scene` мусить містити IW1/IW2/IW3, а
`multidate_stack` — щонайменше три acquisition planes. Ці перевірки звужують
помилкове маркування та повторне підставлення файлів, але не автентифікують
походження стороннього ISCE2 reference.

Наведені шляхи - тільки приклад формату; результати відсутні. Матриця
перевіряє **наведений scope**, не всю ISCE2 API. Порівняння з ISCE2
не підтверджує тотожність Sentinel IPF. Обидва еталони повинні бути
окремо записані, і зведення не може підміняти незалежну валідацію.

## Критерії релізу

- Немає підміни еталонів synthetic fixtures та неоголошених допусків.
- Збережено SHA-256 фактичного native DLL, AUX, SAFE, орбіти, DEM та output.
- Пройдено Windows CI + тест frozen host і саме кінцевого інсталятора.
- Real-scene coverage проходить у заданому користувачем scope.
- До цього моменту `scientific_acceptance=false` є коректним станом,
  а не помилкою, яку можна «виправити» зміною одного прапорця.

### Офіційні джерела

- [ESA S1C/D instrument calibration, §9.2.1](https://sentiwiki.copernicus.eu/__attachments/1673968/S1CD-PL-ASD-IN06-0013-Sentinel-1C-1D-SAR-Instrument-Calibration-and-Characterisation-Plan-7.0.pdf)
- [ESA AUX specification, rrfSpectrum](https://sentiwiki.copernicus.eu/__attachments/1673968/S1-RS-MDA-52-7443%20-%20Sentinel-1%20IPF%20Auxiliary%20Product%20Specification%202025%20-%203.15.pdf)
- [MPC rules for processor AUX selection](https://sar-mpc.eu/about/faq/)
- [ESA S1C calibration update 2026-02-03](https://sentinels.copernicus.eu/-/update-of-sentinel-1c-radiometric-calibration)

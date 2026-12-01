ІСТОРИЧНА ВЕРСІЯ 0.1. Поточний інкремент 0.2 описано в NATIVE_DESKTOP_02_UK.md та CODEX_NATIVE_DESKTOP_02_READY_UK.txt. Старі 256/512/2M caps і непідключений UI нижче стосуються лише 0.1.

# Вбудовування Native SBAS 0.1.0

Стан на 2026-11-30: самостійний обчислювальний компонент для готових розгорнутих
інтерферограм реалізований. Він читає вимірювання, обчислює відносний LOS,
зберігає перевірюваний результат і експортує його. MintPy, ISCE executable,
MATLAB, bash, WSL і Docker для цього розрахунку не викликаються.

Компонент є новою реалізацією заданого SBAS-контракту. Він не оголошений повною
копією всіх модулів MintPy. Загальна програма ще потребує Windows release,
job/UI integration, raw-SLC і classic PS route. Науковий статус залишається
`NOT_VALIDATED`, доки не виконано відповідне незалежне приймання.

## Що передається

| Файл | Роль |
|---|---|
| `processing/native_sbas.py` | Матриця мережі, GLS/OLS inversion, covariance, direct IFG velocity, closures |
| `processing/native_sbas_io.py` | Native/MintPy HDF5 inputs, нормалізація знака й одиниць, обмежені reads |
| `processing/native_sbas_workflow.py` | Reference, masks, tiled computation, progress/cancel, завершення та читання product |
| `processing/native_sbas_isce.py` | Bounded import уже підготовлених ISCE rasters через XML layout |
| `processing/native_sbas_export.py` | CSV і мінімальний MintPy HDF5 data profile |
| `processing/native_sbas_cli.py` | Автономний entry point для Python або bundled executable |
| `scripts/build_native_sbas_bundle.py` | Build компоненту на поточній OS через PyInstaller |
| `scripts/check_native_sbas_regression.py` | Реальний regression через Python або готовий executable |
| `tests/data/native_sbas_fernandina/` | Реальні prepared observations, provenance, attribution та expected arrays |

У цьому документі шляхи `processing/...` відносні до
`src/insar_monitor/`. Повний математичний і файловий контракт:
`NATIVE_SBAS_CONTRACT_UK.md`.

## Локальний запуск розробником

Команди установки потрібні розробнику або CI. Кінцевий користувач має отримати
вже зібраний component усередині інсталятора програми.

```powershell
python -m pip install ".[native-sbas]"
insar-native-sbas --version
```

Пакет має два entry points. `insar-monitor run-native-sbas` використовує
загальний CLI програми; `insar-native-sbas run` призначений для ізольованого
component. Їхні numerical workflow однакові.

Для відтворення наданого реального набору без завантажень:

```powershell
python scripts/check_native_sbas_regression.py --output-dir work/native-regression-01
```

Ця команда перевіряє hashes fixture, створює явний config, запускає обчислення,
перевірку product, CSV і HDF5 export. Директорія має бути новою. Dataset містить
36 дат, 102 IFGs і crop 32x32 з відкритого набору Fernandina. Expected arrays
отримані з pinned upstream kernel, а не з власної реалізації. Докладне
походження та regeneration protocol є у `ATTRIBUTION.md` fixture.

## Config для власних prepared даних

JSON конфігурація обов'язково задає reference pixel, reference epoch та
uncertainty policy. Значення reference мають бути обрані для конкретних даних.
Фіксований reference із Fernandina не є універсальним або фізично стабільним.

```json
{
  "reference_pixel": [16, 16],
  "reference_epoch": "2014-12-13",
  "uncertainty_mode": "residual_iid",
  "mask_policy": "auto",
  "component_policy": "same_reference",
  "coherence_min": 0.3,
  "tile_rows": 8,
  "store_residuals": true,
  "store_covariance": false
}
```

Цей приклад конкретно відповідає наданому реальному crop. `0.3` є зафіксованим
параметром regression, не універсальним порогом наукового приймання.

```powershell
insar-native-sbas run prepared.h5 --parameters parameters.json --output-dir results/run-001 --progress-json
insar-native-sbas verify results/run-001
insar-native-sbas export-csv results/run-001 --output results/trajectory-001.csv
insar-native-sbas export-mintpy results/run-001 --output-dir results/mintpy-profile-001
```

Для існуючого `ifgramStack.h5` додати `--input-format mintpy`. Встановлення
MintPy не потрібне: reader читає його файловий контракт без імпорту пакета.
Вхід має бути unreferenced prepared phase у заявленій конвенції; не слід
повторно подавати вже spatially referenced output як сирі IFGs.

За наявності ISCE layout можна обійти MintPy `load_data.py`:

```powershell
insar-native-sbas import-isce prepared-isce --crop 172 204 79 111 --wavelength-m 0.05546576 --phase-convention isce-reference-times-conjugate-secondary --output prepared.h5
```

Координати і wavelength у цій команді також належать тільки Fernandina.
Importer читає `merged/interferograms/YYYYMMDD_YYYYMMDD/` з `filt_fine.unw`,
`filt_fine.cor`, `filt_fine.unw.conncomp` і XML sidecars. Межі crop мають
формат `[y0,y1,x0,x1)`; читається не більше 2 млн IFG-pixel values за один
import. Це bounded prepared-raster bridge. Він не виконує TOPS coregistration,
interferogram formation або unwrapping. Для інших layouts потрібен окремий
перевірений adapter, який зберігає той самий native contract.

## Виклик з application worker

```python
from insar_monitor.processing.native_sbas_workflow import (
    NativeSBASConfig,
    run_native_sbas,
    verify_native_sbas_output,
    read_native_sbas_pixel,
)

parameters = NativeSBASConfig(
    reference_pixel=selected_reference_pixel,
    reference_epoch=selected_reference_epoch,
    uncertainty_mode="provided",
    store_covariance=True,
)
receipt = run_native_sbas(
    prepared_input_path,
    new_job_output_directory,
    config=parameters,
    progress=record_job_progress,
    cancel=job_cancel_event.is_set,
)
verified = verify_native_sbas_output(new_job_output_directory)
pixel = read_native_sbas_pixel(new_job_output_directory, row, column)
```

`provided` можна обрати тільки для входу з реально наданою covariance/variance,
яка описує target-minus-reference IFGs та прив'язана до того самого spatial
reference. Дані не отримують covariance з coherence автоматично. Якщо такого
входу немає, потрібна свідома політика `residual_iid` або `none`; її scope
записується в receipt.

У native product зберігаються metres та metres/year, LOS positive toward
satellite. Для відображення в mm числові значення й standard deviations
множаться на 1000, covariance на 1,000,000. LOS не можна підписувати як
вертикальний рух без окремого геометричного розкладання. `read_native_sbas_pixel`
повертає NumPy arrays; API serializer має перетворити масиви у списки, а
невизначені NaN у явні null, зберігаючи статус пікселя.

Важкі обчислення запускаються у worker/process, а не всередині HTTP handler.
Поточні PostgreSQL/queue contracts не замінюються локальним JSON. Native
`run.json` є receipt окремого calculation, не durable job registry.

### Completion, cancel і помилки

Завершений calculation має `run.json` зі `state=COMPLETED` і `native_sbas.h5` з
відповідним hash. `verify` перевіряє цілісність, schema, shapes, metadata та
локальність HDF5 storage. SHA-256 є перевіркою цілісності, а не цифровим підписом
або підтвердженням правдивості upstream вимірювань.

При failure/cancel можуть залишитися partial files та `incomplete.json`.
Їх не можна показувати як готовий product. Повторний запуск потребує нового
output directory; implicit overwrite і automatic resume відсутні. Callback
cancel опитується між bounded work units; hard process termination потребує
перевірки receipt після завершення процесу. CLI повертає 0 при завершеній
операції, 1 при runtime/input failure, 2 при argparse error і 130 при Ctrl+C.
`--progress-json` пише progress у stderr, фінальний receipt у stdout.

Вхід не змінюється. Верифікуються його hash до/після calculation, source masks,
reference validity, connectivity для кожного пікселя та задані limits.
Обмеження tile buffers не є OS-enforced process RSS limit; admission control
і контроль пам'яті процесу належать worker.

## Windows component без окремого Python у користувача

Build треба виконати на Windows. PyInstaller офіційно пакує interpreter і
залежності, але не є cross-compiler:
<https://pyinstaller.org/en/stable/>.

```powershell
python -m pip install ".[native-sbas,test]" pyinstaller==6.22.3
python scripts/build_native_sbas_bundle.py --output-dir work/native-sbas-windows-build
python scripts/check_native_sbas_regression.py --executable work/native-sbas-windows-build/dist/insar-native-sbas/insar-native-sbas.exe --output-dir work/native-sbas-windows-check
```

Програма-інсталятор має включити **всю** директорію
`dist/insar-native-sbas/`, зокрема `_internal/`, і запускати її `.exe` за
абсолютним шляхом через argument list, без shell. Окреме копіювання лише
`.exe` не відповідає `--onedir` build. Один installer може містити component,
GUI, application services та інші перевірені engines; ці внутрішні файли
не вимагають ручної установки користувачем.

Доданий `.github/workflows/native-sbas.yml` збирає Windows/Linux variants,
запускає mathematical/file tests та реальний regression через executable.
OS-labelled CI artifacts зберігають component і результати перевірок.
Наявність workflow у source не означає, що Windows job уже виконався.

Після успішного CI необхідна окрема перевірка на чистій підтримуваній Windows:
без встановлених Python/Conda/MATLAB/WSL, зі звичайним обліковим записом,
пробілами й Unicode у шляхах, cancellation і повторним запуском у нову
директорію. Підпис installer, upgrade/uninstall та end-to-end GUI flow
належать release інтеграції. У цьому handoff готового Windows installer немає.

## Що потрібно до scientific PASS

Numeric regression порівнює обчислення на однакових prepared observations.
Він не підтверджує геодезичну істину. Потрібні provenance реального processing,
правильна геометрія і часові labels, контроль phase ambiguities і застосованих
corrections, physical reference/ties, незалежні controls у тому самому scope,
обґрунтована covariance та наперед визначений acceptance protocol.

Native engine не вносить atmosphere, ionosphere, DEM-error, tides, orbital-ramp
або unwrapping corrections. Їхній порожній список у receipt є явним станом.
Повна temporal covariance одного пікселя не є joint covariance між пікселями:
перед `quality.py` не можна автоматично вважати spatial contrasts незалежними
або прирівнювати formal standard deviation до повної фізичної похибки.

Existing `quality.py`, `controls.py` і geodesy modules залишаються окремим
шаром. `COMPLETED`, `INTEGRITY_VERIFIED` та числовий збіг із MintPy не змінюють
`scientific_readiness=NOT_VALIDATED` на глобальний PASS.

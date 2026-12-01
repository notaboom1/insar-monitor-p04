# Корекції native SBAS: дані, формули та виконання

## Реалізована поведінка

`native_sbas_corrections.py` обчислює та застосовує явні поля поправок.
`native_sbas_corrections_cli.py` будує файл поправки з JSON-маніфесту та реальних
локальних NPZ/HDF5-входів. У normal application/API не імпортуються MintPy,
PyAPS, MATLAB або ISCE. Для припливної моделі потрібен окремий пакет
`pyTMD==3.1.0`, включений у desktop extra.

Підтримано:

| Метод builder | Реальна операція | Необхідні входи |
|---|---|---|
| `import-los-delay` | Імпорт уже обчисленої LOS-поправки | Підписані метри, маска, дати, точна прив'язка до сітки; NPZ або абсолютний MintPy/PyAPS `timeseries` HDF5 |
| `zenith` | Перетворення зенітної затримки в LOS | Реальне поле зенітної затримки та кут падіння |
| `ionosphere` | Двочастотне split-spectrum розділення | Дві розгорнуті фази, фактичні частоти, спільний datum і підтверджені цикли |
| `dem-error` | Спільна оцінка DEM-залишку та заданого часового базису деформації | Реальні IFG цільового стека, перпендикулярні бази, slant range, incidence, часовий базис |
| `orbital-ramp` | Оцінка площини або квадратичної поверхні на заданих стабільних контролях | Реальні IFG, метричні координати, явно задана стабільна маска та reference |
| `tides` | Тривимірні тверді земні припливи, проєкція на LOS | Точні UTC-моменти, геометрія станцій, Sun/Moon ECEF, UT1-UTC, TT-UT1 і tide system |

Відсутні входи дають `BLOCKED`. Нульове поле не створюється як заміна
відсутній атмосфері, іоносфері, геометрії або ефемеридам. Нуль може бути
справжнім результатом заданої моделі або тотожним self-reference контрастом.

## Знак, часовий і просторовий datum

Формат `insar-native-correction/1` зберігає **видиму LOS-складову, яку треба
відняти**, у метрах, додатний напрямок до супутника. Це не вертикальне
переміщення. Змішувати додатну дальномірну затримку і LOS-переміщення без
перетворення знака не можна.

Поле `epoch` має форму `(N,H,W)`. Для пари `i,j` та reference `r` reader
повертає:

\[
c_{ij}(p)=\{c_j(p)-c_j(r)\}-\{c_i(p)-c_i(r)\}.
\]

Поле `ifgram` має форму `(M,H,W)` і вже описує `secondary-minus-first`.
Reader виконує лише просторовий контраст. `SPATIAL_REFERENCE_APPLIED` та
`TEMPORAL_REFERENCE_APPLIED` є обов'язковими цілими 0/1. Уже просторово
референсоване поле має нуль у вказаному пікселі та приймається тільки для
того самого reference. Уже часово референсоване epoch-поле має нуль у
вказаній епосі; окреме повторне часове zeroing не виконується.

Цільовий стек, порядок дат, порядок пар і сітка зв'язані SHA256.
`correction_grid_id(target_sha256, shape)` означає точну сітку конкретного
файлу. Цей ідентифікатор не підтверджує правильність геолокації чи DEM.
Builder не виконує неявного ресемплінгу або часової інтерполяції.

`effect_id` зберігається в журналі застосування. Повторення того самого
файлу або ефекту блокується. Також блокується додавання двох моделей
одного фізичного сімейства під різними ідентифікаторами. Для тропосфери
`troposphere-dry` і `troposphere-wet` є окремими складовими; будь-який інший
troposphere ID вважається комбінованою поправкою та перекриває обидві.
Для `external_los` фізичну неперекривність різних ID має явно забезпечити
постачальник даних. Перейменування ефекту не доводить його незалежність.

## Невизначеність та кореляції

Потрібна одна з трьох явних декларацій:

- `unknown`: повна похибка поправки не задана.
- `estimated_from_observations`: поправка оцінена з тих самих спостережень.
- `independent_external_variance`: надані дисперсії зовнішніх полів;
  постачальник стверджує незалежність від InSAR-спостережень, інших
  застосованих поправок і між початковими зразками до вказаного
  референсування. Це припущення моделі, а не висновок із малого residual.

Для незалежних початкових epoch-помилок з дисперсіями `v_n(p)` дисперсія
просторового контрасту становить `v_n(p)+v_n(r)`. Для self-reference вона
тотожно нульова. З матрицею інцидентності `A` повна IFG-коваріація:

\[
C_c(p)=A\,\operatorname{diag}\{v_n(p)+v_n(r)\}\,A^T.
\]

Reader зберігає позадіагональні члени. Наприклад, пари `0-1` і `0-2`
мають спільну похибку епохи 0. Дисперсії часово референсованих epoch-полів
не можна оголосити незалежними: такі variance-only файли блокуються.
Для них потрібна повна часова коваріація, яка в цьому форматі не підміняється
діагоналлю. Значення поправки можна застосувати зі scope `unknown`.

`covariance_m2[window_y,window_x,M,M]` описує один піксель та всі його IFG.
Міжпіксельна залежність через спільний reference не експортується і явно
позначена. Просторове усереднення не може вважати ці пікселі незалежними.

Workflow додає незалежну повну коваріацію поправки до наявної повної
коваріації спостережень. Невідома або оцінена з тих самих даних поправка
не отримує нульової похибки: формальні `timeseriesStd`/`velocityStd`
приховуються з причиною `UNQUANTIFIED_CORRECTION_UNCERTAINTY`.
Координатний self-reference залишається тотожним нулем. Такий нуль не є
доказом стабільності точки.

## Запуск builder

Після встановлення пакета:

```bash
python -m insar_monitor.processing.native_sbas_corrections_cli manifest.json correction.h5
```

У bundled CLI той самий builder викликається командою `build-correction`
після її реєстрації у `native_sbas_cli`. Програмний entry point:

```python
from insar_monitor.processing.native_sbas_corrections_cli import build_correction_from_manifest
receipt = build_correction_from_manifest("manifest.json", "correction.h5")
```

Приклад повного маніфесту для **реально наявного архівного ERA5-продукту**.
Файл маніфесту розміщують у `work/native-sbas-real-benchmark/`; вихідний
`ERA5.h5` береться з дозволеної вибіркової екстракції Zenodo 5498198:

```json
{
  "schema": "insar-native-correction-build/1",
  "method": "import-los-delay",
  "target_stack": "../../tests/data/native_sbas_fernandina/crop.h5",
  "target_stack_sha256": "41faf356e2dd741f4d200b1df733679416606934e31c4f288dbbc590dd62763a",
  "input_file": "correction-inputs/ERA5.h5",
  "input_sha256": "73c7bc31602eaf90a0d8cb6fbf7987db6f2234854acb2ec996b23f37bb3e1ee8",
  "input_format": "mintpy_los_h5",
  "source_crop_yx": [172, 204, 79, 111],
  "grid_binding": "exact_target_grid",
  "domain": "epoch",
  "kind": "troposphere",
  "effect_id": "troposphere-total",
  "model": "Zenodo5498198_precomputed_PyAPS_ERA5_absolute_LOS_delay",
  "uncertainty": "unknown",
  "los_positive": "toward_satellite",
  "value_role": "contamination_to_subtract"
}
```

Builder перевіряє обидва SHA256. Шляхи інтерпретуються від каталогу
маніфесту. Наявний output не перезаписується. `max_working_bytes`
налаштовує фактичний ресурсний бюджет, за замовчуванням 256 MiB;
`max_input_bytes` обмежує розмір файлів. Це ресурсні межі, не пороги
наукової якості. NPZ читається без pickle; розпакований розмір та NPY
shape перевіряються до виділення масиву. HDF5 зовнішні посилання,
virtual/external storage, втратні фільтри та надмірні chunks блокуються.

### NPZ-поля за методом

Кожен NPZ містить `dates`, одновимірний масив рядків у точному порядку
цільових епох. `tides` потребує UTC-часів, наприклад ISO з `Z`, а не лише
дат. Для цільового `UTC_DATE` відповідні UTC-дні повинні збігатися.
Для імпортованих IFG-полів та split-spectrum також потрібен `pairs[M,2]`,
тотожний цільовому. Ключі масивів і одиниці:

| Метод | Масиви NPZ | Параметри маніфесту |
|---|---|---|
| `import-los-delay` | `values_m[K,H,W]`, `valid`; optional `variance_m2` | `domain`, `kind`, явні LOS sign/value role; optional `spatial_reference_pixel`, `temporal_reference_epoch` |
| `zenith` | `zenith_delay_m[N,H,W]`, `incidence_rad[H,W]` або той самий cube, `valid`; optional `variance_m2` | `domain=epoch`; explicit uncertainty |
| `ionosphere` | `low_phase_rad[M,H,W]`, `high_phase_rad`, `valid`, `pairs`; optional `phase_covariance_rad2[2,2]` або `[...,2,2]` | `low_frequency_hz`, `high_frequency_hz`, `center_frequency_hz`, `max_amplification`, `phase_convention=isce-reference-times-conjugate-secondary`, `ambiguity_status=common_unwrapped_cycles_verified` |
| `dem-error` | `perpendicular_baseline_m[N]` або `[N,H,W]`, `slant_range_m` scalar або `[H,W]`, `incidence_rad` scalar або `[H,W]`, `deformation_design[N,K]` | `domain=ifgram`, `spatial_reference_pixel`, `baseline_convention=g_equals_positive_bperp_over_range_sin_incidence`; optional `max_condition` |
| `orbital-ramp` | `x_m[H,W]`, `y_m[H,W]`, `stable_mask[H,W]` | `domain=ifgram`, `spatial_reference_pixel`; `order=1` або `2`, optional `max_condition` |
| `tides` | `longitude_deg[H,W]`, `latitude_deg`, `height_m`, `los_enu[H,W,3]`, `sun_ecef_m[N,3]`, `moon_ecef_m[N,3]`, `ut1_minus_utc_seconds[N]`, `tt_minus_ut1_seconds[N]` | `domain=epoch`, `tide_system=tide_free` або `mean_tide`, `uncertainty=unknown` |

Аргументи функцій з останньої колонки, крім загальних полів, передаються
в JSON-об'єкті `parameters`. Fitted DEM/ramp та ionosphere використовують
`uncertainty=estimated_from_observations`. DEM/ramp builder читає фактичні
спостереження з цільового стека, враховує `keep`, явну valid mask і
спільний із reference connected component. Невизначені DEM-фіти
позначаються невалідними з точними reason codes; вони не стають нулями.
Reference має бути валідним у всіх збережених IFG. Орбітальна stable mask
не підбирається за отриманим residual.

## Формули та межі інтерпретації

### Тропосфера

Для реальної додатної зенітної односторонньої надлишкової затримки `Z`:

\[
c_{LOS}=-Z/\cos\theta,\qquad v_{LOS}=v_Z/\cos^2\theta.
\]

Кут заданий у радіанах від локальної вертикалі. Геометрія в цій формулі
вважається фіксованою. Це secant mapping, а не інтеграція профілів ERA5
чи оцінка похибки інтерполяції. Уже LOS-проєктований `ERA5.h5` повторно
ділити на cosine не можна. CDS credentials/ліцензійні дії або автоматичне
завантаження GRIB не виконуються.

### Іоносфера

Для `phi(f)=a f+b/f` і `fL<f0<fH`:

\[
\phi_{iono}(f_0)=\frac{f_L f_H}{f_0(f_H^2-f_L^2)}
\{f_H\phi_L-f_L\phi_H\},\qquad
c_{LOS}=-\frac{c_{light}}{4\pi f_0}\phi_{iono}(f_0).
\]

Передані міжсмугові кореляції входять до `a^T C a`. Ліміт noise
amplification задає caller. Метод не розгортає фази, не вирішує невідомі
integer cycles і не доводить правильність `ambiguity_status`.

### DEM-залишок

Геометричний стовпець `g_n=Bperp_n/(R sin(theta))`. Прямі IFG-різниці
`g_j-g_i` спільно фітуються з різницями **заданого** часового базису.
Віднімається тільки DEM-складова. Константний epoch-стовпець після
різниць не містить інформації та спричиняє rank failure. Колінеарна з
базою деформація не може бути надійно розділена і не маскується як успіх.

Для GLS-оцінювача DEM `L_h` скоригована коваріація:

\[
C_{corrected}=(I-gL_h)C(I-gL_h)^T.
\]

Саме цей вираз використовує pixel API, коли передано повну вихідну
коваріацію. Результат умовний щодо фіксованої геометрії/часової моделі та
зазвичай сингулярний PSD. Його не можна передавати SPD-only inversion,
підмінивши діагоналлю або додавши noise floor. Builder експортує поле
як `estimated_from_observations`; workflow приховує невиправдані формальні
sigma. Корельована з baseline реальна деформація може змістити DEM-оцінку.

### Орбітальна поверхня

Фіт `[1,x,y]` або `[1,x,y,xy,x²,y²]` виконується тільки на заданій
стабільній масці. Координати нормалізуються для чисельної стійкості.
Потрібен повний rank і щонайменше один residual degree of freedom.
Віднімається `ramp(p)-ramp(reference)`, тому просторовий datum збережено.
Малий residual не доводить орбітальну природу сигналу: реальна просторова
деформація на хибно обраній масці також може бути видалена.

### Тверді земні припливи

Використовується public ECEF kernel `pyTMD.predict.solid_earth_tide`
версії 3.1.0. UTC переводиться в UT1 через надану поправку; окремо
передається TT-UT1. Потрібні фактичні Sun/Moon ECEF-вектори у метрах,
WGS84 ellipsoidal height і одиничний напрямок target-to-satellite ENU.
Усі три ECEF-компоненти повертаються в локальну геодезичну систему та
проєктуються на LOS. Радіальна компонента не видається за повну LOS.

Автоматичні approximate-ephemeris helpers pyTMD не використовуються:
вони можуть самостійно оновлювати leap-second дані та підставляти власну
часову модель. Supplied-input route перевірено тестами, які забороняють
мережеве з'єднання і time-table refresh/interpolation. Відсутні ефемериди
або EOP не замінюються нулями. Ocean loading, pole tides та atmospheric
loading є іншими фізичними ефектами та цією body-tide моделлю не обчислені.

## Виконані перевірки та незалежні межі

Тести містять аналітичні sign/scale інваріанти, повну корельовану
коваріацію, різні просторові вікна, temporal-reference блокування,
same-data DEM covariance, rank failures, незмінність масивів, path/HDF5/NPZ
та memory-budget перевірки. Реальні субсмугові фази або control-truth у
доступному Fernandina архіві не були підмінені синтетикою.

`tests/data/native_sbas_corrections/` містить справжній 36-епоховий
32×32 crop архівного ERA5 LOS-продукту. Ліцензія CC BY 4.0, автори Zhang
Yunjun і Falk Amelung, Zenodo 5498198. Crop той самий, що був раніше
зафіксований за validity/coherence, до порівняння результатів.
Незалежний чотирикінцевий вираз дає рівно ті самі поправки. Це перевірка
обчислень і походження даних, а не фізичної точності ERA5.

Окремий IERS DEHANTTIDEINEL reference case з опублікованими station,
Sun/Moon vectors і ECEF displacement перевіряє припливний адаптер.
На цьому одному випадку pyTMD відрізняється від старого IERS вектора
менш ніж на `3.46e-5 m`; тестовий чисельний допуск `1e-4 m`.
Це не заявлена глобальна точність моделі або вимірювань InSAR.

## Первинні джерела

- [Fattahi & Amelung, 2013, DEM Error Correction in InSAR Time Series](https://doi.org/10.1109/TGRS.2012.2227761).
- [MintPy DEM methodology and limitations](https://github.com/insarlab/MintPy/wiki/DEM).
- [Gomba et al., 2016, split-spectrum method, DLR record](https://elib.dlr.de/99275/).
- [Jolivet et al., 2011, global meteorological reanalysis correction](https://doi.org/10.1029/2011GL048757).
- [PyAPS project and method references](https://github.com/insarlab/PyAPS).
- [IERS Conventions 2010, chapter 7](https://iers-conventions.obspm.fr/chapter7.php).
- [pyTMD solid Earth tide model](https://pytmd.readthedocs.io/en/stable/api_reference/predict/solid_earth.html).
- [pyTMD MIT license](https://github.com/pyTMD/pyTMD/blob/main/LICENSE).
- [CNES PATRIUS IERS reference vectors](https://patrius.cnes.fr/index.php?action=mpdf&title=User_Manual_4.0_Environment_Models).
- [Fernandina processed dataset and licence](https://doi.org/10.5281/zenodo.5498198).

Scientific readiness не підвищується автоматично після жодної з цих
операцій. Поля поправок, numerical agreement і фізична незалежна
валідація мають різний доказовий scope.

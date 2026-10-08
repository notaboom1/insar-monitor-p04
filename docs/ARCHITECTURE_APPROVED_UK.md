# InSAR Monitor: технічна архітектура та план реалізації

Версія 0.1. Дата перевірки зовнішньої документації: 7 жовтня 2026 року.

Цей документ відокремлює: підтверджені можливості сторонніх компонентів [Sxx], запропоновану архітектуру і фактично реалізоване ядро M0. Повний реєстр первинних джерел: «Реєстр зовнішніх джерел» наприкінці цього документа. M0 не є готовим вимірювальним продуктом; стан перевірок наведено у «Стан валідації M0» наприкінці цього документа.

## 0. Рішення та незмінні правила

Для основної класичної реалізації обирається ланцюжок **ASF bursts -> burst2safe -> ISCE2 topsStack -> StaMPS для PS або MintPy для SBAS -> власний геодезичний шар**. CDSE burst on-demand є резервним незалежним каналом отримання даних. Публічний HyP3 є опційним постачальником парних інтерферограм, а не універсальним InSAR engine продукту.

Це не твердження про готову сумісність усієї системи. Потрібні окремі integration gates на burst SAFE, coregistration, ISCE2-to-StaMPS bridge і часових рядах. Офіційна таблиця burst2safe підтверджує тестування ISCE2; SNAP у ній не позначений перевіреним. [S04]

Первинний продукт кожного orbit stack - LOS у відомому просторово-часовому datum. Вертикаль визначається тільки за описаною моделлю геометрії. Дві LOS-геометрії не дають незалежного 3D-розв'язку. Внутрішня узгодженість reference не доводить її фізичної нерухомості. Немає правила «додатне значення = помилка». Немає автоматичного приховування невизначеності, gap filling без маркування або генерації точок замість реальної обробки.

## A. System architecture

### A1. Розділення компонентів

```text
React / Next.js
  AOI editor, map, layer controls, time series, job review
                    |
             FastAPI control plane
                    |
     PostgreSQL/PostGIS + immutable run manifests
                    |
          scheduler / durable job queue
                    |
   +----------------+------------------+-------------------+
   |                |                  |                   |
Acquisition     ISCE2 workers       StaMPS/MintPy      Geodesy workers
ASF / CDSE      coregistration      phase/time series reference, E/U, QA
   |                |                  |                   |
   +----------------+------------------+-------------------+
                    |
        S3-compatible object storage + local NVMe scratch
                    |
          publishing / tiles / downloads
                    |
        separate forecasting workers, versioned inputs
```

Control plane починається як модульний моноліт Python, не як набір десятків мікросервісів. CPU-heavy processing ніколи не виконується всередині HTTP request. Для черги пропонуються Celery/RabbitMQ; статус і залежності зберігаються в PostgreSQL, а не лише в broker/result backend. На MVP один host може містити всі служби, але процесори залишаються окремими контейнерами.

Модулі control plane: projects, AOI, catalogue, acquisition planning, processing plans, execution state, artifacts, geodetic references, control observations, quality, publication. Processor adapters отримують immutable JSON manifest, запускають конкретний образ і повертають artifacts manifest; вони не модифікують бізнес-таблиці довільними SQL-запитами.

Планові API: `/projects`, `/catalogue/search`, `/plans`, `/runs`, `/runs/{id}/events`, `/runs/{id}/cancel`, `/references`, `/controls`, `/products`, `/points/{id}/series`, `/exports`. У M0 реалізовано тільки endpoints, перелічені в README; не слід плутати проєктний контракт із вже доступним API.

### A2. Стан виконання та відтворюваність

Job state machine: DRAFT -> DISCOVERING -> PLANNED -> VALIDATING_INPUTS -> ACQUIRING -> PROCESSING -> SCIENCE_QA -> READY / READY_WITH_WARNINGS. Окремі кінцеві стани: FAILED, CANCELLED, REFERENCE_UNRESOLVED, GEOMETRY_INSUFFICIENT. Факт exit code 0 не переводить продукт у READY без перевірки артефактів і science gates.

Черга працює за припущенням повторної доставки завдань. Ідемпотентність забезпечує ключ `hash(inputs + checksums + parameters + engine digest + schema version)`. Worker бере SQL lease, пише результат у temporary prefix, перевіряє його, атомарно реєструє manifest. Повторний запуск може використати тільки повний сумісний checkpoint. Закінчення lease не означає автоматично, що великий процес можна дублювати: supervisor перевіряє стан контейнера.

Зберігаються native inputs/outputs, точні команди, stdout/stderr, exit codes, peak RSS, витрачений scratch, build digest, source commit, версії DEM/orbits/APS, accepted/rejected acquisitions, параметри masks/network/unwrapping/reference. Новий reference version створює новий derived product, не переписує попередній LOS. Вибір master image і вибір geodetic reference - різні поля.

### A3. Дані та сховище

PostGIS зберігає проєкти, AOI, footprints, spatial cells, point indexes, reference geometries, controls, hotspots і metadata. Повні point x epoch arrays не розкладаються на мільярди рядків OLTP-бази.

Object storage містить immutable bursts/SAFE, орбіти/DEM, native ISCE/StaMPS/MintPy artifacts, chunked numeric arrays, derived maps, quality masks і export bundles. Native HDF5 зберігається для відтворення; для вибіркового читання часових рядів пропонується окремий version-pinned chunked format, наприклад Zarr. COG використовується для вже геокодованих карт, GeoParquet/Parquet - для каталогів точок і batch-аналітики. Raw complex SLC не підмінюється звичайним map COG.

Планові сутності: `project`, `aoi_version`, `acquisition`, `burst_asset`, `stack`, `interferogram_pair`, `processing_run`, `artifact`, `reference_solution`, `control_observation`, `observation_support`, `quality_report`, `deformation_product`, `hotspot`, `forecast_run`.

Мінімальний контракт deformation product:

```yaml
schema_version: 1
quantity: LOS | UP | EAST
unit: m
positive_direction: towards_satellite | up | east
crs_xy: explicit CRS identifier / WKT
height_datum: explicit ellipsoidal / orthometric definition
reference_frame: named frame or INTERNAL_RELATIVE
reference_solution_id: immutable identifier
reference_epoch_utc: explicit date
time_axis_kind: OBSERVED | MODEL_EVALUATED
spatial_support_id: point or compatible aggregation cell
engine_run_id: immutable identifier
north_model: fixed_zero | external_timeseries | bounded_prior
uncertainty_scope: conditional | externally_calibrated
mask_reason_codes: explicit codes, never implicit zero
```

Для velocity unit буде m/year і окремо зберігатимуться interval/model/time basis. У UI міліметри - тільки формат відображення. Незалежні A/D dates зберігаються як фактичні timestamps; одна дата в таблиці не означає, що обидва супутникові проходи відбулися цього дня.

### A4. Deployment і безпека

Локальний режим: web/API та workers на одному Linux host. Workstation: ті самі образи з локальним NVMe. Cloud: API окремо, Linux workers поруч зі сховищем, object storage; алгоритми не змінюються між режимами. Windows-оболонка може працювати через браузер і WSL2/віддалений worker. Підтримку ARM для важких рушіїв слід підтверджувати окремо, а не припускати з працездатності frontend.

Production prerequisites: OIDC, project-level authorization, signed short-lived download URLs, TLS, secrets store, tenant-separated scratch, quota admission, CPU/RAM/disk limits, cancellation, audit log, retention policy. EO credentials не входять до manifests. KML/XML парсяться без external entities. User-provided URLs не завантажуються довільно: provider host allowlist захищає від SSRF. Redirects не повинні передавати bearer tokens на сторонні hosts. У download-коді не допускається `verify=False`.

## B. Processing pipeline

### B1. AOI, покриття і orbit stacks

Розділяються target AOI, reference-search AOI і processing AOI. Processing AOI охоплює target, потенційну reference, halo фільтрів/геокодування і потрібні burst-overlap regions. Буфер 5 км у M0 - приклад початкового пошуку, не універсальне геодезичне правило. Якщо стабільного оточення не знайдено, система пропонує розширення з новою оцінкою обсягу; вона не завантажує цілу сцену потай.

Пошук SLC показує доступні сцени; burst-пошук визначає реальні assets. Стек формується окремо для direction, relative orbit, mode, polarization, сумісного swath/burst layout. Різні relative orbits не coregister разом як один стек. S1A/B/C acquisitions можуть потрапити до кандидата за сумісної геометрії, але сумісність платформ/IPF перевіряється processor gate, а не лише рядком relative orbit.

Slices одного acquisition не рахуються окремими датами. Дублікати processing versions відбираються детерміновано зі збереженням відкинутих IDs. Для кожної дати перевіряються fullBurstID layout, часовий span, континуальність, валідні samples, поляризація, metadata/orbits. Неповні epochs не «виправляються» прихованим звуженням AOI. Допускаються: явне виключення дати, розбиття на сумісні sub-stacks або новий план покриття.

Обрізаний API-пошук не придатний для остаточного плану. M0 запитує один додатковий результат і блокує план, якщо спрацював ліміт. Перед реальною багаторічною обробкою потрібна також звірка повноти каталогу за датами/провайдерами.

### B2. Спільний SLC frontend

1. Отримати complex bursts і всі потрібні annotations/manifest. Верифікувати checksums та поляризацію.
2. Підготувати precise orbits, DEM, водні/геометричні masks. Висотний datum DEM узгодити з engine: orthometric H не підставляти як ellipsoidal h; за потрібної моделі геоїда h = H + N.
3. Вибрати master за геометрією, часовою позицією та придатністю, а не довільно першу дату.
4. Виконати geometry-based coregistration і TOPS refinement/ESD або NESD з потрібними overlaps. Deramp/resample/reramp і handling Doppler виконуються SAR engine, не generic image resize.
5. Перевірити coregistration residuals, valid samples, burst boundaries, black-fill, ramp artifacts. Погана co-registration блокує phase/time-series products.
6. Зберегти coregistered full-resolution SLC для PS; окремо робити multilooked IFG для SBAS. Повторно завантажувати ті самі bursts для іншого методу не потрібно.

Це відповідає призначенню topsStack і його NESD/SLC/IFG workflows. Конкретний сумісний образ підлягає інтеграційній перевірці. [S11, S12]

### B3. PS-InSAR

Для класичного PS використовується ISCE2 merged coregistered full-resolution SLC -> підготовка StaMPS input -> amplitude dispersion candidates -> оцінка phase stability -> selection/weeding -> phase/look-angle error treatment -> spatial/temporal unwrapping -> residual spatially correlated corrections -> LOS time series/velocity -> геокодування/QA.

Не кожен PS candidate стає прийнятим PS. Швидкий рух не означає погану якість, а низька амплітудна дисперсія не доводить стабільність ґрунту. Послідовність APS/DEM/phase corrections прив'язується до фактичного алгоритму StaMPS, а не штучно зводиться до одного кроку перед unwrapping. [S15, S16]

Практичний інтеграційний ризик: `make_single_reference_stack_isce` існує, але гілка `source_data=slc_stack_burst` не завершена. Планується `source_data=slc_stack` для **merged** coregistered SLC, геометрії та baseline grids. Raw bursts безпосередньо до цього мосту не передаються. Contrib script вимагає окремого acceptance test, включно з перевіркою змін sidecar files. [S13, S14]

StaMPS потребує MATLAB-орієнтованого workflow та зовнішніх compiled tools. У deployment plan треба передбачити відповідне середовище й перевірку ліцензійного режиму; «усе повністю безкоштовне й готове до будь-якого SaaS» тут не обіцяється. [S15]

### B4. SBAS

Coregistered SLC -> actual perpendicular/temporal baselines -> redundant small-baseline graph -> wrapped differential IFG -> coherence/filtering -> masks -> unwrapping -> connected components/closure QA -> MintPy input -> inversion -> corrections/QA -> LOS time series/velocity.

MintPy приймає стек підготовлених розгорнутих інтерферограм і геометрію, не замінює raw-SLC processor. [S17]

Базова SBAS policy може починатися з 48 днів/150 м, але це **приклад налаштування**, не гарантована оптимальність. Пороги визначаються coverage, seasonality, observed coherence і геометрією. Зв'язності графа недостатньо: потрібні redundant edges/cycles для перевірок. Після masking перевіряється вже per-pixel/per-component graph. Ізольовані temporal components не зшиваються довільними offsets.

Фільтрація і multilooking задають реальну просторову support/resolution. Фінальний растр 10 м не означає незалежні вимірювання кожні 10 м. Coherence і valid-pixel masks зберігаються разом із роздільністю, looks і filter parameters.

APS корекції, наприклад ERA5/PyAPS, мають окремі версії та QC. Автоматичне прибирання площини або low-frequency signal може знищити справжню регіональну деформацію. Зберігаються pre/post-correction продукти, а рішення перевіряється за незалежними controls, а не за «пласкішою» картою. [S20, S28]

### B5. AUTO

AUTO не вирішує PS/SBAS тільки за land-cover або кількістю дат. Після metadata screening запускається обмежений spatial/temporal pilot: amplitude dispersion, PS candidates density, coherence distributions, connected unwrapping area, temporal redundancy, валідна частка target і reference, очікуваний ресурс.

Якщо один метод явно кращий за наперед заданими coverage/quality gates, система рекомендує його із поясненням. За достатніх ресурсів порівнюються обидва. Коли дані непридатні, відповідь - недостатнє покриття/якість, а не примусовий вибір методу. Статус AUTO не означає, що методи можна змішувати без common-support validation.

## C. Technology selection

| Компонент | Роль | Рішення і обмеження |
|---|---|---|
| ISCE2 topsStack | TOPS coregistration, SLC/IFG workflows | Основний класичний frontend; окремий Linux image, CPU достатньо для базової гілки. [S11, S12] |
| StaMPS | Класичний PS/SB phase processing | Основний classic PS backend; MATLAB/C++/SNAPHU dependencies; bridge треба перевірити. [S13-S16] |
| MintPy | Time-series inversion та corrections | Основний SBAS time-series backend; не raw-SLC чи автоматичний classic PS engine. [S17, S18] |
| SNAP | Preprocessing і StaMPS export | Альтернативний/reference workflow; не первинний burst2safe path без validation. [S04, S23] |
| ISCE3 | Сучасна модульна SAR бібліотека | Перспективна окрема гілка, не механічна заміна всіх topsStack commands. [S21] |
| Dolphin | PS/DS phase linking | Майбутня без-MATLAB гілка з pre-coregistered SLC; не називати тотожною класичному StaMPS-PS. [S22] |
| GMTSAR | Альтернативний SAR processor | Придатний для окремого adapter/benchmark; не додавати паралельно без потреби. [S24] |
| PyRate | Time series із підготовлених IFG | Не обраний для нового ядра; перевірений репозиторій archived. [S25] |

Образи core API, ISCE2, MintPy і StaMPS не мають спільного dependency environment. API Python не визначає Python/бібліотеки engine-контейнерів. Ліцензії самих packages та умови сторонніх залежностей перевіряються перед розповсюдженням; відкритий репозиторій сам собою не є production SLA.

## D. Реальне отримання даних та ранній crop

### D1. Основний шлях ASF

Публічний ASF catalog має окремий dataset SLC-BURST, фільтри orbit/direction/time/polarization і fullBurstID. Python SDK підтримує paginated search; `groupID` зв'язує products одного acquisition, а burst download URL/metadata можна брати з результатів. Це шлях адаптера M0. [S02, S03]

Низькорівневий Burst Extractor має документований endpoint:

```text
GET https://sentinel1-burst.asf.alaska.edu/{granule}/{subswath}/{polarization}/{burst_index}.{file_type}
```

`granule` - parent SLC identifier, `burst_index` - індекс від нуля всередині swath, **не fullBurstID**. Підтримуються xml/tiff/zip. Worker має обробляти 202 як підготовку, 307 як redirect до готового файлу, обмежені повтори/таймаути, Earthdata auth. [S01]

Продукт не обіцяє довільний polygon crop до рівно 10 x 10 км на стороні ASF. Він отримує мінімальний **допустимий набір bursts**, зазвичай більший за target. TIFF повинен залишатись complex SLC на radar grid з фазою; GRD/RTC не є заміною. [S30]

Для classical frontend `burst2safe` збирає сумісний SAFE subset. У плані мають бути однакові burst identifiers по датах та потрібний контекст. У поточній compatibility table ISCE2 перевірено, ISCE3/s1-reader потребує `--all-anns`, SNAP/GMTSAR не позначені перевіреними. [S04]

### D2. CDSE - реальна альтернатива

CDSE також має burst catalog, зокрема `/odata/v1/Bursts`. Документований on-demand request використовує **UUID знайденого burst**, а не ASF fullBurstID:

```text
POST https://catalogue.dataspace.copernicus.eu/odata/v1/Bursts({uuid})/$value
Authorization: Bearer <CDSE access token>
```

Отриманий ZIP проходить наявну перевірку identity, manifest, annotations та complex TIFF через `validate-burst-archive`; адаптер реалізовано як окремий резервний провайдер з явною авторизацією. Це структурна перевірка, не наукове підтвердження. [S06, S07]

### D3. HyP3 та fallback

HyP3 `INSAR_ISCE_MULTI_BURST` створює парні InSAR products з matched burst inputs, має документовані обмеження count/polarization/layout. Він може замінити pair-processing worker у SBAS, але не виконує автоматично повний StaMPS-PS або фінальну геодезичну reference/ASC-DESC інверсію. [S08, S09]

Публічність HyP3 jobs/results і retention є суттєвими для комерційних AOI. Такий backend вимкнений за замовчуванням для confidential projects. [S10]

Fallback order: ASF burst -> CDSE burst -> перевірений provider-supported S3 extractor -> явно погоджений cloud worker, який тимчасово читає повну SLC біля сховища та зберігає subset. Full scene на сервері не означає full scene на laptop, але це все одно I/O/storage cost, який треба показати.

HTTP Range сам по собі не робить довільний complex crop: реальна економія залежить від ZIP/TIFF layout, strips/tiles і metadata. Немає універсального endpoint `/crop?polygon=...`, який можна вигадати. Власний range extractor приймається тільки після порівняння комплексних samples із повною сценою.

Cache key задається burst ID + acquisition/product version + polarization + checksum, а не AOI. Перекриття проєктів тоді не подвоює download. Зміна reference в межах уже завантаженого processing AOI не потребує нового raw download.

## E. Reference network

### E1. Спочатку правильне визначення стабільності

InSAR дає відносні величини: для будь-якого спільного c(t) внутрішні різниці між d_i(t) і d_i(t)+c(t) однакові. Тому мережа, яка рухається як одне ціле, може бути ідеально узгодженою. Прив'язка до зовнішньої системи потребує додаткових спостережень і коректної колокації. [S26, S27]

У продукті є три різні статуси: INTERNAL_CONSENSUS_ONLY; EXTERNALLY_TIED; REFERENCE_UNRESOLVED. Навіть EXTERNALLY_TIED означає відому рамку/модель з uncertainty, а не математично нульову похибку control point.

Критерій «швидкість близька до нуля» не використовується для доказу стабільності після того, як цю ж мережу обнулили. Він допустимий щодо незалежного зовнішнього datum або як явно позначена слабка prior assumption. Якщо доступна тільки внутрішня мережа, її середня абсолютна швидкість має бути unknown, не штучні 0.00 мм/рік.

### E2. Двоетапний вибір

Спочатку engine створює LOS із computational reference. Потім окремий geodesy stage аналізує candidates і визначає кінцевий datum. Computational reference не є автоматично фізично стабільною.

Спочатку застосовуються hard masks: invalid/layover/shadow, water/непридатна поверхня, неузгоджені unwrapping components, відсутність observations, відомі deforming areas, несумісні physical supports. Параметри amplitude/coherence визначають надійність фазового вимірювання, не геологічну стабільність.

Далі candidates групуються у компактні області. Для кожної оцінюються differential time series d_i-d_j, robust residuals після спільної моделі, диференціальні швидкості, jumps, локальні gradients, часовий coverage, просторова незалежність reflectors. Спільна median trend не сприймається як доказ спокою. Reference на одному даху з багатьма pixels не перетворюється на десятки незалежних опор.

Налаштовуваний score після hard gates:

```text
S = 100 * (w_coh*q_coh + w_amp*q_amp + w_res*q_res
           + w_diff*q_differential_velocity + w_space*q_spatial_support)
          / sum(w)
```

Це internal consistency score, не calibrated probability. Ваги, нормування і пороги versioned. В M0 є консервативний приклад policy, не універсальні стандарти PS stability. Максимізація score не може обходити зовнішні deformation masks чи невизначений datum.

### E3. Estimator і прив'язка

Для первинної версії рекомендована **weighted median з обмеженою вагою однієї точки**. Типовий cap 0.2 є проєктним вибором; потрібна достатня кількість позитивних ваг. Звичайна median - контрольний варіант без ваг. Trimmed mean дає іншу ефективність при чистих даних, але більш залежить від trimming. Huber M-estimator корисний як альтернативний оцінювач після калібрування scale. RANSAC доречніший для просторової/трендової моделі, robust PCA - для аналізу common modes, але жоден не визначає абсолютний нуль автоматично.

```text
R(t) = weighted_median(d_j(t), capped_w_j)
d_relative_i(t) = d_i(t) - R(t)
```

Membership фіксується на версію reference. Якщо кількості валідних points на epoch недостатньо, результат missing; склад мережі не змінюється потай. Production algorithm може дозволяти missing data лише з перевіреною процедурою common-mode estimation/transition. M0 selection навмисно вимагає full temporal coverage, щоб уникнути непомітних reference steps.

Для uncertainty:

```text
C_relative = C_point + C_reference - C_point,reference - C_reference,point
```

Розкид PS усередині мережі не дорівнює σ_reference. Spatially correlated APS та спільний рух не усуваються як 1/sqrt(N). Для production оцінюються просторово-часові covariances, block bootstrap по epochs/просторових clusters і systematic allowance на підставі незалежного benchmark. M0 обчислює сам covariance identity та within-network MAD, але не оцінює ці невідомі коваріації з raw InSAR. [S27, S28]

### E4. Перевірка, заміна та зовнішні controls

Перевірки: temporal hold-out; leave-one-point-out; leave-one-physical-cluster-out; порівняння кількох reference regions у початковому спільному datum; зовнішні GNSS/leveling, не використані для selection. M0 hold-out є internal screening, не незалежним сертифікаційним набором: вибір серед багатьох candidates за тими ж даними може бути оптимістичним.

При disagreement не слід обнуляти кожну альтернативну мережу і порівнювати нулі. Спочатку оцінюється різниця R_A(t)-R_B(t). Невизначеність зростає, пропонується розширення reference-search AOI або зовнішній datum. Пошук альтернативи не має завершуватися просто тоді, коли картинка стала «стабільною».

GNSS import містить frame/epoch, E/N/U, units, covariance, antenna/reference changes, observation dates, support location. Leveling import містить benchmark relationships, vertical datum і covariance. Roof PS та ground benchmark не вважаються однаковою точкою без аргументованої collocation model. GNSS проєктується на LOS перед порівнянням. Частина controls залишається тільки для незалежної валідації. [S26, S29]

## F. ASC/DESC -> East/Up

### F1. Конвенції та рівняння

Внутрішні координати: E - схід, N - північ, U - вгору. LOS додатний у бік супутника. Для engine outputs з іншими phase/date conventions adapter явно конвертує знаки; приклад MintPy displacement convention документований окремо. [S18]

Використовуються unit vectors від ground до satellite у локальному ENU. Надається перевага per-pixel vectors з geometry. Якщо використані incidence θ від ellipsoidal up і flight heading α clockwise від geographic north для right-looking sensor:

```text
l_E = -sin(θ) cos(α)
l_N =  sin(θ) sin(α)
l_U =  cos(θ)
d_LOS = l_E E + l_N N + l_U U
```

Не підставляти radar look azimuth замість flight heading; не змішувати radians/degrees, clockwise/counterclockwise або terrain local-incidence з θ в цьому рівнянні. Наявність однойменного `heading` у різних processors не гарантує однакової конвенції. [S19]

За заданої N-моделі:

```text
y = [d_ASC, d_DESC]^T - [l_N,ASC, l_N,DESC]^T * N_0
A = [[l_E,ASC, l_U,ASC], [l_E,DESC, l_U,DESC]]
x = [E, U]^T = (A^T C_y^-1 A)^-1 A^T C_y^-1 y
C_x,conditional = (A^T C_y^-1 A)^-1
```

Реалізація M0 використовує Cholesky whitening і SVD, не нестійке явне matrix inverse. Перевіряються rank, singular values, condition number, SPD covariance і norms LOS vectors. З двома observations та двома unknowns residual degrees of freedom дорівнює нулю; нульовий residual не є доказом правильності.

Вплив невідомого N:

```text
H = (A^T C_y^-1 A)^-1 A^T C_y^-1
b_N = H * l_N
bias_EU = b_N * (N_true - N_0)
C_x = C_x,conditional + b_N * b_N^T * sigma_N^2
```

Остання формула передбачає незалежність N prior від LOS errors. За спільних джерел додаються cross-covariances. Якщо sigma_N невідома, uncertainty позначається умовною, а не «повною ±». Аналогічні рівняння працюють для velocities за узгодженого interval/model.

Одна LOS-геометрія не визначає vertical загалом. U = LOS/cos(θ) допустиме тільки за оголошеної E=N=0 assumption з обґрунтуванням. Product name тоді `UP_ASSUMING_ZERO_HORIZONTAL`, а не виміряна незалежна вертикаль.

### F2. Просторове, часове і datum суміщення

A/D часто спостерігають різні reflectors. Nearest PS pairing без перевірки building/fault/deformation gradient може створити вигаданий E/U сигнал. Планується суміщення на спільних cells з контролем дистанції, coverage, local homogeneity та effective spatial support. Несумісні cells стають NoData. Наземні контрольні точки і геометрія support допомагають обмежити помилку, але не гарантують її зникнення. [S29]

Обидві геометрії повинні мати спільний фізичний datum: узгоджену reference область/модель у її підтримуваних зонах або проєкції зовнішнього ENU reference. Незалежно «найстабільніша» ASC точка і «найстабільніша» DESC точка не гарантують спільного нуля.

Першим E/U продуктом має бути velocity за спільний observation interval та однакову temporal model. Всі коефіцієнти і їх covariance оцінюються на цьому інтервалі, а не береться ASC за 2016-2026 і DESC за 2021-2026.

Для displacement time series просте з'єднання найближчих дат не вважається точним. Планується joint temporal model за фактичними датами:

```text
d_k(t_k) = l_E,k * sum_q a_q B_q(t_k)
         + l_U,k * sum_q b_q B_q(t_k)
         + l_N,k * N(t_k) + epsilon_k
```

Фіксуються common t0 і gauge, перевіряється rank temporal design matrix, задається regularization/temporal bandwidth. Можливі piecewise linear basis, seasonality, окремі event knots. Результат позначається MODEL_EVALUATED, якщо дата не має одночасних observations. У проміжках без спостережень uncertainty зростає; extrapolation або smoothing через невідомий стрибок не робиться потай. Цей temporal/spatial harmonizer у M0 не реалізовано.

## G. Quality, результати і forecasting

### G1. Карта та часові ряди

Плановий frontend: AOI drawing/import, catalogue coverage summary, resource plan, метод/поляризація/орбіти, job log, reference review, layer map і point/cell time series. MapLibre/deck.gl пропонуються для взаємодії; карта не завантажує мільйони PS як один GeoJSON response. Basemap imagery використовується лише за належними умовами провайдера.

Layers: original signed ASC/DESC LOS, Up/East, velocity, displacement at epoch, PS density/SBAS coverage, coherence, reference points/area, uncertainty, masks/hotspots. PS click показує фактичні dates, flags, reference version і окремо modeled E/U dates. Експорт GeoJSON/KML/GeoPackage/CSV має містити quantity, units, datum і quality; формат Google Maps не перетворює LOS на vertical.

U>0 означає uplift у прийнятій моделі, U<0 - subsidence. Позитивний LOS може також бути горизонтальним рухом до супутника. Subsidence-only/uplift-only є фільтрами derived view. Native signed arrays immutable; zero і NoData різні.

### G2. Quality та uncertainty

Кожен продукт містить coverage, observation count, coherence/amplitude quality, unwrapping components, closure flags, geometry conditioning, reference status, correction versions, formal covariance, scope/exclusions uncertainty, validation status. `HIGH` допускається лише за каліброваними правилами, не просто coherence > 0.9.

Виведення на кшталт «-37 ± 4 мм» потребує значення ±: 1σ чи 95% interval, conditional чи externally calibrated uncertainty, interval і datum. Значення 1.96σ для 95% використовують лише за відповідної статистичної моделі. Систематичні похибки не стають Gaussian автоматично. Coherence сама по собі не дає повної вимірювальної точності. [S28]

Hotspots формуються за physical threshold, uncertainty, temporal persistence і valid spatial support. Для осідання можна вимагати, щоб верхня межа velocity interval була нижча за -v_threshold. Для «stable» потрібне підтвердження, що interval лежить усередині заданої tolerance, а не просто відсутність statistical significance. Unknown не позначається stable. Площа визначається за валідними cells; convex hull рідких PS не є достовірною площею суцільного осідання.

### G3. Forecasting

Forecasting читає тільки immutable geodetically accepted products і має окремий API/worker/model registry. Перші моделі: persistence, linear trend, Kalman; далі ARIMA, SVR, Random Forest, XGBoost, LSTM, GRU, TCN, Transformer як plugin interfaces, а не mandatory production models.

Потрібні rolling-origin evaluation, однакові horizon/date rules, prediction intervals, missing/gap/event flags, порівняння з persistence. Малі часові ряди не є автоматично достатніми для deep learning. Важливо перевіряти leakage через сам InSAR preprocessing: ряд, переоцінений з усіма майбутніми acquisitions, може вже містити інформацію з майбутнього в історичних оцінках. Для строгого operational benchmark потрібні data vintages або prefix-only processing.

Прогноз не виправляє погану reference, невідому N-компоненту або неправильно розгорнуту фазу. Forecast products ніколи не перезаписують measured LOS.

## H. Ресурси, MVP і acceptance gates

### H1. Орієнтовне обладнання

Це стартові **інженерні оцінки, не benchmark**. Обсяг залежить від burst dimensions, dates, pair network, looks, patches, reference buffer та числа паралельних процесів.

| Завдання | Стартова конфігурація для вимірювання фактичного споживання |
|---|---|
| API/catalogue/plans | 2-4 vCPU, 4-8 GB RAM; без GPU |
| Один pair/невеликий SLC integration test | 8-16 CPU, 32-64 GB RAM, локальний SSD |
| 30-60 epochs, 2-4 bursts на orbit, sequential stack | 16-32 CPU, 64-128 GB RAM, 0.5-2 TB NVMe scratch budget |
| Більший AOI/багаторічний стек | Збільшення scratch або spatial/temporal partitioning після profiling; не необмежена parallelism |
| Optional modern GPU branch | Окремий benchmark Dolphin/ISCE3; GPU не обов'язковий для базового ISCE2/StaMPS/MintPy ланцюжка |

Raw memory/storage estimate: `epochs * bursts * samples_per_burst * bytes_per_complex_sample`. Для native complex int16 I/Q це 4 bytes/sample; після complex64 processing - 8. [S30]

Ілюстративний, не виміряний приклад: 40 epochs * 2 bursts * 40 млн samples * 4 bytes = 12.8 GB raw payload на одну геометрію; complex64 копія - 25.6 GB. Це без упаковки, annotations, halo, geometry rasters, interferograms, masks і temporary artifacts. Дві геометрії та кілька одночасних копій значно збільшують потребу. Точна оцінка формується з реальних dimensions/bytes і пробного вимірювання peak disk/RSS.

Scheduler обмежує одночасні jobs за RAM/scratch, а не лише CPU. GUI має показувати known/unknown download bytes і не рекламувати фіксовану економію у відсотках без вимірювання.

### H2. Етапи продукту

**M0 - виконаний інкремент.** Код математичних primitives, reference internal screening, ASF catalogue adapter, burst planner/downloader wrapper, graph QA, local API і unit tests. Без реального end-to-end SAR validation. Див. README і reports.

**M1 - перший справжній LOS.** Один IW orbit/polarization/AOI, реальні bursts, precise orbits/DEM, ISCE2 coregistration, SBAS IFG, MintPy LOS, QA і незалежний benchmark. Спочатку невеликий технічний тест, потім достатньо довгий validation stack; число epochs визначається задачею, не самою наявністю 2-3 сцен.

**MVP-1 - автоматизований dual-geometry SBAS продукт.** A/D окремо, common datum, E/U velocity на спільному interval, reference report, uncertainty scope, map/time series/export, persistent jobs, реальні data validation gates. Назва «vertical» доступна лише коли geometry/common-support gates пройдено.

**MVP-2 - початковий функціонально повний обсяг вимог.** Classic PS через validated ISCE2-StaMPS bridge, user method selection, pilot AUTO, external GNSS/leveling, event-aware modeled E/U time series, hotspots. Це потрібний етап для виконання вимог PS+SBAS; MVP-1 сам по собі їх не закриває.

**Production.** Security/observability/billing quotas, multiple orbit mosaics, updates/new-scene ingestion, reference change control, validation registry, forecast plugin rollout, bounded-cost cloud execution. На кожному етапі зберігається одна семантика units/signs/datum.

### H3. Acceptance gates

Gate 1, acquisition: bursts vs full-scene extract на overlapping valid complex samples; phase difference, amplitude, geometry, metadata та burst order перевіряються. Точний equality може залежати від упаковки; допустимі похибки визначаються до тесту і не підганяються після результату.

Gate 2, coregistration: кілька epochs із потрібними overlap regions, residuals/ESD diagnostics, межі bursts, masks; comparison із контрольним full-scene workflow. Успішне читання SAFE недостатнє.

Gate 3, LOS: справжній стек, baseline/network/unwrap closure QA, співставлення з незалежним processor і controls. Збіг двох engines не є самостійною наземною істиною.

Gate 4, reference: unchanged raw data, gauge invariance, single outlier, common motion ambiguity, temporal membership, альтернативні reference regions, withheld control observations.

Gate 5, A/D: synthetic known-motion tests лише для математики; реальна spatial/time/datum collocation; ignored-N sensitivity; uncertainty calibration за незалежними measurements. Нульовий 2x2 inversion residual не зараховується як validation.

Gate 6, product: signed values, NoData, stale reference versions, cancellation/restart, quota failure, provenance/export equivalence, tenant security. Accuracy statement формується за конкретним benchmark domain, а не з універсальної обіцянки «міліметри для будь-якого AOI».

Наступний пріоритет реалізації після M0 - не новий layer у UI, а підтверджений наскрізний ланцюг **burst SAFE -> ISCE2 coregistered SLC -> реальний IFG/LOS** з журналом валідації. Саме він розділяє архітектурний проєкт і працездатний вимірювальний продукт.


---

# Реєстр зовнішніх джерел

Перевірено через відкриті офіційні документи / репозиторії 7 жовтня 2026 року. Ця дата означає перевірку документації, а не виконання мережевих інтеграцій чи InSAR-обробки. Посилання на `main` / `latest` можуть змінюватись. Для валідованого релізу необхідно зафіксувати commit SHA, образи за digest і сумісний набір залежностей.

| ID | Первинне джерело | Що підтверджує |
|---|---|---|
| S01 | https://sentinel1-burst-documentation.asf.alaska.edu/ | Реальний ASF Burst Extractor, формати, параметри URL, 202/307, авторизація |
| S02 | https://docs.asf.alaska.edu/api/keywords/ | Параметри каталогу ASF, SLC-BURST, fullBurstID, relativeOrbit |
| S03 | https://docs.asf.alaska.edu/asf_search/BestPractices/ | ASF SDK, search_generator, groupID, additionalUrls, .netrc |
| S04 | https://github.com/ASFHyP3/burst2safe | Відновлення SAFE з bursts, перелік сумісності, команди, обмеження |
| S05 | https://github.com/ASFHyP3/burst2safe/blob/main/src/burst2safe/burst2safe.py | Реальні аргументи burst2safe, зокрема --output-dir |
| S06 | https://documentation.dataspace.copernicus.eu/APIs/Sentinel-1%20SLC%20Burst.html | Каталог CDSE Bursts, complex SLC, можливості subset |
| S07 | https://documentation.dataspace.copernicus.eu/notebook-samples/geo/bursts_processing_on_demand.html | CDSE on-demand POST для burst UUID |
| S08 | https://hyp3-docs.asf.alaska.edu/guides/burst_insar_product_guide/ | HyP3 INSAR_ISCE_MULTI_BURST, вхідні bursts, обмеження |
| S09 | https://hyp3-docs.asf.alaska.edu/using/api/ | HyP3 POST /jobs та структура job_parameters |
| S10 | https://hyp3-docs.asf.alaska.edu/using/ | Публічність HyP3 jobs/results та обмежений строк зберігання |
| S11 | https://github.com/isce-framework/isce2 | ISCE2, залежності, ліцензійні та експлуатаційні застереження |
| S12 | https://github.com/isce-framework/isce2/blob/main/contrib/stack/topsStack/README.md | SLC/IFG workflows, NESD, run-файли, орбіти та DEM |
| S13 | https://github.com/isce-framework/isce2/blob/main/contrib/timeseries/prepStackToStaMPS/bin/make_single_reference_stack_isce | Міст у StaMPS: реалізований slc_stack; slc_stack_burst містить незавершену гілку |
| S14 | https://github.com/isce-framework/isce2-docs/blob/master/StackToStaMPS_Manual/Manual.tex | Формат input_file, призначення і статус contrib-мосту |
| S15 | https://github.com/dbekaert/StaMPS | Класичний PS/SB, MATLAB/C++, GPL-3.0 |
| S16 | https://github.com/dbekaert/StaMPS/blob/master/matlab/stamps.m | Фактична послідовність обчислювальних кроків StaMPS |
| S17 | https://mintpy.readthedocs.io/en/latest/ | Вхідні unwrapped IFG та time-series processing, не raw SLC processor |
| S18 | https://mintpy.readthedocs.io/en/latest/FAQs/ | Одиниці, знаки LOS і вимоги до узгоджених растрів |
| S19 | https://github.com/insarlab/MintPy/blob/main/src/mintpy/asc_desc2horz_vert.py | Геометричне розкладання, обробка кутів і растрової геометрії |
| S20 | https://github.com/insarlab/MintPy/blob/main/src/mintpy/defaults/smallbaselineApp.cfg | Налаштування корекцій, інверсії та контролю якості |
| S21 | https://github.com/isce-framework/isce3 | Модульна ISCE3, CPU/CUDA, окрема архітектура |
| S22 | https://github.com/isce-framework/dolphin | Phase linking PS/DS, вхід coregistered SLC, CPU/GPU |
| S23 | https://step.esa.int/main/wp-content/help/versions/13.0.0/snap-toolboxes/org.esa.s1tbx.s1tbx.op.insar.ui/operators/StaMPSExportOp.html | Реальний SNAP StaMPS Export та вимоги TOPS deburst |
| S24 | https://github.com/gmtsar/gmtsar | GMTSAR як альтернативний InSAR processor |
| S25 | https://github.com/GeoscienceAustralia/PyRate | PyRate, unwrapped IFG workflow; репозиторій позначений archived |
| S26 | https://research.tudelft.nl/en/publications/insar-datum-connection-using-gnss-augmented-radar-transponders/ | Відносність InSAR datum і зовнішня GNSS-прив'язка |
| S27 | https://research.tudelft.nl/en/publications/on-the-treatment-of-the-reference-image-for-insar-parameter-estim/ | Просторова/часова прив'язка та коваріації |
| S28 | https://agupubs.onlinelibrary.wiley.com/doi/10.1002/2015JB012419 | Атмосферні похибки та просторово-часова невизначеність |
| S29 | https://www.mdpi.com/2072-4292/13/23/4800 | A/D, порівняння з наземними вимірюваннями, обмеження інтерпретації |
| S30 | https://documentation.dataspace.copernicus.eu/Data/SentinelMissions/Sentinel1.html | SLC як complex I/Q на radar grid; відмінність від GRD |
| S31 | https://pypi.org/project/asf-search/ | Версія ASF SDK 14.0.3 для запланованої мережевої перевірки |
| S32 | https://pypi.org/project/burst2safe/ | Версія burst2safe 2.0.3 для запланованої перевірки завантаження |

Числові policy thresholds, оцінки ресурсів і структура власних сервісів у цьому проєкті є запропонованими інженерними рішеннями. Вони не є опублікованими нормативами точності або результатами benchmark.


---

# Стан валідації M0

## Фактично виконано

Запуск модульних/API-контрактних тестів у середовищі з `reports/environment.json`.

```
70 passed, 1 skipped
```

Повний фактичний output: `reports/pytest.txt`; JUnit: `reports/pytest.xml`.

Перевірено валідацію AOI/UTC, parsing metadata, orbit/swath consistency, підрахунок acquisitions без подвоєння slices, пропуски bursts, truncation block, immutable plan hash, canonical LOS sign, відновлення аналітично заданих E/U, погану геометрію, covariance propagation та N leakage, capped median, gauge invariance reference screening, hold-out failure, збереження signed input arrays, graph connectivity, API status і відсутність fake processing fallback.

Синтетичні дані використовувались лише в tests. Вони не подаються як супутникові вимірювання або output product. Mocks каталогу перевіряють контракт коду, не поточний стан сервісу ASF.

## Не виконано

Opt-in live catalogue test пропущений. `asf-search` та `burst2safe` не встановлені в середовищі фактичного запуску tests. Установка wheel/package із мережі, Earthdata authentication, download burst SAFE, порівняння subset/full SLC, Docker build, ISCE2/StaMPS/MintPy integration, GNSS/leveling validation, benchmark RAM/disk/runtime і calibration uncertainty не виконувались.

Тому немає підтвердження end-to-end працездатності, product accuracy, повної автоматизації, performance, production readiness або доступності конкретних сцен для заданого користувачем AOI.

## Що означають оцінки M0

`internal_score` reference є налаштовуваним діагностичним показником, не ймовірністю стабільності. `within_network_mad_m` не є стандартною похибкою reference. `covariance_eu_m2` використовує передану covariance та незалежну N prior за наявності; не включає невідомі систематичні похибки автоматично.

Список gates для наступних перевірок міститься в `ARCHITECTURE_UK.md` і `RUNBOOK_UK.md`.

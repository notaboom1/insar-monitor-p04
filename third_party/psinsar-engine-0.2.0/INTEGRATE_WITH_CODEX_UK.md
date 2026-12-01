# Завдання Codex: вбудувати PS-InSAR Engine 0.2 у InSAR Monitor

## Мета

Вбудуй пакет `psinsar-engine` з цього архіву в основну програму. Кінцевий
користувач завантажує один installer і не встановлює Python, MATLAB, Conda,
WSL, Docker, SNAPHU чи компілятор. Використовуй вже реалізований код пакета.

## Контекст і межа

Основна програма готує суміщені інтерферограми та геометрію. Цей модуль
виконує PS-відбір, графове розгортання, оцінку DEM/часових рядів, QC та експорт.
Він не є перевіреним чисельно еквівалентом StaMPS. Не змінюй статуси перевірки
на `PASS` лише через успішний import або запуск процесу.

Чисельні компоненти вже реалізовані: kNN і CLAP-family відбір, просторове та
просторово-часове розгортання, плитки й узгодження перекриттів, робастна
регресія, APS/support, імпорт, кеш, експорти й відновлення. Починай із
підключення API та даних. Переписування цих алгоритмів не є початковим
завданням інтеграції. Знайдений чисельний дефект виправляй із відтворюваним
прикладом і збереженням діагностики.

## Послідовність

1. Прочитай наявні `AGENTS.md` і контракти проєкту. Знайди actual job API,
   unfinished PS adapter, storage/artifact interfaces й installer. Не вгадуй
   їх структуру за назвами з попереднього чату.
2. Додай `psinsar` як внутрішній Python package або bundled worker. Збережи
   окрему назву engine/version у run provenance. Наявний reference StaMPS
   adapter можна залишити лише для порівнянь у developer environment.
3. Реалізуй перетворення upstream stack у `Stack`: dates/reference,
   complex phase sign, flat-earth/topography corrections, point IDs,
   metric xy, wavelength, signed DEM phase derivative, amplitude або
   справжню amplitude dispersion. Не використовуй coherence чи IFG magnitude
   замість SLC amplitude і не підставляй типові кути/діапазони.
4. Підключи `run`/`run_tiled` до менеджера завдань: background execution, callbacks,
   cancellation, output directory, resume. Приєднай наявні механізми артефактів;
   статус `COMPLETED` означає завершене обчислення, не фізично підтверджений продукт.
   Для великого HDF5/NPZ передай `mmap_directory` або використай NDJSON
   `run_tiled`, що готує кеш автоматично. Кеш зберігай поза output directory.
   Типові backends залишаються `knn` і `spatial`; інші режими вибирай явно
   після перевірки частоти знімань та фактичного покриття, не автоматично
   за маркетинговою назвою. Поточні real-data coverage наведені у звіті.
5. Зроби реальний UI flow: вибір підготовленого stack -> PS processing ->
   progress -> quality -> карта точок -> часова серія -> CSV/GeoJSON/HDF5.
   Зберігай одиниці, знак і окремі опори disconnected components. LOS не
   підписуй як vertical displacement. JSON manifests формує програма.
6. На Windows збери runtime через `packaging/build_windows.ps1`, включи весь
   worker directory у один installer основної програми. Не створюй кроку
   ручного встановлення додаткових середовищ для користувача.
7. Виконай meaningful перевірки: аналітичний demo, імпорт реального workspace,
   фактичний PS-run, cancellation/resume, Unicode paths, export/reopen і
   запуск інсталятора на чистому Windows. Збережи logs, versions і hashes.
8. Для наукового приймання підготуй той самий стек у pinned StaMPS
   `c159eb81b16c446e0e8fdef7dd435eb22e0240ed`, узгодь дату/точку опори, знак,
   units, correction settings і candidate IDs, виконай `psinsar.validation`.
   Перевір незалежні геодезичні controls окремо. Якщо ці вхідні дані або runner
   відсутні, залиш відповідний gate невиконаним із конкретною причиною.

## Готові межі підключення

| Основна програма | Код для підключення |
|---|---|
| Власний Python runtime | `examples/insar_monitor_adapter.py`, `psinsar.run`, `psinsar.run_tiled` |
| C#/.NET | `examples/dotnet/PsInsarWorkerClient.cs`, внутрішній bundled worker |
| Інший стек | `docs/WORKER_PROTOCOL.md`, UTF-8 NDJSON через перенаправлені pipes |
| Inno Setup installer | `packaging/insar_engine.iss` після складання worker |
| CI | `.github/workflows/windows.yml` та `packaging/build_windows.ps1` |

Worker запускається за абсолютним шляхом із каталогу програми без shell.
Дані, signal files, кеш і результати розміщуються в доступному для запису
проєкті користувача. Повний каталог worker включається до одного installer.
За замовчуванням його власні BLAS/OpenMP потоки обмежені одним; змінюй
`PSINSAR_NUM_THREADS` лише в child environment після вимірювання.

## Правила інтеграції

- Не переписуй обчислені значення заради проходження тесту й не послаблюй
  допуски після перегляду holdout без окремого обґрунтування.
- `quality_status=INTERNAL_CONSISTENCY_ONLY` не є незалежною фізичною валідацією.
- Обмеження просторового unwrap, APS-моделі та effective DEM datum залиш
  в engine metadata; не приховуй їх перемиканням backend label.
- Чужі компоненти мережі не зшивай невідомим нульовим зміщенням.
- У мозаїці показуй усі незалежні опори та відхилені перекриття. `source_*`
  precision не підписуй як точність усієї мозаїки. Canonical standard deviations
  можуть бути NaN, бо похибку узгодження опор ще не оцінено.
- `fit_ok=False`, NaN і JSON null не перетворюй на нульову швидкість.
  Зберігай пропуски у часових рядах і коди `unresolved_reason`.
- GeoJSON IDs тепер є десятковими рядками. Не переводь їх через JavaScript
  `Number`, якщо це втрачає точність 64-бітного ідентифікатора.
- `reference_point_id`, що не пройшов відбір, має спричинити зрозумілу помилку.
- Кожна логічна зміна окремим commit; опис: проблема, зміна, фактична перевірка.
- Після достатньої перевірки етапу переходь до наступного; не підміняй реальний
  наскрізний flow нескінченним додаванням unit tests.

## Критерій завершення інтеграції

Одна встановлена Windows-програма виконує PS-job на реальному підготовленому
стеку, показує карту/ряди/діагностику, зберігає результати, коректно зупиняє
та відновлює job. Статус наукового приймання відповідає наявним доказам.

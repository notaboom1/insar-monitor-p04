# Аудит наукової валідації InSAR Monitor

Дата: 2026-11-29. Початковий commit: `b0451326f56f55b766a503870244790ea002cb5e`.
Репозиторій: https://github.com/notaboom1/insar-monitor-p04.
Обсяг: source audit шляху scientific validation, offline regression,
контракти нових ISCE2/MintPy adapters, актуальність evidence і план Codex.
Це не повторна обробка SAR або незалежна фізична валідація вимірювань.

## 1. Висновок

`NOT_VALIDATED` пояснюється поєднанням незавершеної процедури наукового
приймання, неперевіреної інтеграції нових adapters та відсутніх переносних
science evidence. Окремо підтверджено програмні дефекти, які заважають
реальному запуску або створюють хибний PASS окремого evidence gate.

Поточний `quality_ledger` навмисно не підвищує scientific readiness. Він
перевіряє файли, hashes і задекларовані результати, але не обчислює
фізичну достовірність. `quality.py`, `controls.py` та geodesy validation
модулі залишаються placeholders. Виправлення status string приховало б
відсутність перевірки, а не розв'язало проблему.

Джерела початкового snapshot:
[quality_ledger.py](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/src/insar_monitor/quality_ledger.py),
[quality.py](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/src/insar_monitor/quality.py),
[правила допуску](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/reviews/p04_deep_review/prompts/01_RUN_ADMISSION_RULES_UK.md).

## 2. Підтверджені й виправлені дефекти

| ID | Дефект початкового коду | Наслідок | Виправлення |
|---|---|---|---|
| A01 | `processing/isce2.py` передає `-m 2020-01-01` | Native topsStack шукає compact SAFE date key, тому reference не знаходиться | `YYYYMMDD`, regression для першої й другої опорної епохи |
| A02 | `processing/mintpy.py` вимагає `work/ifgramStack.h5` | Стандартний native output відхиляється після успішної обробки | Вимагати `work/inputs/ifgramStack.h5`, зберігати native relative path у hashes |
| A03 | Source evidence можна повторно передати як required holdout | Evidence gate помилково повертає PASS | Відхиляти той самий SHA-256, включно з копією під іншою назвою |
| A04 | Небулеве `requires_holdout` обходить перевірку; пробіли приймаються як reason для N/A | Неповні або хибно позначені докази можуть отримати PASS/N/A | Строгий boolean та непорожні текстові limitations |

Оригінальні tests для A01 та A02 повторювали неправильний контракт.
Оригінальний holdout test прямо очікував PASS для копії source evidence.
Тому зелена suite не виявляла цих дефектів.

Поведінку A01 звірено з official ISCE2 commit
`b7702cfbd571681a133ebc5c3b23a10c78d52706`:
[SAFE date keys](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/contrib/stack/topsStack/Stack.py#L1682-L1690),
[reference lookup](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/contrib/stack/topsStack/stackSentinel.py#L426-L440).
A02 звірено з official MintPy commit
`b9bc62148e0f9b592bd3344f36ab524638164590`:
[loaded stack location](https://github.com/insarlab/MintPy/blob/b9bc62148e0f9b592bd3344f36ab524638164590/src/mintpy/utils/utils.py#L57-L58).
Це джерела native contract, не доказ встановлених версій на машині власника.

A03-A04 захищають від очевидних хибних заяв. Відмінність SHA-256 двох
файлів не доводить незалежність спостережень: різні звіти можуть містити
одні й ті самі вимірювання. Потрібні observation IDs, roles, selection
history та перевірений protocol. `scientific_readiness` не змінювався.

## 3. Що реально відомо про останній ZEGV workflow

У [REVIEW_PROGRESS.md](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/docs/REVIEW_PROGRESS.md#L194-L208)
за 29.11 задокументовано 17 SAFE, 31 IFG pair, 124/124 непорожніх required
products, 1 890 ESD files і connected graph із 15 independent cycles.
Там прямо зазначено, що історичний native run передує новому адаптеру.
Це не підтверджує, що новий CLI успішно передає inputs реальному engine.

Зазначені raw products і `work/review-20261129/...` receipts не входять
до Git checkout. Тому наведені числа перевірено як документальні твердження,
а не як заново обчислені властивості доступних радарних даних.

Важливі відмінності:

- 31 непорожня IFG не доводить правильності фаз або unwrap.
- 15 циклів у графі дають можливість оцінювати closure; це не результат
  вимірювання closure на придатних спільних пікселях.
- `SBAS_GRAPH_READY_FOR_MINTPY` є preflight, не оцінкою точності.
- `MINTPY_CORE_OUTPUTS_PRESENT` є перевіркою наявності файлів.
  `hdf5_dataset_structure_checked=False` прямо позначає її межу.
- Згода двох процесорів не є незалежним підтвердженням руху земної поверхні.

Native MintPy workflow використовує common reference pixel, мережу
інтерферограм, temporal coherence і, за відповідною конфігурацією,
phase-closure/unwrap correction. Його HDF5 має визначені datasets,
розмірності й одиниці. Джерела: [workflow](https://mintpy.readthedocs.io/en/latest/),
[data structures](https://mintpy.readthedocs.io/en/latest/api/data_structure/).

## 4. Чому навіть успішні adapters не змінять загальний статус

1. `quality_ledger.assess_ledger()` фіксує `NOT_VALIDATED`; його PASS
   характеризує комплект evidence, а не science decision.
2. `quality.py` ще не реалізує повний geodetic quality product;
   `controls.py`, `geodesy/collocation.py`, `datum.py`, `reference_validation.py`
   також мають `IMPLEMENTED=False`.
3. Ledger не інтегровано з CLI/API runtime admission. `execution.py`
   лишається placeholder; `/v1/processing/runs` повертає HTTP 501.
4. `scripts/check_p11_closeout.py` читає конкретні жовтневі work paths та
   формує `p11_status=OPEN`, `scientific_readiness=NOT_VALIDATED`. Це
   історичний scoped report, не універсальний evaluator нового ZEGV stack.
5. `pair_review.py` не дозволяє представити unresolved candidates як
   accepted LOS. Спільна candidate branch сама по собі не стає validation.

Посилання:
[closeout script](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/scripts/check_p11_closeout.py),
[pair review](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/src/insar_monitor/pair_review.py),
[API](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/src/insar_monitor/api.py).

## 5. Історичні наукові проблеми, які не слід змішувати з ZEGV

### Польський фізичний контроль

У [IMPLEMENTATION_STATUS.md](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/docs/IMPLEMENTATION_STATUS.md#L2174-L2180)
описана 360-денна пара 2018-07-01 -> 2019-06-26:

| Контраст | Задокументований wrapped phase residual, rad | Задокументований LOS еквівалент |
|---|---:|---:|
| CR01 - CR02 | -0.524 | +2.31 мм |
| CR01 - CR04 | +1.035 | -4.57 мм |
| CR01 - CR06 | +1.647 | -7.27 мм |

Для SNAP наведено -0.473, +0.943, +1.689 rad. Це задокументована
дробова фазова розбіжність: додавання цілого циклу її не прибирає,
оскільки `wrap(r + 2*pi*k) = wrap(r)` для цілого k.

Без raw evidence не можна визначити, яка частка залишку пояснюється
геодезичним tie/phase center, часовою різницею наземних і SAR вимірювань,
атмосферою чи registration. Згода SNAP та ISCE2 підтримує numerical
consistency, але сама не встановлює причину. Цей benchmark не є новим
ZEGV product і не дає підстав автоматично ставити йому FAIL.

### ESD та flatten

Історія описує обмежену ESD підтримку: 0, потім 4 просторово корельовані
точки у ширшому overlap та 17 у short-pair експерименті. Controlled
perturbation виявила різницю conventions у frequency/offset scale.
Exploratory estimate не було науково прийнято. Це не універсальний
доказ upstream bug і не підстава просто знизити coherence threshold.

Пізніша перевірка також відкликала попередню рекомендацію додаткового
flatten: default resampling уже містив correction, а ще один `-f`
створював double correction. Використовувати треба останнє виправлене
тлумачення з [історії](https://github.com/notaboom1/insar-monitor-p04/blob/b0451326f56f55b766a503870244790ea002cb5e/docs/IMPLEMENTATION_STATUS.md#L2148-L2163).
Цей аудит не повторював native експерименти й не змінював їхні продукти.

## 6. Залишені відкриті software та evidence gaps

### A05. SLC output contract не відповідає native layout

`verify_stack_outputs(workflow="slc")` сканує `work/stack`.
Official topsStack зберігає merged SLC у `work/merged/SLC/<date>/`:
[upstream merge code](https://github.com/isce-framework/isce2/blob/b7702cfbd571681a133ebc5c3b23a10c78d52706/contrib/stack/topsStack/Stack.py#L988-L1030).
За замовчуванням merge може бути virtual, тому виправлення має перевіряти
VRT/XML і всі referenced sources. Простого перейменування папки недостатньо.
Цю гілку не виправлено без native fixture. Вона не є передумовою обраного
`workflow="interferogram"` SBAS pilot.

### A06. Launch не доводить тотожність фактичних inputs та engines

Новий ISCE2 adapter перевіряє заявлені engine fields, кількість і дати SAFE,
наявність DEM XML, але не звіряє весь фактичний staged payload з preparation
manifest перед запуском. Execution receipt копіює заявлений engine dict.
MintPy template перевіряє graph/date set, але не забезпечує повний binding
actual IFG hashes, recomputed network report hash і observed engine build.
Треба перевіряти same-date input replacement, edited configs і executable
substitution негативними тестами.

### A07. Нові wrappers потребують окремого process supervision

ISCE2/MintPy використовують `subprocess.run(timeout=...)` без власного
контролю дерева процесів. Зупинка shell-parent не доводить зупинки всіх
native children. Логи не мають byte cap і читаються повністю для SHA-256.
Виправлення supervisor інших diagnostic runners не покривають ці wrappers.
Це можна закрити lightweight subprocess tests до важкої SAR обробки.

### A08. Немає semantic output validation та scoped science evaluator

Непорожній текстовий файл з назвою `.h5` проходить нинішню structural
перевірку. Потрібно перевірити HDF5 datasets, dimensions, dates, units,
references, valid support, masks і lineage, а потім кількісні criteria,
uncertainty й незалежні controls. File hash є доказом цілісності, а не
фізичної правильності. Acceptance thresholds слід обґрунтувати до оцінки
результату, зберігши окремі FAIL/INCONCLUSIVE/BLOCKED.

### A09. Відтворюваність історичних evidence неповна

`work/` не відстежується Git. Не вистачає оригінальних helpers, зокрема
`scripts/helpers/run_calern_tops_deramp.py`, `official_orbit_geometry.py`,
`calern_geometry_model.py`. Guard правильно блокує їх виконання, але не
відновлює їхній зміст. Деякі старі VRT також залежать від native `/tmp`.
Потрібен portable inventory з hashes та external locators, а не commit
усіх SLC чи реконструкція наукового коду по пам'яті.

Tracked wheel `dist/insar_monitor-0.3.0-py3-none-any.whl` на початку аудиту
мав SHA-256 `20f02ac6c542432570efc9c2c04fdc35da6e5e77c5625fb0c862898f04dbf133`
і відрізнявся від HEAD у шести package files. Не використовувати його
як доказ поточного source behavior. Історичний wheel збережено.

### A10. Current-state документація суперечила новому source

`ACTIVE_REVIEW_GOAL.md` одночасно повідомляв measured coverage та її
відсутність, успішний wheel smoke та неможливість build. Там також було
записано, що всі adapters unimplemented, хоча ISCE2/SBAS/MintPy вже додано.
Current summary, README і наступна черга задач узгоджені з source;
історичні reports і science results не переписувались.

## 7. Фактична локальна перевірка

Linux, Python 3.12.14, окремий venv; встановлено оголошені
`test,geodesy,io,diagnostics` extras з `pyproject.toml`.

| Перевірка | Фактичний результат |
|---|---|
| Original HEAD, повна suite в окремому worktree | 697 passed, 7 skipped |
| Patched focused suite: ISCE2, SBAS/MintPy, quality ledger | 38 passed |
| Ті самі focused tests на original source | 19 failed, 19 passed, очікуване відтворення дефектів |
| Patched source, повна suite | 713 passed, 7 skipped |
| `scripts/check_project.py` | PASSED, тільки repository consistency |
| `git diff --check` | PASSED |
| Новий wheel, installed-target imports/CLI smoke | PASSED; 77 package files byte-identical до patched source |

Сім skips: два opt-in live ASF tests, чотири Windows-specific tests та
один collection skip модуля, що потребує optional `lxml` SAR dependency.
Пропущений модуль містить п'ять cases; його collection skip не означає
п'ять успішних перевірок. Є один сторонній Starlette/AnyIO deprecation warning.
Нових native engines, GNSS/CR checks, live SAR downloads, browser tests,
річної обробки або physical accuracy claims у цьому аудиті немає.
Wheel перевірено в ізольованій папці встановлення з залежностями audit venv;
це не окрема чиста машина й не native processor environment. Історичний
tracked `dist/` не змінено. SHA-256 нового wheel:
`5074d10c746cf5036c9ea269f7fcd7cf15909b2d655952189cdf0ca6ecf83f93`.

Команди:

```bash
python -m pip install -e '.[test,geodesy,io,diagnostics]'
python -m pytest -q
python -m pytest -q tests/test_processing_isce2.py tests/test_processing_sbas_mintpy.py tests/test_quality_ledger.py
python scripts/check_project.py --report work/audit-20261129/project-check.json
git diff --check
```

Portable summary і evidence hashes:
`reports/scientific-audit-20261129/validation.json`.
Повні тестові logs/XML входять у пакет передачі. Raw historical results
не були доступні й не позначені як повторно перевірені.

## 8. Наступна робота

Точна послідовність: `docs/CODEX_SCIENTIFIC_VALIDATION_NEXT_UK.txt`.
Спочатку відновити current input/runtime/evidence identity і закрити
launch contracts. Далі зафіксувати validation protocol, додати semantic
artifact checks, провести bounded native pilot на вже наявних даних і
незалежне порівняння того самого product scope. Лише після цього scoped
evaluator може обґрунтовано встановити scientific PASS.

PS, AUTO, forecasting, production PostGIS і новий frontend не повинні
затримувати bounded CLI SBAS pilot. Водночас завершення такого pilot
не означає готовності повного застосунку чи підтвердження річної точності.

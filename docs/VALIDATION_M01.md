# Фактична валідація M0.1 / 0.2.0

Дата: 7 жовтня 2026 року. Середовище: Linux x86_64, Python 3.13.5. Це звіт про виконані перевірки, а не сертифікат точності InSAR.

## Підсумок

| Перевірка | Фактичний результат | Межа підтвердження |
|---|---|---|
| Вихідний M0 | 70 passed, 1 skipped | Локальні тести початкового коду |
| Фінальний M0.1 | 145 passed, 2 skipped | Локальні unit, contract, API, CLI та archived-metadata тести |
| Покриття Python statements | 90.0%: 1191 із 1323 | Не branch coverage і не оцінка наукової точності |
| Окремий opt-in live-запуск | 2 failed | Обидва запити зупинилися через DNS; успішної відповіді ASF не отримано |
| Реальні історичні SLC metadata | 3 записи, перевірка пройшла | Обмежена вибірка офіційних ASF fixtures, не повний live-каталог |
| Реальні історичні BURST metadata | 1 запис, перевірка пройшла | Незалежний історичний приклад, не пара до трьох SLC |
| JavaScript | `node --check` пройшов | Синтаксис, не візуальна браузерна перевірка |
| Wheel | Збірка, локальне встановлення та smoke test пройшли | Використано вже встановлені залежності; не чиста установка всього середовища |
| Браузер | Не пройдено через обмеження середовища | Chromium запустився; localhost заблоковано `ERR_BLOCKED_BY_ADMINISTRATOR` |
| SLC download / SAFE / SAR processing | Не виконано | Жодних InSAR-вимірювань або деформацій на цьому етапі |

Основний запуск:

```text
145 passed, 2 skipped in 1.50s
```

Два live-тести пропускаються за замовчуванням, бо потребують явного `INSAR_LIVE_TEST=1`. Їх також окремо фактично запускали. Той запуск завершився двома помилками:

```text
httpx.ConnectError: [Errno -3] Temporary failure in name resolution
CatalogueUnavailable: ASF connection failed (ConnectError); no substitute scenes returned
```

Журнал live-запуску створено до додавання останніх восьми локальних тестів, тому він містить `137 deselected`. Це не суперечить фінальному локальному результату `145 passed`. Невдалі мережеві запуски збережено зі статусом FAILED, без вигаданих result.json або raw metadata.

## Реальні metadata, використані для локальної перевірки

Джерело: офіційний репозиторій Alaska Satellite Facility `asfadmin/Discovery-asf_search`, commit `0a31fbbe623dac942a99817b90c56f135b9f13b2`.

| Дата / початок знімання UTC | Satellite | Direction | Relative orbit | Absolute orbit | Канали SLC |
|---|---|---|---|---|---|
| 2021-01-02 03:20:31.092706 | Sentinel-1B | ASCENDING | 94 | 24970 | VV+VH |
| 2021-01-14 03:20:30.566073 | Sentinel-1B | ASCENDING | 94 | 25145 | VV+VH |
| 2021-01-26 03:20:30.147637 | Sentinel-1B | ASCENDING | 94 | 25320 | VV+VH |

Використано AOI з examples/fairbanks_request.json. У межах цієї вибірки сформовано три окремі acquisitions, кожна має повне геометричне покриття AOI. Для VV відбирається `S1:IW:ASCENDING:094:VV`, проміжки приблизно 12 днів. DESCENDING у вибірці відсутній. Це не твердження про всі наявні сцени в сучасному каталозі для цього AOI.

Окремий BURST:

```text
S1_372326_IW3_20180815T151558_VV_6BD3-BURST
startTime: 2018-08-15T15:15:59.530553Z
DESCENDING / relative orbit 174 / Sentinel-1B
fullBurstID: 174_372326_IW3
burstIndex: 5
```

Перевірено його нормалізацію, поляризацію, subswath, пов'язаний parent SLC та наявні catalogued TIFF/XML URLs. Файли за цими адресами не завантажувались. Цей burst не належить до трьох SLC 2021 року; він не підтверджує наскрізне SLC → burst зв'язування на одному реальному наборі.

Тестові JSON - це вибірка полів зі збережених офіційних fixtures. Вони не позначені як безпосередньо отримана поточна REST-відповідь. Перетворення, source paths, git blob SHA, SHA256 і BSD-3-Clause notice включені у tests/fixtures/asf/. За потреби перевірка повторюється без мережі:

```bash
python scripts/validate_archived_metadata.py
```

Ця команда створює тільки звіт `ARCHIVED_PROVIDER_METADATA_FIELD_PROJECTION`, не live discovery result для робочого UI.

## Що охоплюють автоматичні тести

Перевірено AOI, CRS, замкнуті 2D rings, non-finite та нечислові координати, polygon holes/MultiPolygon, дотик до межі, UTC date-only включний кінець дня та timestamp-exclusive end, нормалізацію напрямів і платформ, relative orbit grouping, union slices, acquisition IDs, spatial/temporal completeness, альтернативні processing версії slices, детермінований рейтинг, неповні каталоги, помилки metadata, HTTP timeout/retry/response budgets і temporal subdivision.

Перевірено raw-response hashes, явний offline replay, відмову після пошкодження запису, subset parent/acquisition association, пропущені epochs/bursts, неповний coverage/layout і заборону acquire для заблокованого нового плану. API, статичні ресурси, CLI commands та відсутність підставних результатів перевірено локально.

Синтетичні edge cases та HTTP test doubles існують лише в тестах. Вони не є live validation. Тест з очікуваною помилкою мережі може успішно перевірити error handling, але не доводить доступність ASF.

Математичні модулі M0 `geometry.py`, `reference.py`, `network.py` не змінені, їхні регресійні тести також пройшли. На цьому етапі вони не валідовані фактичними SAR/GNSS/нівелірними вимірюваннями.

## Пакування та інтерфейс

Wheel зібрано локально без завантаження залежностей. Його встановлено в окремий каталог; import, packaged HTML/CSS/JS, CLI help, `/health`, `/ui/` та збереження HTTP 501 на processing endpoint перевірено поза вихідним деревом репозиторію.

HTTP-перевірка UI виконувалась через FastAPI TestClient. Візуальне відображення та взаємодії реального браузера не підтверджено: доступ до локальної сторінки заблоковано політикою браузерного середовища. Обхід блокування не виконувався.

Docker build, запуск на Windows/macOS, чисте встановлення всіх залежностей і навантажувальні тести не виконувалися. Задекларований Python 3.11+ не означає, що всі ці версії фактично протестовані.

## Що ще не можна стверджувати

Немає підтвердження успішного live search цим адаптером, поточної online availability, автентифікації Earthdata, завантаження subset, працездатності burst2safe у цьому середовищі, структури SAFE/annotations, співреєстрації, phase-valid support, сумісності різних супутників для конкретного стека, точності деформацій, ресурсних витрат або production readiness.

Оцінки відбору є metadata-screening. Наявність URL не є перевіркою доступу. Відомий розмір bursts не є повним transfer або peak disk budget. Хешування забезпечує перевірку локальної цілісності, не цифровий підпис провайдера.

## Файли доказів

- reports/qa/pytest.txt, pytest.xml, coverage.json
- reports/qa/live_pytest.txt, live_pytest.xml, live_exit_code.txt, live_runs/
- reports/qa/archived_metadata_validation.json
- reports/qa/wheel_build.txt, wheel_install.txt, wheel_installed_smoke.json
- reports/qa/javascript_syntax.txt, browser_smoke.json
- reports/environment.json; reports/m0_baseline/ для початкового інкременту

## Наступний крок

Закрити live validation поточного модуля в середовищі з доступом до ASF, потім перевірити один невеликий автентифікований burst subset із SAFE/annotation validation та вимірюванням фактичних bytes/storage. До масових завантажень додати resume/cache і disk preflight. Повний PS-InSAR або інший великий модуль не запускати автоматично.

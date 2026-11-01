# Зовнішні еталонні кейси для наукового приймання P1.1, 2026-10-14

## Висновок пошуку

Найкращий наступний фазовий benchmark — не інша країна, а Calern: опублікована
робота охоплює той самий постійний кутовий відбивач, орбіту Sentinel-1 relative
88 та часовий інтервал листопад 2018 — серпень 2019. У ній використано 18
SLC-знімків і PS displacement time series. Це дає незалежний орієнтир для
перевірки локальної фази/часової повторюваності поруч із уже перевіреними
датами 2019-08-10 і 2019-08-22. Точну присутність кожної з двох дат у
додатковому переліку статті ще потрібно звірити до числового зіставлення.

Для геометрії стаття повідомляє локальну зйомку вершини CR з точністю 5 мм по
горизонталі та 1 мм по вертикалі в ITRF2008; CR закріплено для ascending orbit
88. У PS time series 5 найменших стандартних відхилень на CR становили 0,46–
0,76 мм, після віднімання першої епохи та спільного локального ряду. Це
опублікований результат конкретної обробки й конкретного еталонування; він не є
готовим універсальним порогом і не може напряму замінити узгодження фазової
конвенції, reference area, опорної епохи та інтерферометричного ланцюжка.

## Матриця придатності джерел

| Джерело | Що дає | Що не закриває саме по собі | Рішення |
|---|---|---|---|
| Calern, Collilieux et al. (2022) | Та сама CR-інсталяція, local tie/geodetic survey, orbit 88, 18 S1 acquisitions, фазовий ряд і дисперсія CR проти локальних PS | Не надає готового загальновизнаного фазового порогу; треба звірити точні дати та повторити сумісні етапи/маски | Пріоритетний benchmark для Paris phase/repeatability |
| Queensland/Surat array, Fuhrmann et al. (2020); Gisinger et al. (2021) | 40 surveyed CRs; apex coordinates, uncertainties, orientation; до 140 S1/TerraSAR-X images у high-accuracy imaging-geodesy analysis; незалежні обробки DLR/UZH | Геодезичний high-end pipeline та поправки відрізняються від базового SLC workflow; числові residuals не можна напряму порівнювати без відтворення тих самих corrections | Міжнародна геолокаційна transfer-перевірка після Calern |
| Rosamond, California (JPL / OPERA COMPASS) | 38 координат CR; JPL задає IGS20, еліпсоїдальні висоти й історію руху пунктів; CR #04–#12 мають опубліковану 2 cm RMS survey точність; відкритий Sentinel-1 IW2/VV SAFE, 9 burst-ів, DEM, burst map та орбіта | Пакет містить одну дату; сам по собі не перевіряє міжепохове ESD або часову фазову точність; треба звірити CR epoch/стан та фазовий центр | Пріоритетний американський незалежний контроль абсолютної геолокації і кандидат на двоепоховий overlap/ESD case |

## США: Rosamond, California

Для незалежного контрольного пункту у США обрано Rosamond Corner Reflector
Array (RCRA), California. Сторінка NASA/JPL описує 38 кутових відбивачів,
публікує координати як WGS-84 geodetic latitude та висоту над еліпсоїдом в
IGS20, а також документує швидкість тектонічного руху й події технічного
обслуговування/переміщення відбивачів. JPL вказує survey точність 2 cm RMS для
CR #04–#12 та #15–#27 станом на 2015 рік; для частини інших пунктів відома
точність близько 10 cm RMS. Тому контрольний список має включати лише відбивачі,
чий номер, орієнтація й стан підтверджені для конкретної дати зйомки.

Відкритий OPERA COMPASS пакет містить S1A IW2/VV measurement для
2022-10-16 01:50:43 UTC, precise orbit EOF, DEM, burst map та CSV координат
відбивачів; загальний опублікований обсяг — 149 MB (SLC ZIP — 108.9 MB).
Архівна перевірка показала, що measurement TIFF має дев'ять burst-ів; інші
measurement entries порожні. Маніфест та annotation вказують ascending relative
orbit 64. Цього досить для обмеженої одноепохової перевірки геолокації CR та
слугує базовою сценою для повторного проходу. Сам по собі один acquisition не
встановлює точність міжепохового ESD. До оцінки треба звірити координати CSV із
JPL дата-орієнтованою таблицею, привести frame/epoch до спільних значень і
перевірити напрямок огляду та історію кожного CR.

ASF public catalog і CDSE burst catalog підтвердили S1A ascending relative
orbit 64 acquisition 2022-10-04, рівно за 12 днів до опорної сцени. Для IW2/VV
у двох сценах є ті самі три сусідні burst-и 135522, 135523 та 135524. Вони
дають дві сусідні overlap-зони на кожну дату й придатну основу для повторного
ESD діагностичного тесту біля Rosamond. Це буде окремий географічний case study,
не заміна Paris ESD run; перед розширенням обсягу слід використати тільки точні
CDSE UUID та фіксований байтовий cap.

### Фіксований обсяг Rosamond input/geo preflight

- Джерело: OPERA COMPASS Rosamond test dataset, DOI 10.5281/zenodo.7668411.
- Завантаження: тільки 5 опублікованих файлів цього запису, сумарно не більше
  160,000,000 байтів; жодних додаткових Sentinel-1 сцен або fallback.
- Контроль: дата-узгоджені координати JPL IGS20 для наявних CR; перевірка ZIP,
  SAFE/annotation/measurement, burst map/DEM та виявлення придатних відбивачів.
- Оцінка: незалежні range/azimuth залишки за точками, похибка кожного пункту,
  середнє/медіана, розкид і відсів за орієнтацією/станом. Не переносити метрику
  L2 OPERA CSLC без змін на власний IW SLC workflow.
- Межа висновку: OPERA пакет — одноепоховий геолокаційний case study. Для
  двоепохового Rosamond ESD тест відібрано 3 burst-и на даті 2022-10-04 проти
  локальної 2022-10-16 сцени; окрема phase truth все одно потребує визначеного
  незалежного критерію та бюджету невизначеності.

Точний Rosamond ESD acquisition зафіксовано в
`work/paris-validation/rosamond-esd-overlap-plan-20261014.json`: тільки IW2/VV
burst-и 135522–135524 за 2022-10-04, три UUID, максимум 120 MB на архів і 360 MB
разом. Дев'ять burst-ів опорної 2022-10-16 сцени вже містяться у перевіреному
OPERA SAFE, тож додатковий опорний SAFE не потрібен. Інтерактивний launcher:
`work/paris-validation/calern-metadata-search/run_rosamond_esd_download.ps1`.

OPERA Cal/Val CSLC validation repository дає додаткову методичну опору: absolute
location error оцінюють за sub-pixel phase-center/CR порівнянням, а relative
location error — міжсценовою cross-correlation. JPL публікує для OPERA CSLC-S1
100% проходження свого ALE критерію та 88% для RLE вимоги; це інший продукт і
його статистика є контекстом benchmark, а не готовим критерієм приймання нашого
коду.

## Точковий план для Calern

У каталозі CDSE знайдено точні сусідні IW1/VV burst-и 187127 та 187129 для
кожної з двох наявних дат. Центральний burst 187128 уже є локально. Чотири
сусідні фрагменти дозволять перевірити на двох burst-overlap зонах на сцену,
чи є спільна підтримка для ESD-діагностики. Це краще обмежено, ніж повні
багатогігабайтні parent SAFE.

Погоджений із користувачем scope acquisition: лише ці чотири UUID, максимум
120,000,000 байтів відповіді на ZIP і 480,000,000 байтів сумарно; жодного
повного SAFE або інших дат як fallback. План і UUID: `work/paris-validation/
calern-metadata-search/calern-esd-overlap-plan-20261014.json`. Downloader
перевіряє точність метаданих, CRC, SHA-256, склад SAFE та межі архіву. Для
завантаження потрібна інтерактивна CDSE-автентифікація у PowerShell; токен не
показується і не записується на диск. Запуск:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File ".\work\paris-validation\calern-metadata-search\run_calern_esd_download.ps1"
```

Результат цього acquisition буде тільки data-integrity/overlap preflight.
Наступний етап — перевірити анотаційні перетини; запускати ESD та трактувати
результат як науковий прийом можна лише після фіксації незалежного критерію.
Один часовий baseline і два overlap-и залишаться демонстраційним, а не
статистичним висновком.

## Джерела

- Collilieux et al. (2022), [Validation of a corner reflector installation at Côte d’Azur multi-technique geodetic observatory](https://doi.org/10.1016/j.asr.2022.04.050). У статті описано Calern CR, local survey та PS time series для 18 S1 acquisitions orbit 88.
- Fuhrmann et al. (2020), [Positions and orientations for the Queensland corner reflector array, Australia](https://doi.org/10.11636/Record.2020.034). Геодезична зйомка 40 CR, координати вершини, невизначеності та орієнтації.
- Gisinger et al. (2021), [In-Depth Verification of Sentinel-1 and TerraSAR-X Geolocation Accuracy Using the Australian Corner Reflector Array](https://doi.org/10.1109/TGRS.2019.2961248). 40 CR та аналіз 140 зображень; високоточні геодезичні поправки й незалежна обробка DLR/UZH.
- NASA/JPL OPERA, [COMPASS reflector test dataset over Rosamond](https://doi.org/10.5281/zenodo.7668411). S1A IW2/VV SAFE measurement, DEM, burst map та список координат CR.
- NASA/JPL, [Rosamond calibration array and coordinate reference](https://uavsar.jpl.nasa.gov/cgi-bin/calibration.pl). IGS20, еліпсоїдальні висоти, швидкість руху та історія обслуговування пунктів.
- OPERA Cal/Val, [CSLC validation tools and methods](https://github.com/OPERA-Cal-Val/calval-CSLC). Опис ALE на CR та RLE міжсценовою реєстрацією.
- NASA/JPL, [CSLC-S1 accuracy results](https://www.jpl.nasa.gov/go/opera/products/cslc-product-suite/). Опубліковані ALE/RLE підсумки для іншого, попередньо кореєстрованого продукту.
- ESA, [Sentinel-1A commissioning-phase verification](https://seom.esa.int/insarap/files/INSARAP-2014_Results_from_Sentinel-1A_Commissioning_Phase_DGeudtner.pdf). Геометричне калібрування з відомими point targets та інтерферометричні перевірки.

## Статус

- Paris геолокація: `PASS_LIMITED_TWO_ACQUISITIONS` за вже зафіксованим screen.
- Paris локальна сирцева повторюваність: діагностична підтримка; не post-processor phase accuracy.
- Paris ESD/overlap: очікує локальну інтерактивну CDSE-автентифікацію для чотирьох обмежених ZIP.
- Phase acceptance: опублікований Calern time-series benchmark знайдений; точні сцени, preprocessing convention і порівнювані метрики ще треба звірити.
- Rosamond, США: п'ять відкритих input файлів (148,985,192 B) отримано й MD5 перевірено; SAFE має 9 burst-ів IW2/VV, ascending orbit 64. Для ESD точно вибрані три secondary burst-и; CDSE acquisition чекає локальної автентифікації.
- Загальна готовність: `NOT_VALIDATED`; P1.2 не прийнятий.

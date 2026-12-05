# M0.2 / 0.3.0: локальна перевірка Sentinel-1

Цей інкремент зупиняється на одному burst SAFE. PS-InSAR, SBAS та деформації не обчислюються.
На машині, де створено архів, live-запит заблокувала DNS-помилка. Нижче наведено відтворюваний
запуск на власному комп’ютері. Це інструкція, а не обіцянка вже перевіреного доступу ASF.

## 1. Встановлення

Розпакуй архів, відкрий термінал у `insar-monitor-mvp`.

```text
python -m venv .venv
```

Windows PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Linux/macOS:

```bash
source .venv/bin/activate
```

Далі:

```text
python -m pip install -c requirements-runtime.lock -c requirements-io.lock -e ".[test,geodesy,io]"
python -m pytest -q
```

Перевірено Linux/Python 3.13.5. Windows/macOS, інші Python та чисте завантаження залежностей
не перевірено. Точні версії й обмеження встановлення наведені в README.

## 2. Без авторизації і без завантаження SLC

```text
insar-monitor doctor --output work/doctor.json
insar-monitor live-check examples/fairbanks_request.json --output work/live-01
```

Використовується невеликий AOI біля Fairbanks і період 01.01.2021-31.01.2021, VV, BOTH.
Це історичний тест каталогу, не перевірка сучасних сцен. Для іншого AOI/періоду відредагуй
JSON-запит. Усі індекси в командах нижче починаються з нуля.

`doctor` показує лише наявність способу авторизації, без пароля/токена. Наявність токена
не означає, що його вже прийняв Earthdata. DNS_RESOLVED також не доводить працездатність HTTP.

`live-check` створює НОВУ папку. При помилці код завершення дорівнює 1; `validation.json`
містить невдалий етап, а `catalogue_runs` - фактичні запити/відповіді або запис помилки.
Fixture-файли ніколи не підставляються замість мережевої відповіді.

## 3. Авторизація для отримання одного burst

ASF потребує Earthdata Login. Токен зберігай локально в середовищі процесу; не надсилай у чат,
не записуй у JSON-запит, TOML, git або лог. Також підтримується локальний `.netrc` для
`urs.earthdata.nasa.gov`; на Unix права мають бути 600.

Приклад прихованого введення токена в Windows PowerShell:

```powershell
$secret = Read-Host "Earthdata token" -AsSecureString
$env:EARTHDATA_TOKEN = [System.Net.NetworkCredential]::new("", $secret).Password
try {
    insar-monitor live-check examples/fairbanks_request.json --output work/live-02 --download-one-burst
} finally {
    Remove-Item Env:\EARTHDATA_TOKEN -ErrorAction SilentlyContinue
    $secret = $null
}
```

Після цього токен не залишається в environment поточного термінала. Введений у Read-Host
секрет не показується в історії як текст команди. Сам токен тимчасово існує у пам’яті процесу.
PowerShell-приклад у цьому Linux-середовищі не виконувався.

Для bash:

```bash
read -r -s -p 'Earthdata token: ' EARTHDATA_TOKEN; echo
export EARTHDATA_TOKEN
insar-monitor live-check examples/fairbanks_request.json --output work/live-02 --download-one-burst
unset EARTHDATA_TOKEN
```

`--download-one-burst` - явний дозвіл отримати один ZIP. Без цього прапорця передаються
тільки metadata. Дані для всього стека або повна SLC не завантажуються автоматично.

## 4. Повтор після обриву

Коли вже є успішно сформований `subset.json`, повторний пошук не потрібний:

```text
insar-monitor preflight-burst work/live-02/subset.json --stack 0 --epoch 0 --burst 0 --output work/downloads
insar-monitor download-burst work/live-02/subset.json --stack 0 --epoch 0 --burst 0 --output work/downloads
```

Під час повтору налаштуй Earthdata-авторизацію знову, якщо файл ще не завантажено повністю.
Залиш той самий `cache_dir`. `.part` відновиться лише за перевіреної локальної контрольної суми,
відомої довжини та сильного ETag. Інакше починається нове завантаження без небезпечного дописування.
Пошкоджений кеш не приймається мовчки. Перед ручним видаленням конкретного пошкодженого entry
переконайся, що жоден процес його не використовує. Автоматичного очищення всього кешу немає.

За замовчуванням: архів до 512 MiB, розпаковані дані до 768 MiB, резерв 512 MiB.
Консервативний preflight на одному диску вимагає 1792 MiB вільного місця. Це верхня межа
виділення місця, не прогноз розміру burst. Відомий catalogued byte count не дорівнює розміру ZIP.
Налаштування змінюються у `[download]` TOML або `INSAR_DOWNLOAD_*`.

## 5. Що означає результат

`ARCHIVE_COMPLETE_UNVALIDATED` - ZIP переданий і локально захешований, але ще не визнаний придатним SAFE.
`DOWNLOADED_AND_STRUCTURALLY_VALIDATED` - пройдено перевірки одного burst SAFE й прив’язки до вибраного metadata.
`scientific_readiness=NOT_VALIDATED` залишається в обох випадках.

Потрібні журнали: `validation.json`, `doctor.json`, `downloads/runs/*/result.json`, кінцевий
`result.json`. Перед передаванням архіву журналів перевір приватність AOI та локальних шляхів.
Код не записує Earthdata-секрети й підписані redirect URL, але власноруч додані дані можуть бути приватними.

Після успішного реального запуску наступною задачею буде перевірка фактичних SAFE особливостей і
сумісності з рушієм. Це ще не дозвіл переходити одразу до повного PS-InSAR.
# Історичний quickstart metadata профілю

Цей документ стосується старого M0.2/API сценарію: каталог ASF, отримання одного burst і offline validation. Він не є інструкцією для Native Desktop або PS/SBAS processing. Для Windows пакета відкрийте актуальний [bundled desktop quickstart](../START_WINDOWS_UK.md); нові source-кандидат межі й acceptance — у [матриці 2026-12-05](SUPPORT_EVIDENCE_MATRIX_2026-12-05_UK.md).

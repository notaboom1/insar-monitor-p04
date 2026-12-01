# Автономний Windows-комплект 0.3.0

Архів містить вихідний код, тести, Windows x64 native DLL, модульний wheel
`dist/isce2_s1-0.3.0-py3-none-win_amd64.whl` і сім готових runtime wheels
для **CPython 3.12, Windows AMD64** у `wheelhouse/windows-cp312/`:

| Залежність | Версія |
| --- | --- |
| NumPy | 2.3.5 |
| SciPy | 1.17.0 |
| tifffile | 2026.5.15 |
| h5py | 3.16.0 |
| bpack | 1.3.1 |
| bitstruct | 8.24.0 |
| pyerfa | 2.0.1.5 |

Залежності збережені у форматі wheel із їхніми ліцензіями. Повний перелік
файлів і SHA-256 міститься в `ARTIFACT_MANIFEST.json`. Окремі перевірки
wheel та сформованого payload знаходяться в `reports/PACKAGING_INSPECTION.json`
і `reports/WINDOWS_PAYLOAD_MANIFEST.json`.

## Підключення у Windows build-середовищі host

З кореня цього артефакту, використовуючи саме приватний **Python 3.12 x64**
збірки вашої програми:

```powershell
python -m pip install --no-index --only-binary=:all: --find-links wheelhouse/windows-cp312 -r requirements-windows.lock dist/isce2_s1-0.3.0-py3-none-win_amd64.whl
python -m pip check
python -m isce2_s1 self-test --require-native
```

Це дія розробника під час збирання. Вона не виконується при запуску програми
користувачем. Для застосунку з іншим Python використовуйте відповідний
wheelhouse; CPython 3.13 підтримує рецепт збирання, але його runtime wheels
не включені до цього архіву.

## Приватний payload для інсталятора

Якщо ваш інсталятор додає власний CPython, сформуйте нову приватну папку:

```powershell
python tools/bundle_host.py stage --wheelhouse wheelhouse/windows-cp312 --wheel dist/isce2_s1-0.3.0-py3-none-win_amd64.whl --destination build/private-runtime --requirements requirements-windows.lock --python-version 3.12
```

Ця команда працює без мережі й створює `payload-manifest.json` з SHA-256
фактичних файлів. Папка призначення має бути новою. Передайте її разом із
приватним CPython своєму інсталятору. Payload містить пакет і бібліотеки,
але **не містить самого інтерпретатора Python**. Не використовуйте згенеровані
на іншій ОС допоміжні CLI launchers як entrypoint Windows-програми:
host викликає Python API модуля безпосередньо.

Альтернатива для наявного PyInstaller build: встановіть wheels у Windows
build-середовище й перенесіть collections з `packaging/host.spec` у spec
вашого entrypoint. У комплект застосунку повинні потрапити приватна native
DLL, compiled dependencies, package metadata, LICENSE і NOTICE.
`packaging/smoke_host.py` є перевірочним entrypoint, а не GUI користувача.

Кінцевий користувач встановлює вашу програму. Окремих інсталяцій ISCE2,
SNAP, conda, WSL або SAR-команд у runtime workflow немає.

## Фактичний стан перевірки

Автономне встановлення Windows wheels у payload вже виконано на Linux.
Це перевірило комплектність і сумісність вибраних wheel tags та зафіксувало
повний перелік у `reports/WINDOWS_PAYLOAD_MANIFEST.json`. PE-структуру,
exports та imports native DLL також перевірено.
Виконання Windows DLL тут не проводилося. На Windows запустіть
`tools/build_windows.ps1 -FreezeSmokeHost` для збірки MSVC, тестів,
installed self-test та execution receipts. Цей шлях використовує build
залежності, які не входять до runtime wheelhouse.

Науковий допуск конкретної сцени оформлюється окремо за
`docs/QUALIFICATION.md`: справжні SAFE/EOF/DEM, незалежні еталонні масиви,
заздалегідь задані допуски та фактичні докази Windows-виконання.

# Відтворення Windows Desktop дистрибутива

Дата фактичної збірки: 2026-11-30. Версія Python-пакета: `0.3.0`;
функціональний інкремент описано в `NATIVE_DESKTOP_02_UK.md`.

**Кінцевий користувач запускає наданий Setup.exe або розпаковує portable ZIP.**
Python, WSL, Ubuntu, conda, MATLAB і засоби компіляції окремо встановлювати
не потрібно. Цей документ призначено для Codex і розробника, який відтворює
дистрибутив на Linux x86-64. Він не є інструкцією підготовки Windows-користувача.

Фактично створено обидва файли, а не лише рецепт. Статус збірки:
`BUILT_NOT_WINDOWS_EXECUTED`. Windows-запуск, установлення та видалення ще
потребують виконання на справжній Windows. Статус науки залишається
`NOT_VALIDATED`; цифрового підпису видавця немає.

## 1. Джерела та зафіксовані входи

Збірка використовує офіційний embedded CPython, Windows wheels, Zig і NSIS.
Модель із приватним Python та вбудованими сторонніми пакетами описана в
[документації CPython](https://docs.python.org/3.14/using/windows.html#the-embeddable-package).
Сам builder працює лише з уже локальними файлами й нічого не завантажує.

| Вхід | Точний URL | SHA256 |
|---|---|---|
| CPython 3.14.10, embedded AMD64 | https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip | `90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159` |
| Zig 0.15.2, Linux x86-64 | https://ziglang.org/download/0.15.2/zig-x86_64-linux-0.15.2.tar.xz | `02aa270f183da276e5b5920b1dac44a63f1a49e55050ebde3aecc9eb82f93239` |
| NSIS 3.11-1, Debian amd64 | https://deb.debian.org/debian/pool/main/n/nsis/nsis_3.11-1_amd64.deb | `e6eb6ffb70f0df09e95dedb2d2cf55ad3c2679f7c2ae357d0c00cc4c83178690` |
| NSIS common 3.11-1 | https://deb.debian.org/debian/pool/main/n/nsis/nsis-common_3.11-1_all.deb | `103a3284c1a5356efa0aba90fdfc391c3cde8e7df8726377cef0f98471584047` |

Zig checksum також опублікований в офіційному
[індексі завантажень](https://ziglang.org/download/index.json), у записі
`0.15.2` / `x86_64-linux`. Не підмінюйте `embed-amd64.zip` іншим Python-архівом
зі схожою назвою: builder перевіряє саме наведений SHA256.

Для 36 wheels точні версії та SHA256 збережено в
[`requirements-windows-cp314.lock`](../reports/native-desktop-windows-20261130/requirements-windows-cp314.lock).
Імена оригінальних wheel-файлів і їхні розміри є в
[`payload-manifest.json`](../reports/native-desktop-windows-20261130/payload-manifest.json).
Джерело завантаження для наведених нижче команд: офіційний індекс
https://pypi.org/simple .

## 2. Підготувати Linux build host

Потрібні Linux x86-64 із сумісною glibc, Python 3.11+, `curl`, `tar`, `xz`
і `dpkg-deb`. Команди виконуються з кореня репозиторію. Каталоги цієї
інструкції відокремлені від історичного `work/native-desktop-windows-build-03`.

```bash
python3 -m venv work/windows-build-env
INSAR_BUILD_PY="$PWD/work/windows-build-env/bin/python"
INSAR_BUILD_INPUTS="$PWD/work/windows-build-inputs"
"$INSAR_BUILD_PY" -m pip install 'packaging==26.4'
mkdir -p "$INSAR_BUILD_INPUTS/wheels" "$INSAR_BUILD_INPUTS/nsis-downloads" "$INSAR_BUILD_INPUTS/nsis-toolchain"

curl --fail --location --output "$INSAR_BUILD_INPUTS/python-3.14.10-embed-amd64.zip" \
  https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip
curl --fail --location --output "$INSAR_BUILD_INPUTS/zig-x86_64-linux-0.15.2.tar.xz" \
  https://ziglang.org/download/0.15.2/zig-x86_64-linux-0.15.2.tar.xz
curl --fail --location --output "$INSAR_BUILD_INPUTS/nsis-downloads/nsis_3.11-1_amd64.deb" \
  https://deb.debian.org/debian/pool/main/n/nsis/nsis_3.11-1_amd64.deb
curl --fail --location --output "$INSAR_BUILD_INPUTS/nsis-downloads/nsis-common_3.11-1_all.deb" \
  https://deb.debian.org/debian/pool/main/n/nsis/nsis-common_3.11-1_all.deb

(
  cd "$INSAR_BUILD_INPUTS"
  sha256sum -c <<'HASHES'
90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159  python-3.14.10-embed-amd64.zip
02aa270f183da276e5b5920b1dac44a63f1a49e55050ebde3aecc9eb82f93239  zig-x86_64-linux-0.15.2.tar.xz
e6eb6ffb70f0df09e95dedb2d2cf55ad3c2679f7c2ae357d0c00cc4c83178690  nsis-downloads/nsis_3.11-1_amd64.deb
103a3284c1a5356efa0aba90fdfc391c3cde8e7df8726377cef0f98471584047  nsis-downloads/nsis-common_3.11-1_all.deb
HASHES
)
```

Продовжувати лише після успішної перевірки всіх чотирьох рядків. Розпакування
не встановлює Debian-пакети в систему:

```bash
tar -xJf "$INSAR_BUILD_INPUTS/zig-x86_64-linux-0.15.2.tar.xz" -C "$INSAR_BUILD_INPUTS"
dpkg-deb -x "$INSAR_BUILD_INPUTS/nsis-downloads/nsis_3.11-1_amd64.deb" "$INSAR_BUILD_INPUTS/nsis-toolchain"
dpkg-deb -x "$INSAR_BUILD_INPUTS/nsis-downloads/nsis-common_3.11-1_all.deb" "$INSAR_BUILD_INPUTS/nsis-toolchain"
"$INSAR_BUILD_INPUTS/zig-x86_64-linux-0.15.2/zig" version
NSISDIR="$INSAR_BUILD_INPUTS/nsis-toolchain/usr/share/nsis" \
  "$INSAR_BUILD_INPUTS/nsis-toolchain/usr/bin/makensis" -VERSION
```

Очікувані версії: `0.15.2` та `v3.11-1`. Builder очікує Zig саме за шляхом
`<inputs>/zig-x86_64-linux-0.15.2/zig`. NSIS знаходить Includes, Plugins
і Stubs через переданий `--nsis-dir`, що встановлює його `NSISDIR`.

У фактичному прогоні SHA256 Debian-пакетів звірено з `Packages.xz`, а checksum
індексу - з отриманим `InRelease`. OpenPGP-підпис `InRelease` не перевіряли,
оскільки `gpgv` був відсутній. Цю межу записано в
[`nsis-download-provenance.json`](../reports/native-desktop-windows-20261130/nsis-download-provenance.json).
Не трактуйте checksum як окрему перевірку підпису.

## 3. Windows wheels і залежності з pyproject

Історичний lock від 2026-11-30 містить 36 wheels. Перевірка поточного
`pyproject.toml` виявила, що в ньому бракує прямої desktop-залежності
`bpack==1.3.1`, `bitstruct==8.24.0` і `pyerfa==2.0.1.5`; builder правильно
зупиняє збірку на відсутньому wheel. Новий lock для Windows CPython 3.14
містить 39 wheels; SHA256 колеса PyERFA звірено з
[PyPI PyERFA](https://pypi.org/project/pyerfa/2.0.1.5/) та [PyPI h5py](https://pypi.org/project/h5py/3.15.1/):
[`requirements-windows-cp314.lock`](../reports/native-desktop-windows-20261203/requirements-windows-cp314.lock).
Його wheel має тег `cp39-abi3-win_amd64`, тому в команді нижче задано і `abi3`:

```bash
"$INSAR_BUILD_PY" -m pip download --index-url https://pypi.org/simple \
  --only-binary=:all: --no-deps --require-hashes \
  --platform win_amd64 --implementation cp --python-version 3.14 --abi cp314 --abi abi3 \
  --dest "$INSAR_BUILD_INPUTS/wheels" \
  -r reports/native-desktop-windows-20261203/requirements-windows-cp314.lock
```

Тут `--no-deps` означає, що повний уже зафіксований список задає lock-файл.
Builder додатково обходить `Requires-Dist`, extras і Windows/Python-маркери
та відхиляє відсутню чи несумісну залежність. Це перевірка metadata,
а не виконання імпортів на Windows.

Кореневі вимоги завжди походять із `project.dependencies` та
`project.optional-dependencies.desktop`. Для нового, окремо перевірюваного
оновлення їх можна сформувати без ручного дублювання:

```bash
"$INSAR_BUILD_PY" - <<'PY'
from pathlib import Path
import tomllib
project = tomllib.loads(Path('pyproject.toml').read_text())['project']
roots = project['dependencies'] + project['optional-dependencies']['desktop']
Path('work/windows-desktop-roots.txt').write_text('\n'.join(roots) + '\n')
PY
"$INSAR_BUILD_PY" -m pip download --index-url https://pypi.org/simple \
  --only-binary=:all: --platform win_amd64 --implementation cp \
  --python-version 3.14 --abi cp314 \
  --dest "$INSAR_BUILD_INPUTS/wheels-candidate" \
  -r work/windows-desktop-roots.txt
```

Це candidate resolution, не точне відтворення історичних транзитивних версій.
Для нової збірки кандидат має пройти Windows metadata-перевірку й фактичні
Windows checks; після цього створіть новий lock та evidence. Не змішуйте
кілька версій одного wheel у робочому `wheels`. Параметри вибору цільової
платформи пояснено в [документації pip download](https://pip.pypa.io/en/stable/cli/pip_download/).

## 4. Зібрати обидва артефакти

Перед запуском припиніть зміни `src/`, `pyproject.toml`, packaging templates
і C/C++ входів. Builder порівнює SHA256 джерел до та після збірки й відхиляє
результат, якщо знімок змінився. Вихідний каталог мусить бути новим.

```bash
"$INSAR_BUILD_PY" scripts/build_native_desktop_windows.py \
  --inputs "$INSAR_BUILD_INPUTS" \
  --output-dir work/native-desktop-windows-rebuild-01 \
  --nsis "$INSAR_BUILD_INPUTS/nsis-toolchain/usr/bin/makensis" \
  --nsis-dir "$INSAR_BUILD_INPUTS/nsis-toolchain/usr/share/nsis"
```

Результат містить payload-каталог, portable ZIP, Setup.exe, `build-report.json`,
`source-snapshot.json`, журнали компіляції та точний список uninstall-файлів.
Для Setup потрібні обидва аргументи NSIS. Без `--nsis` створюється лише ZIP.

У payload входять приватний `python/pythonw.exe`, `python/python.exe`, wheels,
три Python-пакети, UI, реальний Fernandina crop з frozen reference, ліцензії
та native DLL. ISCE DLL береться з наявного перевіреного файла
`src/isce2_s1/lib/isce2_s1_native.dll`; джерело й попередня збірка описані в
`third_party/isce2_s1/prebuilt/windows-x86_64/`. Його SHA256:
`3ab546f507ac7805b6259597b7c17e4177897d553aed609f5d03c58b6a70a866`.
PS DLL та Unicode launcher реально компілюються Zig під Windows AMD64.
Launcher передає аргументи програмі через `CreateProcessW`, чекає завершення
та повертає її exit code. Shell не використовується.

`python314._pth` задає приватні import paths та `import site` для bootstrap
DLL із wheels. Launcher і worker запускають Python з `-B`, щоб не створювати
невраховані `__pycache__`. Installer працює для поточного користувача,
відхиляє непорожній каталог, а при помилці видалення власного файла зберігає
uninstaller і Windows Apps registration. Дані jobs/logs залишаються окремо.
Ці гілки інсталятора скомпільовані; Windows-поведінку ще потрібно перевірити.

## 5. Фактичний результат і межі перевірки

Початковий каталог артефактів:
`work/native-desktop-windows-build-03/`.

| Артефакт | Розмір, bytes | SHA256 |
|---|---:|---|
| `InSARMonitor-0.3.0-windows-x86_64-Setup.exe` | 61 474 945 | `7fbada57437e14e9d4e57610e7434cdaa91d5a558e9ac35a21236e473195ba42` |
| `InSARMonitor-0.3.0-windows-x86_64-portable.zip` | 99 857 628 | `fe196e9a9da94899ca43428909e5a6b63cf628e79c5d253f697781ce9286c5ad` |

Збірка тривала 219,17 s. Payload: 6 485 файлів, 308 511 692 bytes.
Перевірено AMD64 для всіх 273 PE-файлів payload, обов'язкові ABI exports,
звичайні й delay imports; неврахованих non-system DLL не виявлено.
NSIS wrapper використовує звичайний I386 Unicode stub і перевіряє Windows
x86-64 перед установленням AMD64 програми. Вміст кожного ZIP member звірено
за розміром і SHA256; зайвих або дубльованих entries немає.

Повні докази знаходяться в
[`reports/native-desktop-windows-20261130/`](../reports/native-desktop-windows-20261130/):
`build-report.json`, `payload-manifest.json`, `source-snapshot.json`,
`artifact-verification.json`, lock-файл, provenance та `logs/`.
Маніфести фіксують байти й залежності; вони не доводять автентичність видавця,
завантаження DLL на Windows чи фізичну правильність вимірювання.

Наступний executable check на чистій Windows використовує приватний Python
і реальний launcher. У PowerShell задайте існуючі шляхи `$Bundle` і `$Repo`
та новий шлях `$Evidence`:

```powershell
& "$Bundle\python\python.exe" -I -B "$Repo\scripts\check_native_desktop_windows.py" `
  --bundle-dir "$Bundle" --output-dir "$Evidence"
```

Тест перевіряє bundled native libraries, справжній worker і frozen Fernandina
числа. Він не замінює окрему перевірку Setup, uninstall, default browser,
інтерактивного UI та сценаріїв блокування файлів. Workflow
`.github/workflows/native-desktop.yml` окремо готує виконання source/wheel
на Windows. До фактичного результату цих прогонів Windows acceptance
залишається непідтвердженим; жоден із них автоматично не підвищує науковий статус.

Точні SHA256 уже наданих ZIP/Setup наведено для перевірки цих файлів.
Повторна збірка з тими самими входами не заявлена bit-for-bit reproducible:
timestamps, PE metadata й архівування можуть змінити фінальний хеш. Потрібно
зберігати новий build report і порівнювати вміст та перевірки, не переписуючи
історичне evidence.

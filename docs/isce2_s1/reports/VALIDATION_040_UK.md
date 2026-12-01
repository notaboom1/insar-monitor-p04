# ISCE2 S1 Embedded 0.4.0: перевірки цієї зміни

**Платформа:** Linux x86_64, Python 3.13.5, NumPy 2.3.5,
SciPy 1.17.0, pytest 9.0.2. Наявні офлайн Python-залежності `bpack`,
`bitstruct`; native Linux C++ бібліотека зібрана локально з вихідного коду.

**Ціль:** перевірка коду S1C/D internal calibration, AUX-selection, RAW-to-
focus synthetic regression, fail-closed реального еталонного corpus runner.

Наскрізні сценарії в тестовій базі **синтетичні** і не є науковою
валідацією реальних супутникових продуктів.

### Виконано

```
PYTHONPATH=/mnt/data/isce2_work/offline_deps:src:. python -m pytest -q \
    tests/test_raw_calibration.py tests/test_raw_calibration_focus.py \
    tests/test_s1cd_calibration.py tests/test_aux_selection.py
```

Результат початкового запуску: **34 passed** (до фінального додаткового тесту знака).

Ширший набір з 28 тестових модулів, включно з ICU, native geometry,
raw decode/focus, host integration contracts, reference comparison,
export, aux selection та tests original subset: **430 passed, 1 skipped,
23 subtests passed**.

Фінальний широкий прогін включав тест `subtract_from_processing_epoch`:
`430 passed, 1 skipped, 23 subtests passed in 10.09s`.

### Середовище обмежує повний прогін

Повний pytest на цьому Linux host **не пройшов стадію збору** через
відсутній `pyerfa` (`ModuleNotFoundError: erfa`). Він потрібен для
Earth orientation / attitude tests, але доступний у зафіксованому Windows
wheelhouse. Не створювали штучну заміну `erfa` задля зеленого результату.

### Бінарні дані

Використано **незмінений Windows DLL** ABI-1 із випуску 0.3.0,
SHA-256 `69f6a7f6e75ca715af6b0703ea0500a4a099e85ff8bf0b1acd1ed44867ebeb00`.
Новий wheel має версію Python-пакета 0.4.0 і додатковий модуль
`aux_selection.py`; PE AMD64 та імпорт DLL перевірені офлайн. Збірки й
запуску цього wheel на Windows у поточній сесії **не було**.

### Не підтверджено

- Абсолютна IPF-еквівалентність профілів `ExtendedTapered/ExtendedFlat`.
- Реальна S1C/D Level-0 сцена з відповідною поточною серією AUX та IPF-L1.
- Знак ненульового `azimuthTimeBias` у порівнянні з незалежним IPF/SAR
  геолокаційним еталоном.
- Розгортання/фокусування справжнього стеку на Windows і Windows installer.
- Еквівалентність **усім** ISCE2 алгоритмам поза обраним Sentinel-1 scope.

Статус: **SCOPED_IMPLEMENTATION_TESTED / WINDOWS_NOT_TESTED /
REAL_MISSION_IPF_PARITY_NOT_VALIDATED**, `scientific_acceptance=false`.

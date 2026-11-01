# Windows і середовище обробки ISCE2

Програма та її інтерфейс залишаються у Windows. WSL2 потрібен як окреме
Linux-середовище для перевірки затвердженого SAR-процесора ISCE2. Це не
перехід користувача на Linux і не початок production P1.2. Остаточне
процесорне розгортання має зберегти затверджений контейнерний контракт.

## Перевірено 11 жовтня 2026

- Windows 10, збірка 19045; приблизно 16 GiB оперативної пам'яті.
- Процесор повідомляє підтримку SLAT, але VirtualizationFirmwareEnabled=false.
- HypervisorPresent=false. Робочий WSL2 не підтверджено.
- Поточний процес не має прав адміністратора; читання стану Windows-компонентів потребує elevation.
- На C: приблизно 25 GiB вільного місця під час перевірки; це не гарантія достатнього scratch для обробки стеку.

## Наступні дії

1. Зберегти роботу, увійти в BIOS/UEFI та ввімкнути віртуалізацію процесора:
   зазвичай Intel Virtualization Technology / VT-x або AMD SVM Mode.
   Точний пункт залежить від виробника. Не змінювати інші налаштування.
2. Повернутися у Windows. Відкрити PowerShell **від імені адміністратора** та
   запустити сценарій з репозиторію:

   ```powershell
   & 'C:\Users\Юрченко Микола\Downloads\insar_monitor_codex_handoff\insar-monitor-p04\scripts\Enable-IsceWslPrerequisites.ps1'
   ```

   Він перевіряє віртуалізацію, вмикає лише WSL та VirtualMachinePlatform,
   не встановлює дистрибутив і не перезавантажує комп'ютер автоматично.
   Якщо політика Windows блокує сценарій, зберегти текст помилки; не
   вимикати системну політику виконання глобально.
3. Якщо показано RestartNeeded=True, зберегти роботу й перезавантажити Windows.
4. Повторно перевірити WSL. Лише після цього вибрати й встановити окреме
   Linux-середовище, зафіксувати версії/розмір залежностей ISCE2 та перевірити
   compiled extensions і topsStack. ISCE2 ще не встановлено й не запущено.

Під час цього кроку не завантажувалися Linux, SAR-дані або процесорні пакети.
Сценарій підготовлено, але системні компоненти ним ще не змінювалися.
P1.1 залишається OPEN, scientific_readiness: NOT_VALIDATED.

Джерела: [встановлення WSL](https://learn.microsoft.com/en-us/windows/wsl/install),
[ручне ввімкнення компонентів](https://learn.microsoft.com/en-us/windows/wsl/install-manual),
[віртуалізація Windows](https://support.microsoft.com/en-us/windows/experience/enable-virtualization-on-windows),
[ISCE2](https://github.com/isce-framework/isce2).

## Варіант WSL1 без BIOS (дозволений користувачем)

Для дослідної перевірки ISCE2 готуємо WSL1. Він не потребує VirtualMachinePlatform або зміни BIOS; це не підтверджує сумісність ISCE2 і не замінює майбутній контейнерний контракт.

`scripts/Enable-IsceWsl1.ps1` вмикає тільки Microsoft-Windows-Subsystem-Linux з NoRestart, перевіряє права адміністратора та записує результат у `work/wsl1-feature-enable-20261011.json`. Сценарій не встановлює дистрибутив, не змінює глобальну політику PowerShell і не перезавантажує комп'ютер. Запуск через Windows RunAs може вимагати натискання «Так» у системному запиті UAC. Якщо сценарій заблоковано політикою, не обходити її автоматично: перевірити причину.

Якщо звіт містить RESTART_REQUIRED, перед наступними кроками потрібно зберегти роботу і вручну перезавантажити Windows. Після цього окремо перевіримо версію WSL і встановлення обраного дистрибутива саме у WSL1. Не використовувати попередній WSL2-сценарій для цього варіанта.

### WSL1 setup progress (2026-10-11)

The firmware-virtualization requirement applies to WSL2. For the authorized WSL1 experiment, after the user enabled the Windows Subsystem for Linux component and restarted, `wsl --set-default-version 1` succeeded and Ubuntu installed. `wsl --list --verbose` reported Ubuntu as `Installing`, version `1`. Open Ubuntu from the Windows Start menu and complete first-run local username/password setup. The password is invisible during typing and must stay private. Then continue with ISCE2 package/runtime validation. No SAR data downloaded and no scientific processing performed.

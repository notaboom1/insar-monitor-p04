# Аудит інтеграції PS-InSAR Engine 0.2.0

Дата аудиту: 2026-12-01. Джерело: `E:\project_insar\workspace\psinsar_windows_source_0.2.0\psinsar_windows`.

## Наявна архітектура

- API — локальний FastAPI metadata control plane. `POST /v1/processing/runs`
  повертає 501; durable run store, прогрес та cancellation API відсутні.
- Є single-swath і scene-stack адаптери embedded ISCE2 у
  `processing/isce2_embedded.py` та `processing/isce2_scene_embedded.py`.
  Вони створюють географічні IFG stack і radar geometry продукти.
- `processing/ps.py`, `processing/stamps.py`, `processing/auto.py` та
  `workers/sar.py` — явні TODO модулі. Classic PS не виконується.
- SBAS/MintPy адаптери очікують topsStack layout; вони не читають напряму
  `ifgramStack.h5` / `geometryRadar.h5` від embedded engine.
- Поточна статична UI дозволяє discovery та subset planning, без processing
  runs, карти PS-результатів або перегляду часових рядів.
- Python runtime та окремий installer усієї програми не зібрані. Наявна DLL
  ISCE2 і її wheel packaging не є комплектом PS engine або installer.

Деталі фактичних перевірок embedded ISCE2 та обмежень —
`docs/isce2_s1/HOST_INTEGRATION_REPORT_UK.md`.

## Контракт наданого engine

Engine 0.2.0 містить готові чисельні модулі в `src/psinsar`, C++ kernel,
NDJSON worker, Python adapter, Windows bundle scripts та 308 tests. Його
`psinsar.stack/1` вимагає вже суміщений стек `phase_rad[N,T]`, календарні
дати й один master, фактичну довжину хвилі, фазову конвенцію, підписану
`topo_phase_per_m`, координати в метрах і справжню SLC amplitude або
amplitude dispersion. Результат має відносний LOS, додатний до супутника.
Реалізація не заявляє повної чисельної еквівалентності StaMPS.

## Різниця та межа upstream адаптера

Embedded ISCE2 scene export наразі не надає валідованого PS `Stack`: у ньому
немає готової вибірки point-wise SLC amplitudes/dispersion, PS candidate IDs
або підтвердженої інтерферометричної мережі з єдиною опорою у формі engine.
`geometryRadar.h5` містить geometry products, але сам по собі не встановлює
потрібну signed phase derivative та metric point coordinates у контракті
PS engine. Їх треба формувати з фактичних source arrays та метаданих і
перевіряти перед запуском; ім'я шару, типові кути чи нульові значення цього
не заміняють.

Джерельний аудит `docs/isce2_s1/SOURCE_AUDIT.md` задає
`reference_times_conjugate_secondary` для IFG. Контракт PS engine нормалізує
до `secondary * conj(reference)`, отже адаптер має явно змінювати знак як
фази, так і signed DEM derivative. Не можна виводити знак із карти чи
переставляти LOS convention: embedded processing і engine мають різні
phase/product roles.

Поки цей міст не побудовано й не перевірено на справжніх upstream arrays,
кнопка запуску PS не повинна приймати звичайний scene output як готовий
prepared stack. StaMPS MAT importer engine є окремим контрольованим шляхом,
а не автоматичним джерелом даних основної програми.

## Точки інтеграції

1. Додати незмінений пакет `psinsar` до `src/` із його ліцензією та
   regression suite; зберегти engine/version/build identity у provenance.
2. Реалізувати перевірений upstream-to-Stack adapter лише для набору даних,
   де всі поля `psinsar.stack/1` однозначно доступні; reject неповні або
   неоднозначні geometry/reference/sign inputs.
3. Запускати engine поза HTTP та UI loop через його owned NDJSON worker або
   in-process job worker із progress, cancel, timeout, resource bounds,
   recovery та перевіркою artifacts.
4. Підключити persisted run/results до API і поточної статичної UI; показувати
   LOS sign/units, окремі references, NaN/missing values та окремо
   computational/scientific quality statuses.
5. Зібрати повний runtime/worker і вбудувати його до installer основної
   програми; перевірити це на Windows. Linux або пакетний smoke test не є
   Windows release acceptance.

## Наукові й платформні release gates

Постачальник engine повідомляє 308 passed для свого suite, реальну обробку
окремого MAT stack, але не наводить pinned StaMPS чисельний parity run,
незалежну геодезичну точність, Windows native execution чи перевірку installer
основної програми. Ці результати не переносяться на інтегрований продукт.
Реальна обробка входів цього репозиторію та Windows installer залишаються
`NOT_TESTED` до фактичного виконання; наукове приймання — `NOT_VALIDATED`.

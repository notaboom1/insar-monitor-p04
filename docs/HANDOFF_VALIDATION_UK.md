# Фактична перевірка Codex handoff

Дата: 7 жовтня 2026 року. База: insar_monitor_m02.zip, application 0.3.0.
Це повторна локальна перевірка та пакування, не новий InSAR інкремент.

## Результати

| Перевірка | Фактичний результат | Межа |
|---|---|---|
| Наданий M0.2 перед змінами handoff | 256 passed, 2 skipped | Локальні тести наданого ZIP |
| Пакет із handoff-тестами | 295 passed, 2 skipped | 39 нових repository/placeholder checks |
| Початкові runtime source | 26/26 побайтово незмінні | Python та static HTML/CSS/JS |
| pyproject.toml і обидва dependency constraints | Побайтово незмінні | Нових runtime dependencies немає |
| Повний погоджений architecture document | Побайтова копія | Жодного перепроєктування |
| Оригінальний package architecture document | Побайтово незмінний | Історичний core design також збережено |
| Wheel build | PASSED | setuptools, no build isolation, no dependency downloads |
| Wheel install/import поза source tree | PASSED | Окремий target, але залежності вже наявні у середовищі |
| Installed CLI help | PASSED | Реальні paths і entry point |
| Installed /health, /ui/, JS/CSS | HTTP 200 | FastAPI TestClient, не браузерна visual QA |
| Installed /v1/processing/runs | HTTP 501 | Немає fake SAR product |
| Поточний JavaScript | node --check пройшов | Тільки синтаксис static client |
| TODO frontend npm run dev | Очікуваний exit 1 із NOT IMPLEMENTED | Не вдає запущений React app |
| Offline consistency checker | Детальний PASSED report у project_check.json | Source imports/config/dependency pins/paths |
| Live ASF, Earthdata, radar download | Не запускалися у handoff-задачі | Старі failure evidence не замінені успіхом |
| Docker, Windows/macOS, чистий venv із PyPI | Не перевірялися | Не заявляється переносимість/production/scientific accuracy |

Нові TODO files - лише docstrings/comments, markers та empty TypeScript export.
Вони не підключаються до чинного API/CLI, не створюють network calls чи fake calculations.
Tests перевіряють їхній import та чесне позначення NOT IMPLEMENTED.

## Що змінено порівняно з наданим ZIP

З початкових 118 файлів змінені тільки README.md, .gitignore та rebuilt dist wheel.
Жоден початковий файл не зник. Старий README збережено як docs/README_M02.md.
Усі зміни й додані paths перелічено в FILES.md / HANDOFF_MANIFEST.json.
SHA256 comparison: reports/handoff/preservation.json.
Оригінальний SHA256 файлів архіву: reports/handoff/source_inventory.json.

## Команди та середовище

Linux x86_64, Python 3.13.5. Використано встановлені версії залежностей, що збігаються
з pyproject.toml. `python -m pip install --no-deps --target ...` із built wheel не є
перевіркою чистого завантаження dependency environment. Node використано лише для
наявного JavaScript та expected-failure команди TODO frontend.

```bash
python -m pytest -q --junitxml=reports/handoff/pytest.xml
python scripts/check_project.py --report reports/handoff/project_check.json
python -m pip wheel --no-deps --no-build-isolation --no-cache-dir . --wheel-dir dist
node --check src/insar_monitor/web/app.js
```

Для звичайної роботи Codex записувати звіти в work/ або новий reports directory,
не перезаписувати historical M0/M0.1/M0.2/handoff evidence.

## Докази

- reports/handoff/baseline_pytest.txt і .xml: повтор початкового M0.2.
- reports/handoff/pytest.txt і .xml: тести handoff snapshot.
- reports/handoff/project_check.json: версії, усі runtime imports, config/paths і warnings/errors.
- reports/handoff/wheel_build.txt, wheel_install.txt: збірка/встановлення.
- reports/handoff/installed_smoke.json, installed_smoke_stderr.txt, installed_cli_help.txt: smoke поза source.
- reports/handoff/javascript_syntax.txt, frontend_placeholder.txt: межі frontend-перевірки.
- reports/handoff/preservation.json, source_inventory.json: незмінність бази й архітектури.
- HANDOFF_CHECKSUMS.sha256: hashes поточної передачі; не цифровий підпис провайдера.

## Наступний реальний gate

TODO.md P0.1/P0.2 на машині Codex із доступом до ASF; далі окремо дозволений P0.3
із локальним Earthdata, одним справжнім burst ZIP, SAFE validation і вимірюванням bytes.
Наявність skeleton processing files не є дозволом автоматично переходити до PS/SBAS.

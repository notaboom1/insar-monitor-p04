# Передача InSAR Monitor у Codex

Пакет є локальним репозиторієм source files, не текстовим макетом. Архітектура збережена.
Application version 0.3.0, останній функціональний інкремент M0.2.

## Як відкрити

1. Розпакувати ZIP: корінь `insar-monitor-codex/` містить README.md, AGENTS.md і pyproject.toml.
2. Відкрити саме цей корінь у терміналі/редакторі. У Codex CLI виконати `codex` із кореня.
   Передавати вручну всі файли у prompt не потрібно; агент працює з локальним каталогом.
3. За потреби створити локальний Git baseline: `git init`, перевірити `git status`, потім
   `git add .` та `git commit -m "chore: import InSAR Monitor M0.2 handoff"`.
   Перед commit переглянути diff на secrets/private AOIs. Нічого не push автоматично.

Офіційні інструкції OpenAI, перевірено 07.10.2026:
- https://developers.openai.com/codex/cli/
- https://developers.openai.com/codex/guides/agents-md/

AGENTS.md має контекст і правила. В ньому немає вимоги вимикати approvals/sandbox,
створювати credentials або отримувати необмежені дані. Локальний CLI - найкоротший шлях
передати вже розпакований source tree; web/remote GitHub setup тут не налаштовується.

## Перший prompt

Скопіювати CODEX_START_PROMPT.txt з кореня. Він дозволяє baseline та metadata-only live
validation і забороняє починати PS/SBAS, замінювати архітектуру або самостійно скачувати SLC.
Після цього окремо можна дозволити один burst відповідно до TODO.md P0.3.

## Команди перевірки

Встановлення/активація - README.md. Після встановлення:

```bash
python scripts/check_project.py --report work/project-check.json
python -m pytest -q
insar-monitor doctor --output work/doctor.json
insar-monitor live-check examples/fairbanks_request.json --output work/live-codex-01
```

`work/live-codex-01` має бути новим каталогом. Змінити його ім’я для нового запуску,
не видаляти старі докази. `doctor` перевіряє DNS/наявність credentials; не доводить,
що API працює. Offline pytest не доводить успішне звернення до ASF.

## Межі передачі

Нові TODO-файли позначають погоджені responsibilities, не фіксують вигадані сигнатури
майбутніх adapters чи database schema. Реалізовані модулі збережено побайтово.
Source/architecture hashes і усі наявні local checks наведено в reports/handoff/.
Файловий інвентар містить також збережені історичні журнали й attribution fixtures.
Ні Windows/macOS/Docker, ні наукові вимірювання не вважаються перевіреними автоматично.

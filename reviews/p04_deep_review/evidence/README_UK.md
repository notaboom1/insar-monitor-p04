# Свіжі докази рев’ю

Ці файли не є науковим validation dataset. Вихідний архів не модифіковано.

- baseline.txt / baseline.xml: фактичний запуск звичайної suite,581 passed/5 failed/5 skipped.
- coverage_run.txt / coverage.json: повтор suite із statement coverage, не branch або science accuracy.
- environment.json: фактичне середовище цього рев’ю; це не lockfile для production.
- reproduce_deep_review.py / reproductions.json:17 нових bounded synthetic probes, actual functions, mock HTTP без network.
- reproduce_ui_race.cjs / ui_race.json:actual app.js у Node VM з test-only DOM, deterministic stale-response scenario.
- reproduce_previous_findings.py / previous_findings_rechecked.json: повтор старих checks у цьому рев’ю; checksum-rejection control і математичний closure example не є новими багами.
- static_python_inventory.json: AST усіх185 original Python files, без небезпечного import scripts.
- source_inventory.json / input_integrity.json: original328 файлів і незмінність source.
- file_review_methods.json: review-method register; інвентаризація відділена від ручного аналізу.
- external_code_references.json: статичні references на dynamic/external code; не повний runtime dependency graph.
- wheel_source_comparison.json: свіже порівняння wheel/source.
- review_summary.json: машинозчитаний підсумок із чесними межами.

## Відтворити на незміненому p04

Працювати з ізольованою копією на Linux/POSIX у compatible test environment. R13 використовує власні process groups; R16/R17 перевірені на POSIX. На Windows ці cases треба адаптувати як окремі platform tests, не запускати навмання. Не вводити credentials. Probes не завантажують SAR.

```bash
PYTHONDONTWRITEBYTECODE=1 INSAR_LIVE_TEST=0 python scripts/run_workspace_pytest.py -q
PYTHONDONTWRITEBYTECODE=1 python /path/to/review/evidence/reproduce_deep_review.py /path/to/p04 /new/path/probes.json
PYTHONDONTWRITEBYTECODE=1 python /path/to/review/evidence/reproduce_previous_findings.py /path/to/p04 --output /new/path/previous.json
node /path/to/review/evidence/reproduce_ui_race.cjs /path/to/p04 /new/path/ui.json
```

Перша команда виконується з project root. Усі output paths мають бути новими і не збігатися з inputs/збереженими доказами. Не передавати --help першому Python probe: це простий standalone script із positional argv, його usage написаний у header. Master prompt слід розуміти як «прочитати usage/header», не запускати довільні diagnostic scripts з --help.

Probes фіксують поведінку поточного snapshot. Після виправлення reproduced=false є очікуваним для виправленого кейсу; оформити repository regression tests з правильними assertions. Нульовий exit самого probe runner не є proof відсутності probe_errors: читати JSON.

Жодні історичні reports із джерела не скопійовані сюди під виглядом свіжих. Absolute /mnt/data paths у logs належать лише review environment.

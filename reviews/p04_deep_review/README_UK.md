# p04: пакет поглибленого рев’ю для Codex

Це **review/prompts/evidence**, не змінений source project. Оригінальний код і дані не редагувалися. Архів-джерело: insar-monitor-p04-main (1).zip, SHA256 31e6d7ea814f4824425bd5084911878f508bec50f42ef94a70a7d870f00ac0d0.

## З чого почати

1. AUDIT_UK.md: детальні D01-D28 та G01-G06, докази і межі висновків.
2. FINDINGS.json і SOURCE_EXCERPTS.md: machine-readable findings і точні рядки коду.
3. REVIEW_COVERAGE.md: усі328 original files і фактичний метод перевірки.
4. prompts/00_MASTER_FIX_SEQUENCE_UK.md: перше послідовне завдання Codex.
5. prompts/01_RUN_ADMISSION_RULES_UK.md: mandatory readiness rules, які треба реалізувати в програмі.
6. MODULE_COMPLETION_MATRIX.md і prompts/02-20: окремі задачі завершення модулів.
7. evidence/README_UK.md: свіжі tests, probes, coverage, source integrity і команди відтворення.

## Передача Codex

Розпакуй цей пакет поряд із канонічним project checkout або у нову docs/review-папку, не замість src і не поверх reports користувача. Дай Codex шлях до review pack та проси прочитати00_MASTER_FIX_SEQUENCE_UK.md. Перший інкремент навмисно обмежений baseline і D01-D03; після звіту зупинка.

Не передавати всі19 модульних prompts як один наказ зробити все та запустити full run. Вони задають окремі acceptance scopes; потрібна гілка вибирається матрицею. Цей review не має доступу до позарепозиторного останнього ZEGV/CBW1 run.

## Результат перевірки

581 passed,5 failed,5 skipped у свіжому baseline. 17 Python contract observations та1 JavaScript state race відтворені додатково. Це software evidence, не наукова валідація SAR. Всі328 source files незмінні. Деталі/кваліфікації обов’язкові: не всі28 findings є однаково доведеними runtime bugs.

SHA256SUMS.txt дозволяє перевірити цілісність цього review pack. Він не є підписом провайдера або сертифікатом фізичної точності.

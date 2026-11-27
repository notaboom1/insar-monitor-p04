# Додаток до AGENTS.md: не замінює чинні інструкції

1. Архітектура погоджена. Зміни тільки в межах поточного prompt; ніякого rewrite заради нового дерева директорій.
2. Required module readiness обчислюється execution/quality layer з evidence, не ручним bool, імпортом модуля або числом тестів.
3. LOCAL_TEST_SUITE, bounded real pilot, full diagnostic processing і SCIENTIFIC_RELEASE - різні профілі. Діагностичний pilot може створити відсутні science evidence, але не обійти structural/resource/data-integrity gates.
4. Missing, skipped або stale required evidence блокує відповідний профіль. Optional PS/CDSE/AUTO/forecast не блокують гілку, яка їх не використовує. Full SBAS не потребує готового PS.
5. Primary inputs, native outputs і historical reports незмінні. Output alias/input overwrite, незнайомий partial та non-owned cache entry відхиляються до запису.
6. Exit0 не є successful artifact або science proof. Завершення stage - після required output checks і атомарного receipt. Failure після native exit0 лишається FAILED.
7. Full run тільки після software readiness, bounded pilot, frozen plan/resource budget/checkpoints і окремої команди користувача. Не повторювати дводенний run для перевірки orchestration.
8. Синтетичні дані/mock HTTP дозволені тільки в явних tests, ніколи як fallback working catalogue/SAR.
9. GNSS, призначений для independent validation, не обирає SAR integer cycles, masks або reference. Science ambiguity не лікується зміною enum, порогів або підгонкою uncertainty.
10. SOURCE/engine/input/config/policy identity визначає чинність evidence. Історичний count не переносити у fresh report; unknown фізичний параметр не робити нулем.
11. Кожен інкремент повертає diff, actual tests і limitations, update readiness тільки за підтвердженим scope; після цього stop.

Повний контракт і acceptance tests: prompts/01_RUN_ADMISSION_RULES_UK.md.

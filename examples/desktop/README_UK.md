# Приклади Native Desktop і comparison

Це шаблони для форми Native Desktop і API `insar-validation-protocol/2`. Вони валідні JSON, але шляхи, hashes, IDs, дати та support треба замінити під власні перевірені продукти. Нульовий `grid_id` у шаблоні SBAS навмисно є заповнювачем і не відповідає реальній сітці.

## Candidate job kinds

- `ps`, `sbas`: підготовлені продуктові файли.
- `safe_ps`, `safe_sbas`: набір локальних SAFE + DEM + явний `pair_config`; ESD вимагає prior для точних acquisition IDs та позитивний суміжний burst overlap.
- `scene_ps`, `scene_sbas`: локальні per-swath preparation manifests та спільний заданий grid.

Усі шість job kinds повертають фінальний PS/SBAS продукт; comparison посилається на `product_index` цього завершеного parent job. Схему запиту конкретного методу спершу створіть у desktop UI та пропустіть через preflight.

## Preregistration перед candidate job

1. Скопіюйте policy та план потрібного продукту нижче.
2. Підставте actual `point_ids` або pixels, grid ID, datum anchor і reference date.
3. Заморозьте policy до candidate start і виберіть унікальний protocol ID.
4. Увімкніть preregistration у UI перед натисканням **Додати до черги**.

Протокол фіксує hash candidate request, preflight inventory, policy, observation plan, заявлену support, exclusions і processing scope. Непорожні `predeclared_exclusions` наразі не підтримуються: відразу вкажіть точну множину обраних спостережень. Виявлені під час порівняння exclusions будуть у звіті.

## Independent references

- PS descriptor має бути `independent_ps_reference` із canonical result, receipt, geometry/time contract, geometry assets і engine provenance. Інший звичайний local PS job не є незалежним reference.
- SBAS descriptor див. [MintPy template](mintpy_sbas_reference.template.json). Вставляйте реальні file hashes і pinned upstream engine artifact. Перевірений локальний receipt доводить цілісність описаного набору, але не його фізичну незалежність або точність.

Числовий `NUMERICAL_PASS` — лише результат зіставлення declared support та tolerances. Він не змінює `scientific_readiness=NOT_VALIDATED`.


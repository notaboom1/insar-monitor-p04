# Контракт admission для scoped scientific evaluation

Це контракт приймання результату незалежного evaluator, а не сам evaluator і не критерій наукової точності. Команда `assess-science-readiness` повторно перевіряє поточні HDF5-продукти/lineage, якість evidence ledger та прив’язки evaluator receipt. Вона не запускає SAR обробку і не обчислює геодезичні залишки.

## Обов’язкові прив’язки

Evaluator receipt має містити:

- `schema_version: "1.0"`, `kind: "SCOPED_GEODETIC_EVALUATION_RECEIPT"` та рішення `PASS`, `FAIL`, `INCONCLUSIVE` або `BLOCKED`;
- SHA-256 повного frozen scope, SHA-256 коду evaluator і SHA-256 versioned policy thresholds;
- точні `fit_observation_ids`, `validation_observation_ids`, `fit_control_ids` і `validation_control_ids`; observation/control IDs у scope мають збігатися з validation IDs у receipt;
- успішний prior-use audit і підтвердження, що scope/config/thresholds були зафіксовані до доступу до controls;
- окремі SHA-256 для fit evidence та held-out validation evidence. Ledger перевіряє байти й забороняє повторне використання тих самих хешів між source та holdout;
- актуальні хеші `timeseries.h5`, execution record, launch receipt та engine build digest, що мають збігтися з поточною HDF5 lineage;
- phase-branch disposition та його доказ; неоднозначна гілка лишається `INCONCLUSIVE`;
- кількість validation спостережень, максимальний абсолютний і стандартизований залишок, reviewer-approved межі та ID затвердження;
- покриття uncertainty для SAR, GNSS, ARP-to-reflector tie, LOS geometry, атмосфери, часової репрезентативності та reference.

`PASS` приймається лише коли всі локальні evidence gates перевірені, scope і source hashes актуальні, validation IDs незалежні від fit IDs, а заявлені метрики не перевищують затверджених меж. Метрики та фізична незалежність даних залишаються обов’язком scoped evaluator і незалежного reviewer; різні файли або різні хеші самі по собі незалежності не доводять.

## Розділені стани

- `execution.status` описує supervised native process.
- `software_capability.status` описує engine build і HDF5 validator runtime, зафіксовані під час перевірки.
- `product_validation.status` описує тільки структурну HDF5 перевірку й lineage.
- `quality_evidence.status` описує перевірку файлів ledger.
- `scientific_decision` може бути `PASS`, `FAIL`, `INCONCLUSIVE` або `BLOCKED`.

Тільки актуальне scoped evaluator рішення `PASS` може дати `scientific_readiness: VALIDATED_PASS`. Усі відсутні/невідповідні докази дають `BLOCKED` і `NOT_VALIDATED`; successful execution, HDF5 структурний PASS або ledger PASS окремо наукову готовність не змінюють.

## Поверхні доступу

- CLI: `insar-monitor assess-science-readiness <scope.json> <mintpy-work-dir> <ledger.json> <evaluator-receipt.json> --launch-receipt <receipt.json> --output <assessment.json>`.
- API `GET /v1/science/readiness` є read-only і повертає `BLOCKED / NOT_VALIDATED`, бо metadata API не має persisted run/evidence store.
- API `POST /v1/processing/runs` залишається `501`; metadata API не запускає processing або release.

Поточний draft ZEGV scope не містить frozen validation IDs, thresholds чи pixel/control mapping. Наявні HDF5, execution receipt, GNSS tie та незалежні observation files відсутні, тому поточна admission оцінка очікувано `BLOCKED`.

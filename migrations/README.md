# TODO P2.1: PostgreSQL/PostGIS migrations

Approved entity list: docs/ARCHITECTURE_APPROVED_UK.md, A3.
Implementation boundary: src/insar_monitor/storage/postgres.py.

No migrations have been implemented. No empty SQL migration is presented as a database schema.
Define and test the approved project/AOI/acquisition/stack/run/artifact/reference/control/
quality/product/hotspot/forecast entities, spatial indexes and transactional leases when P2.1
is authorized. Select a migration tool within that implementation task; do not invent an
already agreed ORM/schema or replace PostgreSQL/PostGIS with an embedded database.

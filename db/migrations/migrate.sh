#!/usr/bin/env bash
set -euo pipefail
: "${ORDERS_DB_PASSWORD:?Falta ORDERS_DB_PASSWORD}"

for migration in /migrations/[0-9][0-9][0-9]-*.sql; do
    [ -f "$migration" ] || continue
    version=$(basename "$migration")
    checksum=$(sha256sum "$migration" | cut -d ' ' -f 1)
    psql --no-psqlrc --set ON_ERROR_STOP=1 \
        --set migration_version="$version" --set migration_checksum="$checksum" \
        --set migration_file="$migration" <<'SQL'
BEGIN;
-- Serializa las migraciones si dos procesos intentan ejecutarlas juntos.
SELECT pg_advisory_xact_lock(724105331);
CREATE TABLE IF NOT EXISTS schema_migrations (
    version TEXT PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
SELECT EXISTS(SELECT 1 FROM schema_migrations WHERE version = :'migration_version') AS applied \gset
\if :applied
    SELECT checksum = :'migration_checksum' AS unchanged FROM schema_migrations WHERE version = :'migration_version' \gset
    \if :unchanged
        \echo 'Ya aplicada:' :migration_version
    \else
        \echo 'ERROR: cambio una migracion aplicada. Agrega una nueva version.'
        DO $migration_error$ BEGIN RAISE EXCEPTION 'Cambio una migracion aplicada'; END $migration_error$;
    \endif
\else
    \getenv orders_password ORDERS_DB_PASSWORD
    \i :migration_file
    INSERT INTO schema_migrations (version, checksum) VALUES (:'migration_version', :'migration_checksum');
    \echo 'Aplicada:' :migration_version
\endif
COMMIT;
SQL
done

-- api_core: schemas and the migration ledger.
-- `console`        : every feature table (search_path of every API connection).
-- `console_public` : ONLY views meant for Trino users (granted to trino_reader).
CREATE SCHEMA IF NOT EXISTS console;
CREATE SCHEMA IF NOT EXISTS console_public;

CREATE TABLE IF NOT EXISTS console.core_schema_migrations (
    feature_id text NOT NULL,
    filename   text NOT NULL,
    checksum   text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (feature_id, filename)
);

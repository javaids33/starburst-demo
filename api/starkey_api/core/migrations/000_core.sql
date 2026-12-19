-- api_core: schemas and the migration ledger.
-- `starkey`        : every feature table (search_path of every API connection).
-- `starkey_public` : ONLY views meant for Trino users (granted to trino_reader).
CREATE SCHEMA IF NOT EXISTS starkey;
CREATE SCHEMA IF NOT EXISTS starkey_public;

CREATE TABLE IF NOT EXISTS starkey.core_schema_migrations (
    feature_id text NOT NULL,
    filename   text NOT NULL,
    checksum   text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (feature_id, filename)
);

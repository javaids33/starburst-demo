-- import_sql: preview batches (a proposal is stored on preview and applied once).
CREATE TABLE IF NOT EXISTS import_sql_batches (
    id          uuid PRIMARY KEY,
    source_name text,
    proposal    jsonb NOT NULL,
    applied     boolean NOT NULL DEFAULT false,
    created_by  text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

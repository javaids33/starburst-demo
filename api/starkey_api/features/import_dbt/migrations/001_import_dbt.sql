-- import_dbt: one row per applied dbt import.
CREATE TABLE IF NOT EXISTS import_dbt_batches (
    id             uuid PRIMARY KEY,
    project        text NOT NULL,
    dag_id         uuid,
    dag_name       text NOT NULL,
    schema_version text,
    state          text NOT NULL DEFAULT 'applied' CHECK (state IN ('applied', 'failed')),
    created_by     text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    summary        jsonb NOT NULL DEFAULT '{}'::jsonb,
    created        jsonb NOT NULL DEFAULT '{}'::jsonb,
    options        jsonb NOT NULL DEFAULT '{}'::jsonb,
    error          text
);
CREATE INDEX IF NOT EXISTS import_dbt_batches_created_idx ON import_dbt_batches (created_at DESC);

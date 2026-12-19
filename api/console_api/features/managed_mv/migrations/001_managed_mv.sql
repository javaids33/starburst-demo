-- managed_mv: materialized views owned by Trino Console (versioned CTAS + view swap).
CREATE TABLE IF NOT EXISTS managed_mv_defs (
    id              serial PRIMARY KEY,
    catalog         text NOT NULL,
    schema_name     text NOT NULL,
    name            text NOT NULL,
    definition_sql  text NOT NULL,
    refresh_mode    text NOT NULL DEFAULT 'replace' CHECK (refresh_mode IN ('replace', 'append_incremental')),
    incremental_key text,
    owner           text,
    team            text,
    description     text,
    depends_on      text[] NOT NULL DEFAULT '{}',
    live_version    int NOT NULL DEFAULT 0,
    job_id          uuid,
    keep_versions   int NOT NULL DEFAULT 2 CHECK (keep_versions >= 1),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (catalog, schema_name, name)
);

CREATE TABLE IF NOT EXISTS managed_mv_refreshes (
    id               bigserial PRIMARY KEY,
    mv_id            int NOT NULL REFERENCES managed_mv_defs (id) ON DELETE CASCADE,
    job_run_id       uuid,
    state            text NOT NULL DEFAULT 'running',
    started_at       timestamptz NOT NULL DEFAULT now(),
    finished_at      timestamptz,
    physical_table   text,
    source_snapshots jsonb NOT NULL DEFAULT '{}'::jsonb,
    rows_written     bigint,
    error            text
);
CREATE INDEX IF NOT EXISTS managed_mv_refreshes_mv_idx ON managed_mv_refreshes (mv_id, started_at DESC);

CREATE OR REPLACE VIEW console_public.managed_mv_refreshes_v AS
    SELECT r.id AS refresh_id,
           r.mv_id,
           d.catalog || '.' || d.schema_name || '.' || d.name AS target_fqn,
           r.physical_table,
           r.state,
           r.started_at,
           r.finished_at,
           (EXTRACT(EPOCH FROM (COALESCE(r.finished_at, now()) - r.started_at)))::double precision AS duration_s,
           r.rows_written,
           r.error,
           r.job_run_id
      FROM console.managed_mv_refreshes r
      JOIN console.managed_mv_defs d ON d.id = r.mv_id;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trino_reader') THEN
        GRANT SELECT ON console_public.managed_mv_refreshes_v TO trino_reader;
    END IF;
END
$$;

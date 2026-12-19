CREATE TABLE IF NOT EXISTS freshness_tables (
    catalog              text NOT NULL,
    schema_name          text NOT NULL,
    table_name           text NOT NULL,
    kind                 text NOT NULL DEFAULT 'table' CHECK (kind IN ('table', 'view', 'mv')),
    last_data_change_at  timestamptz,
    last_snapshot_id     bigint,
    last_writer          text,
    last_query_id        text,
    source               text CHECK (source IN ('event', 'snapshot')),
    last_checked_at      timestamptz,
    last_stamped_at      timestamptz,
    dropped              boolean NOT NULL DEFAULT false,
    PRIMARY KEY (catalog, schema_name, table_name)
);

CREATE INDEX IF NOT EXISTS freshness_tables_changed_idx ON freshness_tables (last_data_change_at);

CREATE TABLE IF NOT EXISTS freshness_settings (
    key   text PRIMARY KEY,
    value jsonb NOT NULL
);

CREATE OR REPLACE VIEW starkey_public.starkey_freshness AS
    SELECT catalog AS catalog_name,
           schema_name,
           table_name,
           kind,
           last_data_change_at AS last_refreshed_at,
           (EXTRACT(EPOCH FROM (now() - last_data_change_at)) / 60.0)::double precision AS age_minutes,
           last_writer,
           last_query_id
      FROM starkey.freshness_tables
     WHERE NOT dropped;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trino_reader') THEN
        GRANT SELECT ON starkey_public.starkey_freshness TO trino_reader;
    END IF;
END
$$;

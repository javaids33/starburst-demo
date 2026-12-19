-- storage_growth: one row per Iceberg table per sampler run. Samples older than 90 days are reduced to one per day.
CREATE TABLE IF NOT EXISTS storage_growth_samples (
    sampled_at        timestamptz NOT NULL,
    catalog           text NOT NULL,
    schema_name       text NOT NULL,
    table_name        text NOT NULL,
    total_bytes       bigint NOT NULL DEFAULT 0,
    file_count        bigint NOT NULL DEFAULT 0,
    record_count      bigint NOT NULL DEFAULT 0,
    snapshot_count    bigint NOT NULL DEFAULT 0,
    small_file_count  bigint NOT NULL DEFAULT 0,
    location          text,
    PRIMARY KEY (sampled_at, catalog, schema_name, table_name)
);

CREATE INDEX IF NOT EXISTS storage_growth_samples_table_idx
    ON storage_growth_samples (catalog, schema_name, table_name, sampled_at);

-- Latest sample per table (documented read view for other features).
CREATE OR REPLACE VIEW storage_growth_latest AS
SELECT DISTINCT ON (catalog, schema_name, table_name) *
FROM storage_growth_samples
ORDER BY catalog, schema_name, table_name, sampled_at DESC;

-- pod_freshness: per-(pod, table) lag of the pod's served snapshot behind the Iceberg head. Samples kept 7 days.
CREATE TABLE IF NOT EXISTS pod_freshness_samples (
    pod_id             text NOT NULL,
    schema_name        text NOT NULL,
    table_name         text NOT NULL,
    head_snapshot_id   bigint,
    served_snapshot_id bigint,
    lag_snapshots      integer,
    lag_seconds        double precision,
    state              text NOT NULL,
    sampled_at         timestamptz NOT NULL,
    PRIMARY KEY (pod_id, schema_name, table_name, sampled_at)
);

CREATE INDEX IF NOT EXISTS pod_freshness_samples_at_idx ON pod_freshness_samples (sampled_at);

CREATE TABLE IF NOT EXISTS pod_freshness_settings (
    id         integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    lagging_s  integer NOT NULL DEFAULT 60,
    stale_s    integer NOT NULL DEFAULT 600
);

INSERT INTO pod_freshness_settings (id) VALUES (1) ON CONFLICT DO NOTHING;

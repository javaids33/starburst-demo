-- connector_health: per-catalog probes, per-minute error rollup, opt-out list, rollup idempotency ledger.
CREATE TABLE IF NOT EXISTS connector_health_probes (
    id          bigserial PRIMARY KEY,
    catalog     text NOT NULL,
    ts          timestamptz NOT NULL DEFAULT now(),
    ok          boolean NOT NULL,
    latency_ms  integer,
    error       text
);
CREATE INDEX IF NOT EXISTS connector_health_probes_catalog_ts_idx ON connector_health_probes (catalog, ts DESC);

CREATE TABLE IF NOT EXISTS connector_health_stats (
    catalog           text NOT NULL,
    bucket_start      timestamptz NOT NULL,
    queries           bigint NOT NULL DEFAULT 0,
    failures_external bigint NOT NULL DEFAULT 0,
    failures_user     bigint NOT NULL DEFAULT 0,
    p95_wall_s        double precision,
    PRIMARY KEY (catalog, bucket_start)
);

-- One row per query_events row folded into the rollup; makes watermark replays idempotent.
CREATE TABLE IF NOT EXISTS connector_health_processed (
    query_id     text PRIMARY KEY,
    processed_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS connector_health_processed_at_idx ON connector_health_processed (processed_at);

CREATE TABLE IF NOT EXISTS connector_health_optout (
    catalog       text PRIMARY KEY,
    opted_out_at  timestamptz NOT NULL DEFAULT now(),
    actor         text
);

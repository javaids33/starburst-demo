-- cluster_overview: one sample per worker tick (15s). Retention 7 days, pruned by the worker.
CREATE TABLE IF NOT EXISTS cluster_overview_samples (
    ts                timestamptz PRIMARY KEY,
    active_nodes      int,
    running           int,
    queued            int,
    blocked           int,
    failed_1m         bigint,
    finished_1m       bigint,
    heap_used_bytes   bigint,
    heap_max_bytes    bigint,
    cpu_load          double precision,
    up                boolean NOT NULL DEFAULT false
);

-- storage_bucket_usage: one row per (bucket, prefix) per sampler run. Mapped prefixes are Iceberg table locations
-- (fqn set); unmapped prefixes (fqn null) are possible orphans. Samples older than 90 days are deleted by the worker.
CREATE TABLE IF NOT EXISTS storage_bucket_usage_samples (
    sampled_at    timestamptz NOT NULL,
    bucket        text NOT NULL,
    prefix        text NOT NULL,
    fqn           text,
    object_count  bigint NOT NULL DEFAULT 0,
    total_bytes   bigint NOT NULL DEFAULT 0,
    truncated     boolean NOT NULL DEFAULT false,
    PRIMARY KEY (sampled_at, bucket, prefix)
);

CREATE INDEX IF NOT EXISTS storage_bucket_usage_samples_bucket_idx
    ON storage_bucket_usage_samples (bucket, sampled_at);

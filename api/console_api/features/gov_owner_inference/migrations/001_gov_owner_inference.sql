-- gov_owner_inference: per-table writer counts from completed write events (watermark consumer 'gov_owner_inference')
-- and the service accounts that are skipped as writers.

CREATE TABLE IF NOT EXISTS gov_owner_inference_writers (
    fqn           text NOT NULL,
    user_name     text NOT NULL,
    writes        bigint NOT NULL DEFAULT 0,
    last_write_at timestamptz NOT NULL,
    last_groups   text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (fqn, user_name)
);

CREATE INDEX IF NOT EXISTS gov_owner_inference_writers_last_idx
    ON gov_owner_inference_writers (last_write_at);

CREATE TABLE IF NOT EXISTS gov_owner_inference_service_accounts (
    user_name  text PRIMARY KEY,
    note       text NOT NULL DEFAULT '',
    created_by text,
    created_at timestamptz NOT NULL DEFAULT now()
);

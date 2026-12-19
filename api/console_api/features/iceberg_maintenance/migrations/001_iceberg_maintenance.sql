-- iceberg_maintenance: one policy per Iceberg table; the policy owns one generated job + schedule per action.
CREATE TABLE IF NOT EXISTS iceberg_maintenance_policies (
    id            uuid PRIMARY KEY,
    table_fqn     text NOT NULL UNIQUE,
    optimize_cron text,
    expire_cron   text,
    orphan_cron   text,
    retention_days int NOT NULL DEFAULT 7 CHECK (retention_days >= 1),
    enabled       boolean NOT NULL DEFAULT true,
    job_ids       jsonb NOT NULL DEFAULT '{}'::jsonb,       -- {"optimize": job_uuid, "expire": ..., "orphans": ...}
    schedule_ids  jsonb NOT NULL DEFAULT '{}'::jsonb,       -- {"optimize": schedule_uuid, ...}
    owner         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS iceberg_maintenance_results (
    id         bigserial PRIMARY KEY,
    policy_id  uuid NOT NULL REFERENCES iceberg_maintenance_policies(id) ON DELETE CASCADE,
    action     text NOT NULL,
    run_id     uuid,
    result     jsonb NOT NULL DEFAULT '{}'::jsonb,
    ts         timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS iceberg_maintenance_results_policy_idx
    ON iceberg_maintenance_results (policy_id, ts DESC);
CREATE INDEX IF NOT EXISTS iceberg_maintenance_results_run_idx
    ON iceberg_maintenance_results (run_id);

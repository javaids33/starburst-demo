-- pod_parity_check: results of comparing a pod's served data with Trino at the pod's pinned snapshot.
CREATE TABLE IF NOT EXISTS pod_parity_check_runs (
    id           bigserial PRIMARY KEY,
    pod_id       text NOT NULL,
    table_name   text NOT NULL,
    snapshot_id  bigint,
    ok           boolean NOT NULL,
    diffs        jsonb NOT NULL DEFAULT '[]'::jsonb,
    error        text,
    ran_at       timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS pod_parity_check_runs_pod_idx ON pod_parity_check_runs (pod_id, ran_at DESC);

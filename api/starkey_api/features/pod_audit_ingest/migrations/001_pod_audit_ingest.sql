-- pod_audit_ingest: query audit/usage records shipped by embedded data pods (dlsidecar).
-- Applied inside schema `starkey` (search_path). Retention (30 days) is enforced by the worker.

CREATE TABLE IF NOT EXISTS starkey.pod_audit_ingest_events (
    id           bigserial PRIMARY KEY,
    pod_id       uuid NOT NULL REFERENCES starkey.pod_registry_pods (pod_id) ON DELETE CASCADE,
    ts           timestamptz NOT NULL,
    sql_hash     text NOT NULL,
    sql_text     text,
    engine       text,
    duration_ms  double precision,
    "rows"       bigint,
    snapshot_id  bigint,
    user_name    text,
    error        text
);

CREATE INDEX IF NOT EXISTS pod_audit_ingest_events_pod_ts
    ON starkey.pod_audit_ingest_events (pod_id, ts);
CREATE INDEX IF NOT EXISTS pod_audit_ingest_events_ts
    ON starkey.pod_audit_ingest_events (ts);

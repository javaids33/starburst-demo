-- pod_registry: embedded data pods (Starkey sidecars) that register and heartbeat to Trino Console.
-- Applied inside schema `console` (search_path). Tokens are stored only as sha256 hex.

CREATE TABLE IF NOT EXISTS console.pod_registry_pods (
    pod_id             uuid PRIMARY KEY,
    tenant             text NOT NULL,
    name               text NOT NULL,
    version            text,
    endpoint           text,
    owner              text,
    token_sha256       text NOT NULL,
    heartbeat_interval_s integer NOT NULL DEFAULT 15 CHECK (heartbeat_interval_s > 0),
    registered_at      timestamptz NOT NULL DEFAULT now(),
    last_heartbeat     timestamptz,
    status             text NOT NULL DEFAULT 'online'
);

CREATE TABLE IF NOT EXISTS console.pod_registry_tables (
    pod_id             uuid NOT NULL REFERENCES console.pod_registry_pods (pod_id) ON DELETE CASCADE,
    schema_name        text NOT NULL,
    table_name         text NOT NULL,
    alias              text,
    row_filter         text,
    policy_version     text,
    served_snapshot_id bigint,
    loaded_rows        bigint,
    loaded_at          timestamptz,
    PRIMARY KEY (pod_id, schema_name, table_name)
);

-- Computed status: online while the last heartbeat is within 3x the pod's interval; stale beyond that;
-- offline after 5 minutes without a heartbeat (or never heartbeated). token_sha256 is deliberately omitted.
CREATE OR REPLACE VIEW console.pod_registry_v AS
SELECT
    p.pod_id,
    p.tenant,
    p.name,
    p.version,
    p.endpoint,
    p.owner,
    p.heartbeat_interval_s,
    p.registered_at,
    p.last_heartbeat,
    CASE
        WHEN p.last_heartbeat IS NULL THEN 'offline'
        WHEN now() - p.last_heartbeat > interval '300 seconds' THEN 'offline'
        WHEN now() - p.last_heartbeat > (3 * p.heartbeat_interval_s) * interval '1 second' THEN 'stale'
        ELSE 'online'
    END AS status
FROM console.pod_registry_pods p;

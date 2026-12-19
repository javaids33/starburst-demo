-- incidents: central incident store.
CREATE TABLE IF NOT EXISTS incidents_incidents (
    id             bigserial PRIMARY KEY,
    fqn            text,
    kind           text NOT NULL,
    severity       text NOT NULL DEFAULT 'warning' CHECK (severity IN ('info', 'warning', 'critical')),
    title          text NOT NULL,
    detail         jsonb NOT NULL DEFAULT '{}'::jsonb,
    dedup_key      text NOT NULL,
    status         text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'ack', 'resolved')),
    source_feature text,
    opened_at      timestamptz NOT NULL DEFAULT now(),
    last_seen_at   timestamptz NOT NULL DEFAULT now(),
    count          integer NOT NULL DEFAULT 1,
    acked_by       text,
    resolved_at    timestamptz,
    resolution     text
);

CREATE UNIQUE INDEX IF NOT EXISTS incidents_incidents_dedup_open_idx
    ON incidents_incidents (dedup_key) WHERE status <> 'resolved';
CREATE INDEX IF NOT EXISTS incidents_incidents_status_idx ON incidents_incidents (status, last_seen_at DESC);
CREATE INDEX IF NOT EXISTS incidents_incidents_fqn_idx ON incidents_incidents (fqn);

CREATE TABLE IF NOT EXISTS incidents_rules (
    kind    text PRIMARY KEY,
    enabled boolean NOT NULL DEFAULT true,
    params  jsonb NOT NULL DEFAULT '{}'::jsonb
);

INSERT INTO incidents_rules (kind, enabled, params) VALUES
    ('write_failed', true, '{"ignore_adhoc_user_errors": true, "adhoc_sources": ["trino-cli", "console-editor", "jupyter"]}'),
    ('run_failed', true, '{"target_types": ["job", "dag", "repl", "cdc"]}'),
    ('cluster_down', true, '{}')
ON CONFLICT (kind) DO NOTHING;

CREATE OR REPLACE VIEW incidents_open AS
    SELECT * FROM incidents_incidents WHERE status <> 'resolved';

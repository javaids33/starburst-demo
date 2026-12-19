-- event_triggers: run a job / DAG / MV refresh when an upstream Iceberg table changes.
CREATE TABLE IF NOT EXISTS event_triggers_triggers (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    target_type text NOT NULL CHECK (target_type IN ('job', 'dag', 'mv')),
    target_id text NOT NULL,
    watch_fqn text NOT NULL,
    debounce_s int NOT NULL DEFAULT 60 CHECK (debounce_s >= 0),
    last_snapshot_id bigint,
    pending_since timestamptz,
    enabled boolean NOT NULL DEFAULT true,
    owner text,
    last_fired_at timestamptz,
    last_run_id text,
    last_error text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (target_type, target_id, watch_fqn)
);
CREATE INDEX IF NOT EXISTS event_triggers_triggers_watch_idx ON event_triggers_triggers (watch_fqn);

-- workflow_state_iceberg: sync progress for the Iceberg mirror of workflow definitions and run history.
CREATE TABLE IF NOT EXISTS workflow_state_iceberg_watermarks (
    source      text PRIMARY KEY,
    value       text NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- Definitions already written to Iceberg (avoids a MERGE per cycle for unchanged workflows).
CREATE TABLE IF NOT EXISTS workflow_state_iceberg_seen (
    workflow_type  text NOT NULL,
    workflow_id    text NOT NULL,
    version        int  NOT NULL,
    content_hash   text NOT NULL,
    synced_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (workflow_type, workflow_id, content_hash, version)
);

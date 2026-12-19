-- dataset_heat: per-object read/write rollup (from query_events, survives event retention), catalog inventory,
-- editable thresholds and an action audit trail.

-- One row per (object, UTC day, user, tool). Counts are additive; last_seq guards replays of a batch.
CREATE TABLE IF NOT EXISTS dataset_heat_daily (
    fqn            text NOT NULL,
    day            date NOT NULL,
    user_name      text NOT NULL DEFAULT 'unknown',
    tool           text NOT NULL DEFAULT 'unknown',
    reads          integer NOT NULL DEFAULT 0,
    writes         integer NOT NULL DEFAULT 0,
    last_read_at   timestamptz,
    last_write_at  timestamptz,
    last_seq       bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (fqn, day, user_name, tool)
);
CREATE INDEX IF NOT EXISTS dataset_heat_daily_day_idx ON dataset_heat_daily (day);

-- Catalog inventory (information_schema), so objects nobody reads are still listed.
CREATE TABLE IF NOT EXISTS dataset_heat_objects (
    fqn          text PRIMARY KEY,
    catalog      text NOT NULL,
    schema_name  text NOT NULL,
    name         text NOT NULL,
    kind         text NOT NULL DEFAULT 'table' CHECK (kind IN ('table', 'view')),
    connector    text,
    present      boolean NOT NULL DEFAULT true,
    first_seen   timestamptz NOT NULL DEFAULT now(),
    last_seen    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS dataset_heat_objects_schema_idx ON dataset_heat_objects (catalog, schema_name);

CREATE TABLE IF NOT EXISTS dataset_heat_config (
    id          integer PRIMARY KEY CHECK (id = 1),
    config      jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_by  text,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS dataset_heat_actions (
    id          bigserial PRIMARY KEY,
    fqn         text NOT NULL,
    action      text NOT NULL,
    actor       text,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS dataset_heat_actions_fqn_idx ON dataset_heat_actions (fqn, created_at DESC);

-- catalog_rollout: canary + watch rollouts of connector config changes, with automatic rollback.
CREATE TABLE IF NOT EXISTS catalog_rollout_runs (
    id                bigserial PRIMARY KEY,
    catalog           text NOT NULL,
    connector         text,
    from_version      integer,
    to_version        integer,
    state             text NOT NULL DEFAULT 'planned' CHECK (state IN
                      ('planned', 'canary', 'promoting', 'watching', 'succeeded', 'rolled_back', 'failed', 'aborted')),
    policy            jsonb NOT NULL DEFAULT '{}'::jsonb,
    props             jsonb NOT NULL DEFAULT '{}'::jsonb,  -- stored form: secrets are {"$secret_ref": ...}, never plaintext
    note              text,
    requested_by      text,
    started_at        timestamptz NOT NULL DEFAULT now(),
    phase_started_at  timestamptz NOT NULL DEFAULT now(),
    last_check_at     timestamptz,
    finished_at       timestamptz,
    reason            text
);
CREATE INDEX IF NOT EXISTS catalog_rollout_runs_catalog_idx ON catalog_rollout_runs (catalog, id DESC);
-- one active rollout per catalog
CREATE UNIQUE INDEX IF NOT EXISTS catalog_rollout_runs_active_uq ON catalog_rollout_runs (catalog)
    WHERE state IN ('planned', 'canary', 'promoting', 'watching');

CREATE TABLE IF NOT EXISTS catalog_rollout_checks (
    id          bigserial PRIMARY KEY,
    run_id      bigint NOT NULL REFERENCES catalog_rollout_runs (id) ON DELETE CASCADE,
    ts          timestamptz NOT NULL DEFAULT now(),
    phase       text NOT NULL,
    probe_sql   text,
    ok          boolean NOT NULL,
    wall_ms     integer,
    error       text,
    error_rate  double precision,
    p95_wall_s  double precision
);
CREATE INDEX IF NOT EXISTS catalog_rollout_checks_run_idx ON catalog_rollout_checks (run_id, ts);

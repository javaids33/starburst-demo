-- schedules: generic cron scheduler.
CREATE TABLE IF NOT EXISTS schedules_schedules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    target_type text NOT NULL,
    target_id text NOT NULL,
    target_name text,
    params jsonb NOT NULL DEFAULT '{}'::jsonb,
    cron text NOT NULL,
    timezone text NOT NULL DEFAULT 'UTC',
    enabled boolean NOT NULL DEFAULT true,
    misfire_policy text NOT NULL DEFAULT 'skip' CHECK (misfire_policy IN ('skip', 'run_once')),
    max_concurrent int NOT NULL DEFAULT 1,
    failure_limit int NOT NULL DEFAULT 5,
    consecutive_failures int NOT NULL DEFAULT 0,
    next_run_at timestamptz,
    last_run_at timestamptz,
    owner text,
    est_duration_s int,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS schedules_schedules_name_uq ON schedules_schedules (name);
CREATE INDEX IF NOT EXISTS schedules_schedules_due_ix ON schedules_schedules (next_run_at) WHERE enabled;
CREATE INDEX IF NOT EXISTS schedules_schedules_target_ix ON schedules_schedules (target_type, target_id);

CREATE TABLE IF NOT EXISTS schedules_fires (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    schedule_id uuid NOT NULL REFERENCES schedules_schedules (id) ON DELETE CASCADE,
    scheduled_for timestamptz NOT NULL,
    fired_at timestamptz NOT NULL DEFAULT now(),
    target_run_id text,
    state text NOT NULL DEFAULT 'fired' CHECK (state IN ('fired', 'skipped', 'succeeded', 'failed', 'cancelled')),
    reason text,
    finished_at timestamptz,
    duration_s double precision
);
CREATE UNIQUE INDEX IF NOT EXISTS schedules_fires_sched_for_uq ON schedules_fires (schedule_id, scheduled_for);
CREATE INDEX IF NOT EXISTS schedules_fires_run_ix ON schedules_fires (target_run_id) WHERE target_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS schedules_fires_open_ix ON schedules_fires (schedule_id) WHERE state = 'fired';

CREATE OR REPLACE VIEW console.schedules_fires_v AS
SELECT f.id AS fire_id, f.schedule_id, s.name AS schedule_name, s.target_type, s.target_id, s.target_name,
       f.scheduled_for, f.fired_at, f.finished_at, f.state, f.duration_s, f.target_run_id
FROM console.schedules_fires f JOIN console.schedules_schedules s ON s.id = f.schedule_id;

CREATE OR REPLACE VIEW console_public.schedules_fires_v AS
SELECT * FROM console.schedules_fires_v;

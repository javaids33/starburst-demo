-- jobs: SQL job registry (versioned) and run engine.
CREATE TABLE IF NOT EXISTS jobs_jobs (
    id              uuid PRIMARY KEY,
    name            text NOT NULL UNIQUE,
    owner           text,
    team            text,
    description     text,
    enabled         boolean NOT NULL DEFAULT true,
    retries         int NOT NULL DEFAULT 1,
    retry_backoff_s int NOT NULL DEFAULT 30,
    timeout_s       int NOT NULL DEFAULT 3600,
    catalog         text,
    schema_name     text,
    current_version int NOT NULL DEFAULT 1,
    template_id     text,
    labels          jsonb NOT NULL DEFAULT '{}'::jsonb,
    generated       boolean NOT NULL DEFAULT false,
    generated_by    text,
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS jobs_versions (
    job_id      uuid NOT NULL REFERENCES jobs_jobs (id) ON DELETE CASCADE,
    version     int NOT NULL,
    statements  jsonb NOT NULL,
    params      jsonb NOT NULL DEFAULT '{}'::jsonb,
    session     jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (job_id, version)
);

CREATE TABLE IF NOT EXISTS jobs_runs (
    id            uuid PRIMARY KEY,
    job_id        uuid NOT NULL REFERENCES jobs_jobs (id) ON DELETE CASCADE,
    version       int NOT NULL,
    trigger       text NOT NULL DEFAULT 'manual',
    state         text NOT NULL DEFAULT 'queued',
    attempt       int NOT NULL DEFAULT 0,
    params        jsonb NOT NULL DEFAULT '{}'::jsonb,
    run_as        text,
    extra_tags    text[] NOT NULL DEFAULT '{}',
    queued_at     timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz,
    heartbeat_at  timestamptz,
    error         text,
    outputs       text[] NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS jobs_runs_state_idx ON jobs_runs (state, queued_at);
CREATE INDEX IF NOT EXISTS jobs_runs_job_idx ON jobs_runs (job_id, queued_at DESC);

CREATE TABLE IF NOT EXISTS jobs_run_statements (
    run_id          uuid NOT NULL REFERENCES jobs_runs (id) ON DELETE CASCADE,
    idx             int NOT NULL,
    trino_query_id  text,
    state           text NOT NULL DEFAULT 'pending',
    started_at      timestamptz,
    finished_at     timestamptz,
    rows            bigint,
    result          jsonb,
    error           text,
    PRIMARY KEY (run_id, idx)
);

CREATE OR REPLACE VIEW jobs_runs_v AS
SELECT r.id AS run_id, r.job_id, j.name AS job_name, j.team, j.generated, r.version, r.trigger, r.state,
       r.attempt, r.run_as, r.queued_at, r.started_at, r.finished_at,
       EXTRACT(EPOCH FROM (r.finished_at - r.started_at))::double precision AS duration_s,
       r.error, r.outputs
FROM jobs_runs r JOIN jobs_jobs j ON j.id = r.job_id;

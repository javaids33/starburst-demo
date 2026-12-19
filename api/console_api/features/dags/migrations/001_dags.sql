-- dags: SQL DAGs (versioned definitions, runs, node runs).
CREATE TABLE IF NOT EXISTS dags_dags (
    id              uuid PRIMARY KEY,
    name            text NOT NULL UNIQUE,
    owner           text,
    team            text,
    description     text,
    current_version int NOT NULL DEFAULT 1,
    max_parallel    int NOT NULL DEFAULT 4,
    generated       boolean NOT NULL DEFAULT false,
    generated_by    text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS dags_versions (
    dag_id      uuid NOT NULL REFERENCES dags_dags (id) ON DELETE CASCADE,
    version     int NOT NULL,
    nodes       jsonb NOT NULL,
    edges       jsonb NOT NULL DEFAULT '[]'::jsonb,
    created_by  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dag_id, version)
);

CREATE TABLE IF NOT EXISTS dags_runs (
    id                 uuid PRIMARY KEY,
    dag_id             uuid NOT NULL REFERENCES dags_dags (id) ON DELETE CASCADE,
    version            int NOT NULL,
    state              text NOT NULL DEFAULT 'running',
    trigger            text NOT NULL DEFAULT 'manual',
    params             jsonb NOT NULL DEFAULT '{}'::jsonb,
    run_as             text,
    started_at         timestamptz NOT NULL DEFAULT now(),
    finished_at        timestamptz,
    finish_published   boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS dags_runs_state_idx ON dags_runs (state);
CREATE INDEX IF NOT EXISTS dags_runs_dag_idx ON dags_runs (dag_id, started_at DESC);

CREATE TABLE IF NOT EXISTS dags_node_runs (
    dag_run_id   uuid NOT NULL REFERENCES dags_runs (id) ON DELETE CASCADE,
    node_key     text NOT NULL,
    job_id       uuid,
    job_name     text,
    state        text NOT NULL DEFAULT 'pending',
    job_run_id   text,
    hold_reason  text,
    error        text,
    outputs      text[] NOT NULL DEFAULT '{}',
    started_at   timestamptz,
    finished_at  timestamptz,
    PRIMARY KEY (dag_run_id, node_key)
);
CREATE INDEX IF NOT EXISTS dags_node_runs_job_run_idx ON dags_node_runs (job_run_id);

CREATE OR REPLACE VIEW console.dags_runs_v AS
SELECT r.id AS run_id, r.dag_id, d.name AS dag_name, d.team, d.generated, r.version, r.state, r.trigger,
       r.started_at, r.finished_at,
       EXTRACT(EPOCH FROM (r.finished_at - r.started_at))::double precision AS duration_s,
       (SELECT count(*) FROM console.dags_node_runs n
         WHERE n.dag_run_id = r.id AND n.state IN ('failed', 'upstream_failed'))::int AS failed_nodes,
       (SELECT count(*) FROM console.dags_node_runs n
         WHERE n.dag_run_id = r.id AND n.state = 'held')::int AS held_nodes
FROM console.dags_runs r JOIN console.dags_dags d ON d.id = r.dag_id;

CREATE OR REPLACE VIEW console.dags_node_runs_v AS
SELECT n.dag_run_id AS run_id, r.dag_id, d.name AS dag_name, n.node_key, n.job_id, n.job_name, n.state,
       n.job_run_id, n.hold_reason, n.started_at, n.finished_at
FROM console.dags_node_runs n
JOIN console.dags_runs r ON r.id = n.dag_run_id
JOIN console.dags_dags d ON d.id = r.dag_id;

CREATE OR REPLACE VIEW console_public.dags_runs_v AS SELECT * FROM console.dags_runs_v;
CREATE OR REPLACE VIEW console_public.dags_node_runs_v AS SELECT * FROM console.dags_node_runs_v;

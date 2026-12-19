-- workload_impact: 15-minute failure windows per (app, error) and per-fingerprint incident state.

CREATE TABLE IF NOT EXISTS workload_impact_windows (
    app_name        text NOT NULL,
    error_code      text NOT NULL,
    window_start    timestamptz NOT NULL,
    failures        integer NOT NULL DEFAULT 0,
    users           text[] NOT NULL DEFAULT '{}',
    tables          text[] NOT NULL DEFAULT '{}',
    workload_type   text NOT NULL DEFAULT 'dashboard',
    sample_query_id text,
    last_failure_at timestamptz,
    fingerprints    text[] NOT NULL DEFAULT '{}',
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_name, error_code, window_start)
);

CREATE INDEX IF NOT EXISTS workload_impact_windows_start_idx ON workload_impact_windows (window_start DESC);

-- One row per (app, error) that has fired an incident; `fired` = failures already reported to incidents.open.
CREATE TABLE IF NOT EXISTS workload_impact_state (
    app_name      text NOT NULL,
    error_code    text NOT NULL,
    fired         integer NOT NULL DEFAULT 0,
    workload_type text NOT NULL DEFAULT 'dashboard',
    opened_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_name, error_code)
);

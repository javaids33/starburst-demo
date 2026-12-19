-- gov_ai_fill: settings (single row) and a run log.
CREATE TABLE IF NOT EXISTS gov_ai_fill_settings (
    id                  int PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    sampling            boolean NOT NULL DEFAULT false,
    max_tables_per_run  int NOT NULL DEFAULT 20 CHECK (max_tables_per_run BETWEEN 1 AND 1000)
);
INSERT INTO gov_ai_fill_settings (id) VALUES (1) ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS gov_ai_fill_runs (
    id       bigserial PRIMARY KEY,
    fqn      text NOT NULL,
    provider text NOT NULL,
    ok       boolean NOT NULL,
    error    text,
    tokens   int NOT NULL DEFAULT 0,
    ts       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS gov_ai_fill_runs_fqn_ts ON gov_ai_fill_runs (fqn, ts DESC);

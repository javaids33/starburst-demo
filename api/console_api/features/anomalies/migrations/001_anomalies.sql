-- anomalies: per-fingerprint runtime baselines, detected anomalies, settings, open view.

CREATE TABLE IF NOT EXISTS anomalies_baselines (
    fingerprint      text PRIMARY KEY,
    n                integer NOT NULL,
    median_wall      double precision,
    mad_wall         double precision,
    p95_wall         double precision,
    median_in_bytes  double precision,
    median_queued    double precision,
    median_planning  double precision,
    mode_plan_hash   text,
    updated_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS anomalies_anomalies (
    id                bigserial PRIMARY KEY,
    query_id          text NOT NULL UNIQUE,
    fingerprint       text NOT NULL,
    user_name         text,
    direction         text NOT NULL CHECK (direction IN ('slower', 'faster')),
    wall_s            double precision NOT NULL,
    baseline_median   double precision NOT NULL,
    ratio             double precision NOT NULL,
    zscore            double precision NOT NULL,
    cause             text NOT NULL,
    cause_details     jsonb NOT NULL DEFAULT '{}'::jsonb,
    severity          text NOT NULL DEFAULT 'low' CHECK (severity IN ('low', 'medium', 'high')),
    detected_at       timestamptz NOT NULL DEFAULT now(),
    acknowledged_by   text,
    acknowledged_at   timestamptz
);

CREATE INDEX IF NOT EXISTS anomalies_anomalies_detected_idx ON anomalies_anomalies (detected_at DESC);
CREATE INDEX IF NOT EXISTS anomalies_anomalies_fp_idx ON anomalies_anomalies (fingerprint);

CREATE TABLE IF NOT EXISTS anomalies_settings (
    id         integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    z          double precision NOT NULL DEFAULT 3.5,
    min_runs   integer NOT NULL DEFAULT 10,
    min_wall_s double precision NOT NULL DEFAULT 2
);
INSERT INTO anomalies_settings (id) VALUES (1) ON CONFLICT DO NOTHING;

CREATE OR REPLACE VIEW anomalies_open AS
SELECT * FROM anomalies_anomalies WHERE acknowledged_at IS NULL;

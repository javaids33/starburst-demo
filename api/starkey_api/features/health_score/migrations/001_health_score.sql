-- health_score: per-table health snapshots (90d), weight settings, latest view.
CREATE TABLE IF NOT EXISTS health_score_snapshots (
    fqn               text        NOT NULL,
    computed_at       timestamptz NOT NULL DEFAULT now(),
    score             double precision NOT NULL,
    freshness_score   double precision NOT NULL,
    quality_score     double precision NOT NULL,
    reliability_score double precision NOT NULL,
    usage_weight      double precision NOT NULL DEFAULT 0,
    flags             text[]      NOT NULL DEFAULT '{}',
    details           jsonb       NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (fqn, computed_at)
);
CREATE INDEX IF NOT EXISTS health_score_snapshots_time_idx ON health_score_snapshots (computed_at);

CREATE TABLE IF NOT EXISTS health_score_settings (
    key   text PRIMARY KEY,
    value jsonb NOT NULL
);
INSERT INTO health_score_settings (key, value)
VALUES ('weights', '{"freshness": 0.4, "quality": 0.4, "reliability": 0.2}'::jsonb)
ON CONFLICT (key) DO NOTHING;

CREATE OR REPLACE VIEW health_score_latest AS
    SELECT DISTINCT ON (fqn) fqn, computed_at, score, freshness_score, quality_score, reliability_score,
           usage_weight, flags, details
      FROM health_score_snapshots
     ORDER BY fqn, computed_at DESC;

CREATE OR REPLACE VIEW starkey_public.health_score_latest AS SELECT * FROM health_score_latest;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trino_reader') THEN
        GRANT SELECT ON starkey_public.health_score_latest TO trino_reader;
    END IF;
END
$$;

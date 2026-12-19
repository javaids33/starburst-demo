-- chargeback: query -> team attribution, settings, immutable snapshots, and reporting views.
-- Reads cost_model_query / query_events / teams_teams (features cost_model and teams are hard dependencies).

CREATE TABLE IF NOT EXISTS chargeback_query_team (
    query_id    text PRIMARY KEY,
    team        text NOT NULL,
    resolved_by text,
    resolved_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chargeback_query_team_team_idx ON chargeback_query_team (team);

CREATE TABLE IF NOT EXISTS chargeback_settings (
    id            integer PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    allocate_idle boolean NOT NULL DEFAULT false
);
INSERT INTO chargeback_settings (id, allocate_idle) VALUES (1, false) ON CONFLICT (id) DO NOTHING;

CREATE TABLE IF NOT EXISTS chargeback_snapshots (
    id           bigserial PRIMARY KEY,
    period       text NOT NULL CHECK (period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'),
    generated_at timestamptz NOT NULL DEFAULT now(),
    pricing_ids  bigint[] NOT NULL DEFAULT '{}',
    payload      jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS chargeback_snapshots_period_idx ON chargeback_snapshots (period, generated_at);

CREATE OR REPLACE FUNCTION chargeback_snapshots_immutable() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'chargeback_snapshots are immutable';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS chargeback_snapshots_no_change ON chargeback_snapshots;
CREATE TRIGGER chargeback_snapshots_no_change BEFORE UPDATE OR DELETE ON chargeback_snapshots
    FOR EACH ROW EXECUTE FUNCTION chargeback_snapshots_immutable();

CREATE OR REPLACE VIEW chargeback_team_daily AS
    SELECT (c.end_time AT TIME ZONE 'UTC')::date AS day,
           coalesce(t.team, 'Unassigned') AS team,
           count(*)::bigint AS queries,
           coalesce(sum(e.cpu_s), 0)::double precision AS cpu_s,
           coalesce(sum(e.physical_input_bytes), 0)::double precision AS scan_bytes,
           coalesce(sum(c.cost_total_usd), 0)::double precision AS cost_usd
      FROM cost_model_query c
      LEFT JOIN chargeback_query_team t ON t.query_id = c.query_id
      LEFT JOIN query_events e ON e.query_id = c.query_id
     WHERE c.end_time IS NOT NULL
     GROUP BY 1, 2;

CREATE OR REPLACE VIEW chargeback_budget_alerts AS
    SELECT s.team,
           to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM') AS period,
           s.cost_usd,
           b.monthly_budget_usd::double precision AS budget,
           (s.cost_usd / b.monthly_budget_usd * 100)::double precision AS pct
      FROM (SELECT team, sum(cost_usd) AS cost_usd
              FROM chargeback_team_daily
             WHERE to_char(day, 'YYYY-MM') = to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM')
             GROUP BY team) s
      JOIN teams_teams b ON b.name = s.team
     WHERE b.monthly_budget_usd IS NOT NULL AND b.monthly_budget_usd > 0
       AND round((s.cost_usd / b.monthly_budget_usd * 100)::numeric, 6) >= 80;

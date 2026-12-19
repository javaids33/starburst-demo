-- Marker so failures already seen when an incident resolved cannot re-open it on the next tick.
CREATE TABLE IF NOT EXISTS workload_impact_resolved (
    app_name    text NOT NULL,
    error_code  text NOT NULL,
    resolved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_name, error_code)
);

-- cost_alerts: threshold rules over cost_model / chargeback data and the alerts they fire (one per rule, day, scope).

CREATE TABLE IF NOT EXISTS cost_alerts_rules (
    id          bigserial PRIMARY KEY,
    scope       text NOT NULL CHECK (scope IN ('cluster', 'team', 'user')),
    scope_value text NOT NULL DEFAULT '',
    kind        text NOT NULL CHECK (kind IN ('daily_spike', 'daily_budget', 'query_cost', 'monthly_budget_pct')),
    threshold   numeric NOT NULL CHECK (threshold >= 0),
    enabled     boolean NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CHECK (scope <> 'cluster' OR scope_value = ''),
    CHECK (kind <> 'monthly_budget_pct' OR scope = 'team')
);

CREATE TABLE IF NOT EXISTS cost_alerts_alerts (
    id          bigserial PRIMARY KEY,
    rule_id     bigint NOT NULL REFERENCES cost_alerts_rules (id) ON DELETE CASCADE,
    day         date NOT NULL,
    scope_value text NOT NULL DEFAULT '',
    observed    numeric NOT NULL,
    threshold   numeric NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rule_id, day, scope_value)
);
CREATE INDEX IF NOT EXISTS cost_alerts_alerts_day_idx ON cost_alerts_alerts (day);

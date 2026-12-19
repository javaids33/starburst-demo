-- tuning_advisor: findings produced by the rule engine.
CREATE TABLE IF NOT EXISTS tuning_advisor_findings (
    id                bigserial PRIMARY KEY,
    rule_id           text NOT NULL,
    severity          text NOT NULL CHECK (severity IN ('info', 'warning', 'critical')),
    scope_type        text NOT NULL CHECK (scope_type IN ('catalog', 'session', 'cluster', 'table', 'resource_group')),
    scope_name        text NOT NULL,
    title             text NOT NULL,
    recommendation    text NOT NULL,
    evidence          jsonb NOT NULL DEFAULT '[]'::jsonb,
    suggested_change  jsonb NOT NULL DEFAULT '{}'::jsonb,
    status            text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'dismissed', 'applied')),
    baseline_severity text,          -- severity when dismissed/applied; a worse severity reopens the finding
    first_seen        timestamptz NOT NULL DEFAULT now(),
    last_seen         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (rule_id, scope_name)
);
CREATE INDEX IF NOT EXISTS tuning_advisor_findings_status_idx ON tuning_advisor_findings (status, last_seen DESC);

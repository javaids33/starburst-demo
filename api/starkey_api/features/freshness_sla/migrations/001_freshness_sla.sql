CREATE TABLE IF NOT EXISTS freshness_sla_slas (
    id               bigserial PRIMARY KEY,
    fqn              text NOT NULL UNIQUE,
    kind             text NOT NULL CHECK (kind IN ('daily_by', 'max_age')),
    deadline_time    time,
    tz               text NOT NULL DEFAULT 'UTC',
    max_age_minutes  integer CHECK (max_age_minutes IS NULL OR max_age_minutes > 0),
    grace_minutes    integer NOT NULL DEFAULT 0 CHECK (grace_minutes >= 0),
    owner            text,
    enabled          boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS freshness_sla_status (
    fqn             text PRIMARY KEY,
    last_updated_at timestamptz,
    state           text NOT NULL DEFAULT 'unknown' CHECK (state IN ('ok', 'at_risk', 'breached', 'unknown')),
    due_at          timestamptz,
    evaluated_at    timestamptz,
    breached_since  timestamptz
);

CREATE TABLE IF NOT EXISTS freshness_sla_breaches (
    id          bigserial PRIMARY KEY,
    sla_id      bigint NOT NULL,
    fqn         text NOT NULL,
    due_at      timestamptz,
    detected_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS freshness_sla_breaches_open_idx
    ON freshness_sla_breaches (sla_id) WHERE resolved_at IS NULL;
CREATE INDEX IF NOT EXISTS freshness_sla_breaches_fqn_idx ON freshness_sla_breaches (fqn, detected_at DESC);

CREATE OR REPLACE VIEW freshness_sla_status_v AS
    SELECT s.fqn, s.last_updated_at, s.state, s.due_at, s.evaluated_at, s.breached_since,
           l.id AS sla_id, l.kind, l.deadline_time, l.tz, l.max_age_minutes, l.grace_minutes, l.owner, l.enabled
      FROM freshness_sla_status s
      JOIN freshness_sla_slas l ON l.fqn = s.fqn;

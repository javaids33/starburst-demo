-- gov_audience_flagging: audience policy per sensitivity and flags for sensitive data feeding broad consumers.

CREATE TABLE IF NOT EXISTS gov_audience_flagging_policy (
    sensitivity        text PRIMARY KEY,
    max_audience_scope text NOT NULL CHECK (max_audience_scope IN ('team', 'org', 'external'))
);
INSERT INTO gov_audience_flagging_policy (sensitivity, max_audience_scope) VALUES
    ('pii', 'team'), ('restricted', 'team'), ('internal', 'org')
ON CONFLICT (sensitivity) DO NOTHING;

CREATE TABLE IF NOT EXISTS gov_audience_flagging_flags (
    id             bigserial PRIMARY KEY,
    consumer_id    bigint,
    consumer_label text NOT NULL,
    fqn            text NOT NULL,
    column_name    text NOT NULL,
    sensitivity    text NOT NULL,
    reason         text NOT NULL,
    first_seen     timestamptz NOT NULL DEFAULT now(),
    last_seen      timestamptz NOT NULL DEFAULT now(),
    status         text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'waived')),
    waiver_reason  text,
    UNIQUE (consumer_label, fqn, column_name)
);
CREATE INDEX IF NOT EXISTS gov_audience_flagging_flags_status ON gov_audience_flagging_flags (status, last_seen DESC);

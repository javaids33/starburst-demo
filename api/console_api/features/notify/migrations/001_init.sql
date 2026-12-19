-- notify: channels, routes, outbox, inbox and resolution log. notify_channels is the ONLY delivery configuration in Trino Console.

CREATE TABLE IF NOT EXISTS console.notify_channels (
    id      serial PRIMARY KEY,
    name    text NOT NULL UNIQUE,
    team    text,
    type    text NOT NULL CHECK (type IN ('webhook', 'slack', 'email', 'inapp')),
    config  jsonb NOT NULL DEFAULT '{}'::jsonb,
    enabled boolean NOT NULL DEFAULT true,
    auto    boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS notify_channels_team_idx ON console.notify_channels (team);

CREATE TABLE IF NOT EXISTS console.notify_routes (
    id               serial PRIMARY KEY,
    priority         integer NOT NULL DEFAULT 100,
    match            jsonb NOT NULL DEFAULT '{}'::jsonb,
    target           text NOT NULL CHECK (target IN ('owner', 'oncall', 'support_channel', 'team', 'channel')),
    channel_id       integer REFERENCES console.notify_channels (id) ON DELETE CASCADE,
    throttle_minutes integer NOT NULL DEFAULT 30,
    enabled          boolean NOT NULL DEFAULT true
);
CREATE INDEX IF NOT EXISTS notify_routes_priority_idx ON console.notify_routes (priority, id);

CREATE TABLE IF NOT EXISTS console.notify_outbox (
    id              bigserial PRIMARY KEY,
    dedup_key       text,
    channel_id      integer REFERENCES console.notify_channels (id) ON DELETE SET NULL,
    recipient       text,
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed', 'dead', 'suppressed')),
    attempts        integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    last_error      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    sent_at         timestamptz
);
CREATE INDEX IF NOT EXISTS notify_outbox_due_idx ON console.notify_outbox (next_attempt_at) WHERE status IN ('pending', 'failed');
CREATE INDEX IF NOT EXISTS notify_outbox_dedup_idx ON console.notify_outbox (dedup_key, created_at DESC) WHERE dedup_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS console.notify_inbox (
    id         bigserial PRIMARY KEY,
    user_name  text NOT NULL,
    team       text,
    title      text NOT NULL,
    body       text NOT NULL DEFAULT '',
    link       text,
    severity   text NOT NULL DEFAULT 'info',
    created_at timestamptz NOT NULL DEFAULT now(),
    read_at    timestamptz
);
CREATE INDEX IF NOT EXISTS notify_inbox_user_idx ON console.notify_inbox (user_name, created_at DESC);

CREATE TABLE IF NOT EXISTS console.notify_log (
    id    bigserial PRIMARY KEY,
    ts    timestamptz NOT NULL DEFAULT now(),
    kind  text,
    fqn   text,
    trace jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS notify_log_ts_idx ON console.notify_log (ts DESC);

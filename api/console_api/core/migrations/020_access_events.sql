-- Access events: the console's own authorization outcomes, written by the request middleware (core/reqlog.py).
--   denied = true  : a request the console refused (401, 403, or a 422 from the workflow_rbac write guard)
--   denied = false : a successful write (POST/PUT/PATCH/DELETE, 2xx) by a user denied within the last hour, kept so
--                    "denied, then retried" can be measured. Nothing else is recorded; this is not an access log.
-- Readers: platform_metrics (access-denied rate, denied-then-retried). Test users are excluded by the readers.
CREATE TABLE IF NOT EXISTS core_access_events (
    id        bigserial PRIMARY KEY,
    ts        timestamptz NOT NULL DEFAULT now(),
    user_name text NOT NULL,
    method    text NOT NULL,
    path      text NOT NULL,
    status    int NOT NULL,
    rid       text,
    denied    boolean NOT NULL
);
CREATE INDEX IF NOT EXISTS core_access_events_user_ts_idx ON core_access_events (user_name, ts);
CREATE INDEX IF NOT EXISTS core_access_events_ts_idx ON core_access_events (ts);

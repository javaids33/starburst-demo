-- auth: local users and sessions (opt-in via STARKEY_AUTH_MODE=session).
CREATE TABLE IF NOT EXISTS starkey.auth_users (
    user_name     text PRIMARY KEY,
    password_hash text NOT NULL,
    roles         text[] NOT NULL DEFAULT ARRAY['user']::text[],
    disabled      boolean NOT NULL DEFAULT false,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS starkey.auth_sessions (
    id         text PRIMARY KEY,
    user_name  text NOT NULL REFERENCES starkey.auth_users (user_name) ON DELETE CASCADE,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS auth_sessions_user_idx ON starkey.auth_sessions (user_name);
CREATE INDEX IF NOT EXISTS auth_sessions_expires_idx ON starkey.auth_sessions (expires_at);

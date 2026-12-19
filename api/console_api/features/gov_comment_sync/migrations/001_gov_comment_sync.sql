-- gov_comment_sync: per-object enable switch. fqn '*' is the global default (absent = off).
CREATE TABLE IF NOT EXISTS gov_comment_sync_settings (
    fqn        text PRIMARY KEY,
    enabled    boolean NOT NULL,
    updated_by text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

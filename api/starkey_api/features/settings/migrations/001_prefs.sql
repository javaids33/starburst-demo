-- settings: one row per user. prefs holds only the keys the user set explicitly (defaults live in service.py).
CREATE TABLE IF NOT EXISTS settings_prefs (
    user_name  text PRIMARY KEY,
    prefs      jsonb NOT NULL DEFAULT '{}'::jsonb,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS calendar_adopted (
    fingerprint text PRIMARY KEY,
    schedule_id uuid,
    adopted_by text,
    adopted_at timestamptz NOT NULL DEFAULT now()
);

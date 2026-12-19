-- nl2sql_assistant: one row per /ask call (generated SQL is never executed).
CREATE TABLE IF NOT EXISTS nl2sql_assistant_history (
    id              text        PRIMARY KEY,
    user_name       text        NOT NULL,
    conversation_id text,
    question        text        NOT NULL,
    sql             text,
    validated       boolean     NOT NULL DEFAULT false,
    provider        text,
    latency_ms      int,
    tokens          int         NOT NULL DEFAULT 0,
    feedback        smallint,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS nl2sql_assistant_history_user_idx
    ON nl2sql_assistant_history (user_name, created_at DESC);
CREATE INDEX IF NOT EXISTS nl2sql_assistant_history_conv_idx
    ON nl2sql_assistant_history (conversation_id, created_at);

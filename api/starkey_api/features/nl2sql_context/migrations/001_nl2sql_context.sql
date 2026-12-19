CREATE TABLE IF NOT EXISTS nl2sql_context_tables (
    fqn         text PRIMARY KEY,
    comment     text,
    columns     jsonb NOT NULL DEFAULT '[]'::jsonb,
    popularity  integer NOT NULL DEFAULT 0,
    sample_rows jsonb,
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS nl2sql_context_joins (
    a     text NOT NULL,
    b     text NOT NULL,
    count integer NOT NULL DEFAULT 0,
    PRIMARY KEY (a, b)
);

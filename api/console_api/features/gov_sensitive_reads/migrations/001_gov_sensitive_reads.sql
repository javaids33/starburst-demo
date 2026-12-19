-- gov_sensitive_reads: reads of sensitive (tagged) columns, client-tool rules, settings.

CREATE TABLE IF NOT EXISTS gov_sensitive_reads_reads (
    id           bigserial PRIMARY KEY,
    query_id     text NOT NULL,
    ts           timestamptz NOT NULL,
    user_name    text,
    principal    text,
    source       text,
    user_agent   text,
    client_tags  text[] NOT NULL DEFAULT '{}',
    client_info  text,
    tool         text,
    fqn          text NOT NULL,
    column_name  text NOT NULL,
    sensitivity  text NOT NULL,
    rows_read    bigint,
    rows_approx  boolean NOT NULL DEFAULT false,
    query_type   text,
    state        text,
    UNIQUE (query_id, fqn, column_name)
);
CREATE INDEX IF NOT EXISTS gov_sensitive_reads_reads_ts ON gov_sensitive_reads_reads (ts DESC);
CREATE INDEX IF NOT EXISTS gov_sensitive_reads_reads_user ON gov_sensitive_reads_reads (user_name, ts);
CREATE INDEX IF NOT EXISTS gov_sensitive_reads_reads_fqn ON gov_sensitive_reads_reads (fqn, column_name);

CREATE TABLE IF NOT EXISTS gov_sensitive_reads_client_rules (
    id         bigserial PRIMARY KEY,
    field      text NOT NULL CHECK (field IN ('source', 'user_agent', 'client_tag')),
    pattern    text NOT NULL,
    tool_name  text NOT NULL,
    UNIQUE (field, pattern)
);

INSERT INTO gov_sensitive_reads_client_rules (field, pattern, tool_name) VALUES
    ('source', 'trino-cli', 'trino-cli'),
    ('source', 'dbt', 'dbt'),
    ('user_agent', 'dbt', 'dbt'),
    ('client_tag', 'dbt', 'dbt'),
    ('source', 'superset', 'superset'),
    ('user_agent', 'superset', 'superset'),
    ('source', 'tableau', 'tableau'),
    ('user_agent', 'tableau', 'tableau'),
    ('source', 'jupyter', 'jupyter'),
    ('client_tag', 'jupyter', 'jupyter'),
    ('user_agent', 'jupyter', 'jupyter'),
    ('user_agent', 'trino-python-client', 'python-client'),
    ('source', 'trino-python-client', 'python-client'),
    ('source', 'trino-jdbc', 'jdbc'),
    ('user_agent', 'trino-jdbc', 'jdbc'),
    ('user_agent', 'jdbc', 'jdbc')
ON CONFLICT (field, pattern) DO NOTHING;

CREATE TABLE IF NOT EXISTS gov_sensitive_reads_settings (
    key    text PRIMARY KEY,
    value  text NOT NULL
);

CREATE OR REPLACE VIEW console.gov_sensitive_reads_v AS
SELECT id, query_id, ts, user_name, principal, source, user_agent, client_tags, client_info, tool,
       fqn, column_name, sensitivity, rows_read, rows_approx, query_type, state
FROM console.gov_sensitive_reads_reads;

CREATE OR REPLACE VIEW console_public.gov_sensitive_reads_v AS
SELECT * FROM console.gov_sensitive_reads_v;

-- usage: table/column usage analytics (producer contract; dependents read the views).

CREATE TABLE IF NOT EXISTS usage_table_daily (
    day        date   NOT NULL,
    fqn        text   NOT NULL,
    user_name  text   NOT NULL,
    queries    bigint NOT NULL DEFAULT 0,
    bytes_read bigint NOT NULL DEFAULT 0,
    rows_read  bigint NOT NULL DEFAULT 0,
    failed     bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (day, fqn, user_name)
);
CREATE INDEX IF NOT EXISTS usage_table_daily_fqn_idx ON usage_table_daily (fqn, day);

CREATE TABLE IF NOT EXISTS usage_column_daily (
    day         date   NOT NULL,
    fqn         text   NOT NULL,
    column_name text   NOT NULL,
    user_name   text   NOT NULL,
    queries     bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (day, fqn, column_name, user_name)
);
CREATE INDEX IF NOT EXISTS usage_column_daily_fqn_idx ON usage_column_daily (fqn, day);

CREATE TABLE IF NOT EXISTS usage_processed (
    query_id     text PRIMARY KEY,
    processed_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS usage_products (
    id          bigserial PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    description text,
    owner       text,
    tag         text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS usage_product_members (
    product_id bigint NOT NULL REFERENCES usage_products (id) ON DELETE CASCADE,
    fqn        text   NOT NULL,
    PRIMARY KEY (product_id, fqn)
);

CREATE OR REPLACE VIEW usage_table_30d AS
    SELECT fqn,
           sum(queries)::bigint                         AS queries,
           count(DISTINCT user_name)::bigint            AS distinct_users,
           max(day)                                     AS last_used,
           (sum(queries) + 3 * count(DISTINCT user_name))::bigint AS score
    FROM usage_table_daily
    WHERE day >= current_date - 30
    GROUP BY fqn;

CREATE OR REPLACE VIEW usage_popularity AS
    SELECT fqn, queries AS reads_30d, distinct_users AS users_30d FROM usage_table_30d;

CREATE OR REPLACE VIEW console_public.usage_table_30d AS SELECT * FROM usage_table_30d;
CREATE OR REPLACE VIEW console_public.usage_popularity AS SELECT * FROM usage_popularity;

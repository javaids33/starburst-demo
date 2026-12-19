-- EXPLAIN pushdown analyses of heavy federated queries, keyed by sha1(catalog, schema, sql).
CREATE TABLE IF NOT EXISTS connector_health_pushdown (
    sql_hash     text PRIMARY KEY,
    catalog      text NOT NULL,
    analysis     jsonb NOT NULL,
    explained_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS connector_health_pushdown_catalog_idx ON connector_health_pushdown (catalog, explained_at DESC);

-- usage_insights: pre-aggregated "how others use this table" facts mined from query_events SQL.
-- One row per (pattern, set of input tables of the query, user): RBAC and k-anonymity are applied at read time.
-- kind: join (partner = other table, pkey = 'lcol = rcol'), filter (partner = column, pkey = masked predicate),
--       column (pkey = column name), shape (pkey = query fingerprint, example = masked SQL), tool (pkey = client/source).

CREATE TABLE IF NOT EXISTS usage_insights_facts (
    kind         text        NOT NULL,
    fqn          text        NOT NULL,
    partner      text        NOT NULL DEFAULT '',
    pkey         text        NOT NULL,
    inputs_key   text        NOT NULL,
    input_tables text[]      NOT NULL DEFAULT '{}',
    user_name    text        NOT NULL,
    queries      bigint      NOT NULL DEFAULT 0,
    last_seen    timestamptz NOT NULL DEFAULT now(),
    example      text,
    example_raw  text,
    PRIMARY KEY (kind, fqn, partner, pkey, inputs_key, user_name)
);
CREATE INDEX IF NOT EXISTS usage_insights_facts_fqn_idx ON usage_insights_facts (fqn, kind);
CREATE INDEX IF NOT EXISTS usage_insights_facts_user_idx ON usage_insights_facts (user_name, kind);
CREATE INDEX IF NOT EXISTS usage_insights_facts_seen_idx ON usage_insights_facts (last_seen);

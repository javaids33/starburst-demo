-- pod_policy_compiler: per-tenant row filters and column masks compiled to load queries for data pods.
-- Applied inside schema `console` (search_path).

CREATE TABLE IF NOT EXISTS console.pod_policy_compiler_policies (
    id                bigserial PRIMARY KEY,
    tenant            text NOT NULL,
    schema_name       text NOT NULL,
    table_name        text NOT NULL,
    row_filter_sql    text,
    deny_columns      text[] NOT NULL DEFAULT '{}',
    mask_columns      jsonb NOT NULL DEFAULT '{}'::jsonb,
    default_deny_pii  boolean NOT NULL DEFAULT false,
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant, schema_name, table_name)
);
CREATE INDEX IF NOT EXISTS pod_policy_compiler_policies_tenant ON console.pod_policy_compiler_policies (tenant);

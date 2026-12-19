-- resource_groups: Trino's DB resource-group manager tables live in schema trino_rg (created here, final Trino 484
-- flyway V01..V10 shape, so the properties file sets resource-groups.db-migrations-enabled=false). Trino owns the
-- reads; this feature edits the rows. A thin audit table stays in the feature schema.

CREATE SCHEMA IF NOT EXISTS trino_rg;

CREATE TABLE IF NOT EXISTS trino_rg.resource_groups_global_properties (
    name  VARCHAR(128) NOT NULL PRIMARY KEY,
    value VARCHAR(512) NULL,
    CONSTRAINT resource_groups_global_properties_name_check CHECK (name IN ('cpu_quota_period', 'physical_data_scan_quota_period'))
);

CREATE TABLE IF NOT EXISTS trino_rg.resource_groups (
    resource_group_id BIGSERIAL PRIMARY KEY,
    name VARCHAR(250) NOT NULL,
    soft_memory_limit VARCHAR(128),
    max_queued INT NOT NULL,
    soft_concurrency_limit INT,
    hard_concurrency_limit INT NOT NULL,
    scheduling_policy VARCHAR(128),
    scheduling_weight INT,
    jmx_export BOOLEAN,
    soft_cpu_limit VARCHAR(128),
    hard_cpu_limit VARCHAR(128),
    parent BIGINT,
    environment VARCHAR(128),
    hard_physical_data_scan_limit VARCHAR(128),
    FOREIGN KEY (parent) REFERENCES trino_rg.resource_groups (resource_group_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS trino_rg.selectors (
    resource_group_id BIGINT NOT NULL,
    priority BIGINT NOT NULL,
    user_regex VARCHAR(512),
    source_regex VARCHAR(512),
    query_type VARCHAR(512),
    client_tags VARCHAR(512),
    selector_resource_estimate VARCHAR(1024),
    user_group_regex VARCHAR(2048),
    id BIGSERIAL PRIMARY KEY,
    original_user_regex VARCHAR(512),
    authenticated_user_regex VARCHAR(512),
    query_text_regex VARCHAR(1024),
    FOREIGN KEY (resource_group_id) REFERENCES trino_rg.resource_groups (resource_group_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS trino_rg.exact_match_source_selectors (
    environment VARCHAR(128),
    source VARCHAR(512) NOT NULL,
    query_type VARCHAR(512),
    update_time TIMESTAMP NOT NULL,
    resource_group_id VARCHAR(256) NOT NULL,
    PRIMARY KEY (environment, source, resource_group_id),
    UNIQUE (source, environment, query_type, resource_group_id)
);

-- Seed (only into an empty tree): adhoc (catch-all), dashboards, workflows, prod. Highest selector priority wins.
DO $seed$
DECLARE
    g_adhoc BIGINT; g_dash BIGINT; g_wf BIGINT; g_prod BIGINT;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM trino_rg.resource_groups) THEN
        INSERT INTO trino_rg.resource_groups (name, soft_memory_limit, max_queued, soft_concurrency_limit, hard_concurrency_limit, scheduling_policy, jmx_export)
            VALUES ('adhoc', '30%', 100, NULL, 10, 'fair', true) RETURNING resource_group_id INTO g_adhoc;
        INSERT INTO trino_rg.resource_groups (name, soft_memory_limit, max_queued, soft_concurrency_limit, hard_concurrency_limit, scheduling_policy, jmx_export)
            VALUES ('dashboards', '25%', 200, NULL, 8, 'fair', true) RETURNING resource_group_id INTO g_dash;
        INSERT INTO trino_rg.resource_groups (name, soft_memory_limit, max_queued, soft_concurrency_limit, hard_concurrency_limit, scheduling_policy, jmx_export)
            VALUES ('workflows', '25%', 100, NULL, 4, 'fair', true) RETURNING resource_group_id INTO g_wf;
        INSERT INTO trino_rg.resource_groups (name, soft_memory_limit, max_queued, soft_concurrency_limit, hard_concurrency_limit, scheduling_policy, jmx_export)
            VALUES ('prod', '40%', 100, NULL, 10, 'query_priority', true) RETURNING resource_group_id INTO g_prod;
        INSERT INTO trino_rg.selectors (resource_group_id, priority, client_tags) VALUES (g_prod, 400, '["prod"]');
        INSERT INTO trino_rg.selectors (resource_group_id, priority, source_regex) VALUES (g_dash, 300, '(?i).*(superset|metabase|tableau|looker|grafana).*');
        INSERT INTO trino_rg.selectors (resource_group_id, priority, source_regex) VALUES (g_wf, 200, '(?i)(starkey-(job|dag|schedule).*|airflow.*|dbt.*)');
        INSERT INTO trino_rg.selectors (resource_group_id, priority) VALUES (g_adhoc, 1);
    END IF;
END
$seed$;

-- Dedicated login role for Trino's DB manager (dev default password; local only).
DO $role$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'trino_rg') THEN
        CREATE ROLE trino_rg LOGIN PASSWORD 'trino_rg';
    END IF;
    GRANT USAGE ON SCHEMA trino_rg TO trino_rg;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA trino_rg TO trino_rg;
    GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA trino_rg TO trino_rg;
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'resource_groups: could not create/grant role trino_rg (insufficient privilege)';
END
$role$;

CREATE TABLE IF NOT EXISTS resource_groups_audit (
    id         bigserial PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    actor      text NOT NULL,
    action     text NOT NULL,
    detail     jsonb NOT NULL DEFAULT '{}'::jsonb
);

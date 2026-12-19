-- workload_classifier: rules engine tables, per-query classification and the Insights view.
-- Applied by the core migration runner inside schema `starkey` (search_path). Self-contained.

CREATE TABLE IF NOT EXISTS workload_classifier_rules (
    id          bigserial PRIMARY KEY,
    priority    integer NOT NULL,
    name        text NOT NULL,
    workload_type text NOT NULL CHECK (workload_type IN ('adhoc', 'dashboard', 'workflow', 'prod_app', 'unknown')),
    match_field text NOT NULL CHECK (match_field IN ('source', 'client_tag', 'client_info', 'user', 'user_agent', 'query_type')),
    match_op    text NOT NULL CHECK (match_op IN ('equals', 'prefix', 'regex', 'contains')),
    pattern     text NOT NULL,
    enabled     boolean NOT NULL DEFAULT true,
    criticality text NOT NULL DEFAULT 'normal' CHECK (criticality IN ('low', 'normal', 'high', 'critical')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS workload_classifier_rules_priority_idx ON workload_classifier_rules (priority, id);

CREATE TABLE IF NOT EXISTS workload_classifier_query_class (
    query_id      text PRIMARY KEY,
    workload_type text NOT NULL,
    rule_id       bigint REFERENCES workload_classifier_rules (id) ON DELETE SET NULL,
    app_name      text,
    classified_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS workload_classifier_query_class_type_idx ON workload_classifier_query_class (workload_type);

CREATE OR REPLACE VIEW workload_classifier_v AS
    SELECT qc.query_id,
           qc.workload_type,
           qc.app_name,
           COALESCE(r.criticality, 'normal') AS criticality,
           qc.rule_id
      FROM workload_classifier_query_class qc
      LEFT JOIN workload_classifier_rules r ON r.id = qc.rule_id;

-- Seed rules (priority ascending, first enabled match wins).
INSERT INTO workload_classifier_rules (priority, name, workload_type, match_field, match_op, pattern, criticality) VALUES
    (10, 'prod tag -> prod_app',                   'prod_app',  'client_tag', 'equals', 'prod', 'critical'),
    (20, 'BI tools by source -> dashboard',        'dashboard', 'source',     'regex',  '^(superset|tableau|metabase|grafana|powerbi|looker)', 'normal'),
    (30, 'orchestrators by source -> workflow',    'workflow',  'source',     'regex',  '^(airflow|dbt|dagster)', 'normal'),
    (31, 'starkey jobs by source -> workflow',     'workflow',  'source',     'regex',  '^starkey-(jobs|dags|managed_mv|quality_checks|repl)', 'normal'),
    (32, 'orchestrator tags -> workflow',          'workflow',  'client_tag', 'regex',  '^(airflow|dbt|dagster)', 'normal'),
    (40, 'app: tag -> prod_app',                   'prod_app',  'client_tag', 'prefix', 'app:', 'normal'),
    (50, 'interactive clients by source -> adhoc', 'adhoc',     'source',     'regex',  '^(trino-cli|starkey-editor|starkey-ui|jupyter|dbeaver)', 'normal');

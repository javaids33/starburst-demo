-- platform_metrics: hourly rollups of query_events, cluster samples, resource-group samples, cost, plus a small
-- config audit trail. Applied inside schema `console`. Every table is derived data and can be rebuilt.
-- `simulated` marks seeded capacity history (never live).

CREATE TABLE IF NOT EXISTS platform_metrics_state (
    key        text PRIMARY KEY,
    value      text,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- one row per (hour, user, tool, driver, driver version, resource group)
CREATE TABLE IF NOT EXISTS platform_metrics_hourly (
    hour           timestamptz NOT NULL,
    user_name      text NOT NULL,
    tool           text NOT NULL,
    driver         text NOT NULL,
    driver_version text NOT NULL DEFAULT '',
    resource_group text NOT NULL DEFAULT '',
    queries        bigint NOT NULL DEFAULT 0,
    finished       bigint NOT NULL DEFAULT 0,
    failed         bigint NOT NULL DEFAULT 0,
    canceled       bigint NOT NULL DEFAULT 0,
    user_errors    bigint NOT NULL DEFAULT 0,
    system_errors  bigint NOT NULL DEFAULT 0,
    denied         bigint NOT NULL DEFAULT 0,
    cpu_s          double precision NOT NULL DEFAULT 0,
    wall_s         double precision NOT NULL DEFAULT 0,
    queued_s       double precision NOT NULL DEFAULT 0,
    analysis_s     double precision NOT NULL DEFAULT 0,
    planning_s     double precision NOT NULL DEFAULT 0,
    execution_s    double precision NOT NULL DEFAULT 0,
    scan_bytes     bigint NOT NULL DEFAULT 0,
    scan_rows      bigint NOT NULL DEFAULT 0,
    out_rows       bigint NOT NULL DEFAULT 0,
    written_bytes  bigint NOT NULL DEFAULT 0,
    written_rows   bigint NOT NULL DEFAULT 0,
    spill_events   bigint NOT NULL DEFAULT 0,
    spilled_bytes  bigint NOT NULL DEFAULT 0,
    peak_mem_max   bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, user_name, tool, driver, driver_version, resource_group)
);
CREATE INDEX IF NOT EXISTS platform_metrics_hourly_user_idx ON platform_metrics_hourly (user_name, hour);

CREATE TABLE IF NOT EXISTS platform_metrics_errors (
    hour       timestamptz NOT NULL,
    error_code text NOT NULL,
    error_type text NOT NULL DEFAULT '',
    n          bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, error_code, error_type)
);

-- log-bucket histograms (queue wait, planning, execution): percentiles survive the rollup
CREATE TABLE IF NOT EXISTS platform_metrics_hist (
    hour   timestamptz NOT NULL,
    metric text NOT NULL,
    bucket smallint NOT NULL,
    n      bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, metric, bucket)
);

CREATE TABLE IF NOT EXISTS platform_metrics_groups (
    hour       timestamptz NOT NULL,
    grp        text NOT NULL,
    queries    bigint NOT NULL DEFAULT 0,
    cpu_s      double precision NOT NULL DEFAULT 0,
    scan_bytes bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, grp)
);

-- table traffic: reads (every table a query touched, views included) and writes
CREATE TABLE IF NOT EXISTS platform_metrics_tables (
    hour          timestamptz NOT NULL,
    fqn           text NOT NULL,
    user_name     text NOT NULL,
    reads         bigint NOT NULL DEFAULT 0,
    writes        bigint NOT NULL DEFAULT 0,
    written_bytes bigint NOT NULL DEFAULT 0,
    written_rows  bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, fqn, user_name)
);
CREATE INDEX IF NOT EXISTS platform_metrics_tables_fqn_idx ON platform_metrics_tables (fqn, hour);

CREATE TABLE IF NOT EXISTS platform_metrics_fingerprints (
    day         date NOT NULL,
    fingerprint text NOT NULL,
    runs        bigint NOT NULL DEFAULT 0,
    cpu_s       double precision NOT NULL DEFAULT 0,
    wall_s      double precision NOT NULL DEFAULT 0,
    scan_bytes  bigint NOT NULL DEFAULT 0,
    users       text[] NOT NULL DEFAULT '{}',
    tools       text[] NOT NULL DEFAULT '{}',
    tables      text[] NOT NULL DEFAULT '{}',
    sample_sql  text,
    PRIMARY KEY (day, fingerprint)
);

CREATE TABLE IF NOT EXISTS platform_metrics_denials (
    query_id    text PRIMARY KEY,
    ts          timestamptz NOT NULL,
    user_name   text NOT NULL,
    error_code  text,
    fingerprint text,
    tables      text[] NOT NULL DEFAULT '{}',
    message     text
);
CREATE INDEX IF NOT EXISTS platform_metrics_denials_ts_idx ON platform_metrics_denials (ts);

CREATE TABLE IF NOT EXISTS platform_metrics_memory (
    query_id      text PRIMARY KEY,
    ts            timestamptz NOT NULL,
    user_name     text NOT NULL,
    tool          text NOT NULL,
    peak_mem      bigint NOT NULL DEFAULT 0,
    spilled_bytes bigint NOT NULL DEFAULT 0,
    wall_s        double precision,
    sample_sql    text
);
CREATE INDEX IF NOT EXISTS platform_metrics_memory_ts_idx ON platform_metrics_memory (ts);

-- internal (console-owned) queries: crawls, samplers, retention
CREATE TABLE IF NOT EXISTS platform_metrics_internal (
    hour    timestamptz NOT NULL,
    source  text NOT NULL,
    queries bigint NOT NULL DEFAULT 0,
    failed  bigint NOT NULL DEFAULT 0,
    wall_s  double precision NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, source)
);

-- cluster capacity, one row per hour; simulated = seeded history, never live
CREATE TABLE IF NOT EXISTS platform_metrics_capacity (
    hour          timestamptz PRIMARY KEY,
    samples       int NOT NULL DEFAULT 0,
    nodes_min     int,
    nodes_max     int,
    nodes_avg     double precision,
    cpu_avg       double precision,
    cpu_max       double precision,
    heap_used_avg bigint,
    heap_used_max bigint,
    heap_max      bigint,
    running_avg   double precision,
    running_max   int,
    queued_avg    double precision,
    queued_max    int,
    node_joins    int NOT NULL DEFAULT 0,
    node_leaves   int NOT NULL DEFAULT 0,
    simulated     boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS platform_metrics_rg (
    hour         timestamptz NOT NULL,
    rg           text NOT NULL,
    samples      int NOT NULL DEFAULT 0,
    running_sum  bigint NOT NULL DEFAULT 0,
    running_max  int NOT NULL DEFAULT 0,
    queued_sum   bigint NOT NULL DEFAULT 0,
    queued_max   int NOT NULL DEFAULT 0,
    simulated    boolean NOT NULL DEFAULT false,
    PRIMARY KEY (hour, rg)
);

CREATE TABLE IF NOT EXISTS platform_metrics_cost (
    hour           timestamptz NOT NULL,
    resource_group text NOT NULL,
    queries        bigint NOT NULL DEFAULT 0,
    cost_usd       double precision NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, resource_group)
);

-- API 4xx counted from the access log (403 permission denied, 401 not authenticated)
CREATE TABLE IF NOT EXISTS platform_metrics_api (
    hour      timestamptz NOT NULL,
    status    int NOT NULL,
    user_name text NOT NULL,
    n         bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (hour, status, user_name)
);

-- grant / team-member / team-mapping changes, found by diffing snapshots of the owning tables
CREATE TABLE IF NOT EXISTS platform_metrics_audit (
    id        bigserial PRIMARY KEY,
    ts        timestamptz NOT NULL DEFAULT now(),
    kind      text NOT NULL CHECK (kind IN ('grant', 'member', 'mapping')),
    action    text NOT NULL CHECK (action IN ('add', 'remove', 'change')),
    subject   text NOT NULL,
    detail    jsonb NOT NULL DEFAULT '{}'::jsonb,
    simulated boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS platform_metrics_audit_ts_idx ON platform_metrics_audit (ts);

CREATE TABLE IF NOT EXISTS platform_metrics_snapshot (
    kind text NOT NULL,
    key  text NOT NULL,
    doc  jsonb NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (kind, key)
);

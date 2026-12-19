-- api_events: query_events (Trino event listener ingest), plans, completed_seq, watermarks.
-- Applied by the core migration runner inside schema `starkey` (search_path). Self-contained.

CREATE SEQUENCE IF NOT EXISTS query_events_completed_seq;

CREATE TABLE IF NOT EXISTS query_events (
    id                      bigserial UNIQUE,
    query_id                text PRIMARY KEY,
    env                     text,
    internal                boolean NOT NULL DEFAULT false,
    state                   text,
    query_type              text,
    user_name               text,
    principal               text,
    groups                  text[] NOT NULL DEFAULT '{}',
    source                  text,
    client_tags             text[] NOT NULL DEFAULT '{}',
    client_info             text,
    user_agent              text,
    remote_client_address   text,
    resource_group          text,
    server_version          text,
    catalog                 text,
    schema_name             text,
    sql                     text,
    fingerprint             text,
    plan_hash               text,
    tables                  text[] NOT NULL DEFAULT '{}',
    meta_tables             text[] NOT NULL DEFAULT '{}',
    catalogs                text[] NOT NULL DEFAULT '{}',
    input_tables            text[] NOT NULL DEFAULT '{}',
    output_table            text,
    output_table_source     text,
    io_inputs               jsonb,
    io_output               jsonb,
    column_lineage          jsonb,
    create_time             timestamptz,
    execution_start_time    timestamptz,
    end_time                timestamptz,
    queued_s                double precision,
    analysis_s              double precision,
    planning_s              double precision,
    execution_s             double precision,
    cpu_s                   double precision,
    wall_s                  double precision,
    scheduled_s             double precision,
    physical_input_bytes    bigint,
    physical_input_rows     bigint,
    processed_input_bytes   bigint,
    processed_input_rows    bigint,
    output_bytes            bigint,
    output_rows             bigint,
    written_bytes           bigint,
    written_rows            bigint,
    peak_user_memory_bytes  bigint,
    peak_total_memory_bytes bigint,
    cumulative_memory       double precision,
    spilled_bytes           bigint,
    completed_splits        integer,
    error_code              text,
    error_type              text,
    failure_message         text,
    completed_seq           bigint UNIQUE,
    received_at             timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS query_event_plans (
    query_id           text PRIMARY KEY REFERENCES query_events (query_id) ON DELETE CASCADE,
    plan               text,
    json_plan          jsonb,
    operator_summaries jsonb
);

CREATE INDEX IF NOT EXISTS query_events_end_time_idx      ON query_events (end_time DESC);
CREATE INDEX IF NOT EXISTS query_events_user_end_idx      ON query_events (user_name, end_time);
CREATE INDEX IF NOT EXISTS query_events_source_idx        ON query_events (source);
CREATE INDEX IF NOT EXISTS query_events_state_idx         ON query_events (state);
CREATE INDEX IF NOT EXISTS query_events_fingerprint_idx   ON query_events (fingerprint, end_time);
CREATE INDEX IF NOT EXISTS query_events_output_table_idx  ON query_events (output_table);
CREATE INDEX IF NOT EXISTS query_events_completed_seq_idx ON query_events (completed_seq);
CREATE INDEX IF NOT EXISTS query_events_internal_end_idx  ON query_events (internal, end_time);
CREATE INDEX IF NOT EXISTS query_events_client_tags_gin   ON query_events USING GIN (client_tags);
CREATE INDEX IF NOT EXISTS query_events_tables_gin        ON query_events USING GIN (tables);

CREATE OR REPLACE VIEW query_events_completed AS
    SELECT * FROM query_events WHERE completed_seq IS NOT NULL;

CREATE TABLE IF NOT EXISTS core_watermarks (
    consumer   text PRIMARY KEY,
    value      bigint NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now()
);

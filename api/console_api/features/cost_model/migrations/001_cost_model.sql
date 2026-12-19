-- cost_model: pricing config + per-query allocated cost.

CREATE TABLE IF NOT EXISTS cost_model_pricing (
    id              bigserial PRIMARY KEY,
    effective_from  timestamptz NOT NULL DEFAULT now(),
    model           text NOT NULL DEFAULT 'vcpu_hour' CHECK (model IN ('vcpu_hour', 'node_hour')),
    vcpu_hour_usd   double precision NOT NULL DEFAULT 0.04 CHECK (vcpu_hour_usd >= 0),
    node_hour_usd   double precision NOT NULL DEFAULT 0.40 CHECK (node_hour_usd >= 0),
    vcpus_per_node  integer NOT NULL DEFAULT 8 CHECK (vcpus_per_node > 0),
    mem_gb_hour_usd double precision NOT NULL DEFAULT 0.005 CHECK (mem_gb_hour_usd >= 0),
    scan_tb_usd     double precision NOT NULL DEFAULT 5.0 CHECK (scan_tb_usd >= 0),
    cluster_nodes   integer NOT NULL DEFAULT 1 CHECK (cluster_nodes >= 0),
    currency        text NOT NULL DEFAULT 'USD',
    created_by      text
);
CREATE INDEX IF NOT EXISTS cost_model_pricing_eff_idx ON cost_model_pricing (effective_from);

-- the seed row applies to all history
INSERT INTO cost_model_pricing (effective_from, created_by)
SELECT TIMESTAMPTZ '1970-01-01 00:00:00+00', 'seed'
WHERE NOT EXISTS (SELECT 1 FROM cost_model_pricing);

CREATE TABLE IF NOT EXISTS cost_model_query (
    query_id        text PRIMARY KEY,
    end_time        timestamptz,
    user_name       text,
    source          text,
    fingerprint     text,
    catalogs        text[] NOT NULL DEFAULT '{}',
    resource_group  text,
    cost_cpu_usd    double precision NOT NULL DEFAULT 0,
    cost_mem_usd    double precision NOT NULL DEFAULT 0,
    cost_scan_usd   double precision NOT NULL DEFAULT 0,
    cost_total_usd  double precision NOT NULL DEFAULT 0,
    pricing_id      bigint,
    computed_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS cost_model_query_end_idx  ON cost_model_query (end_time);
CREATE INDEX IF NOT EXISTS cost_model_query_user_idx ON cost_model_query (user_name, end_time);

CREATE OR REPLACE VIEW cost_model_query_v AS
    SELECT query_id, end_time, user_name, source, fingerprint, catalogs, resource_group,
           cost_cpu_usd, cost_mem_usd, cost_scan_usd, cost_total_usd, pricing_id, computed_at
    FROM cost_model_query;

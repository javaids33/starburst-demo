-- pod_config_builder: saved tenant configs (YAML) produced by the builder wizard.
CREATE TABLE IF NOT EXISTS pod_config_builder_configs (
    id          bigserial PRIMARY KEY,
    tenant      text NOT NULL,
    yaml        text NOT NULL,
    created_by  text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS pod_config_builder_configs_tenant_idx
    ON pod_config_builder_configs (tenant, created_at DESC);

-- environments: registry of Trino Console environments (dev/uat/prod) with Trino and API endpoints.
-- Applied inside schema `console` (search_path). token_env holds the NAME of an environment variable, never a secret value.

CREATE TABLE IF NOT EXISTS console.environments_envs (
    name        text PRIMARY KEY CHECK (name ~ '^[a-z][a-z0-9_-]{0,39}$'),
    kind        text NOT NULL CHECK (kind IN ('dev', 'uat', 'prod')),
    trino_url   text NOT NULL,
    api_url     text,
    token_env   text CHECK (token_env IS NULL OR token_env ~ '^[A-Z_][A-Z0-9_]{0,99}$'),
    air_gapped  boolean NOT NULL DEFAULT false,
    is_local    boolean NOT NULL DEFAULT false,
    color       text CHECK (color IS NULL OR color ~ '^#[0-9a-fA-F]{6}$'),
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

-- At most one local environment (the one this control plane runs against).
CREATE UNIQUE INDEX IF NOT EXISTS environments_envs_one_local_idx
    ON console.environments_envs (is_local) WHERE is_local;

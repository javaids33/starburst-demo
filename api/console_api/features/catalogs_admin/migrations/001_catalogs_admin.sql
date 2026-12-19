-- catalogs_admin: versioned dynamic catalog definitions, encrypted secrets, apply history.
-- Secret values inside versions.properties are stored as {"$secret": <id>}; ciphertext is Fernet(secret_key).

CREATE TABLE IF NOT EXISTS console.catalogs_admin_catalogs (
    name            text PRIMARY KEY,
    connector       text NOT NULL,
    current_version integer NOT NULL DEFAULT 1,
    managed         boolean NOT NULL DEFAULT true,
    desired_state   text NOT NULL DEFAULT 'active' CHECK (desired_state IN ('active', 'disabled')),
    created_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS console.catalogs_admin_versions (
    name       text NOT NULL,
    version    integer NOT NULL,
    properties jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    note       text,
    PRIMARY KEY (name, version)
);

CREATE TABLE IF NOT EXISTS console.catalogs_admin_secrets (
    id         bigserial PRIMARY KEY,
    ref        text UNIQUE,
    ciphertext text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS console.catalogs_admin_history (
    id      bigserial PRIMARY KEY,
    name    text NOT NULL,
    action  text NOT NULL,
    version integer,
    outcome text NOT NULL CHECK (outcome IN ('ok', 'failed', 'rolled_back')),
    error   text,
    actor   text,
    ts      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS catalogs_admin_history_name_idx ON console.catalogs_admin_history (name, ts DESC);

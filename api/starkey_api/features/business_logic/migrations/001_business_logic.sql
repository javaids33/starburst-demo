-- business_logic: portable business logic registry (managed views, routines, snippets).
CREATE TABLE IF NOT EXISTS business_logic_assets (
    id               serial PRIMARY KEY,
    kind             text NOT NULL CHECK (kind IN ('view', 'routine', 'snippet')),
    fqname           text NOT NULL UNIQUE,
    sql              text NOT NULL,
    current_version  int NOT NULL DEFAULT 1,
    owner            text,
    description      text,
    deployed_version int,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS business_logic_versions (
    asset_id int NOT NULL REFERENCES business_logic_assets (id) ON DELETE CASCADE,
    version  int NOT NULL,
    sql      text NOT NULL,
    author   text,
    ts       timestamptz NOT NULL DEFAULT now(),
    note     text,
    PRIMARY KEY (asset_id, version)
);

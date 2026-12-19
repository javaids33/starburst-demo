-- bundle_import: uploaded promotion bundles, their dry-run plans and per-item apply results.
CREATE TABLE IF NOT EXISTS starkey.bundle_import_plans (
    id          uuid PRIMARY KEY,
    bundle_sha  text NOT NULL,
    source_env  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    status      text NOT NULL DEFAULT 'planned',
    actor       text,
    items       jsonb NOT NULL DEFAULT '[]'::jsonb,
    blob        bytea NOT NULL
);
CREATE INDEX IF NOT EXISTS bundle_import_plans_created_idx ON starkey.bundle_import_plans (created_at DESC);

CREATE TABLE IF NOT EXISTS starkey.bundle_import_results (
    plan_id  uuid NOT NULL REFERENCES starkey.bundle_import_plans (id) ON DELETE CASCADE,
    item_id  text NOT NULL,
    status   text NOT NULL,
    sql      jsonb NOT NULL DEFAULT '[]'::jsonb,
    error    text,
    ts       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (plan_id, item_id)
);

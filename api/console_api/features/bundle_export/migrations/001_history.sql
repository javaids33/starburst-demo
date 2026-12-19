-- bundle_export: history of produced bundles (the blob is the signed .tcbundle zip).
CREATE TABLE IF NOT EXISTS console.bundle_export_history (
    id          uuid PRIMARY KEY,
    created_at  timestamptz NOT NULL DEFAULT now(),
    selection   jsonb NOT NULL DEFAULT '{}'::jsonb,
    sha256      text NOT NULL,
    size        integer NOT NULL,
    signed      boolean NOT NULL DEFAULT false,
    actor       text NOT NULL,
    blob        bytea NOT NULL
);
CREATE INDEX IF NOT EXISTS bundle_export_history_created_idx ON console.bundle_export_history (created_at DESC);

-- gateway_router: audit trail of rule syncs (the gateway keeps its own tables in its own Postgres schema `gateway`).
CREATE TABLE IF NOT EXISTS gateway_router_syncs (
    id          bigserial PRIMARY KEY,
    actor       text NOT NULL,
    rule_count  integer NOT NULL,
    skipped     integer NOT NULL DEFAULT 0,
    path        text,
    synced_at   timestamptz NOT NULL DEFAULT now()
);

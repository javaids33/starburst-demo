-- mv_groups: coordinated refresh groups (a target MV plus its upstream managed-MV closure, run as a generated DAG).
CREATE TABLE IF NOT EXISTS mv_groups_groups (
    id                serial PRIMARY KEY,
    name              text NOT NULL UNIQUE,
    target_mv_id      int NOT NULL,
    hold_until_fresh  boolean NOT NULL DEFAULT true,
    dag_id            uuid,
    defs_fingerprint  text,
    owner             text,
    team              text,
    description       text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS mv_groups_groups_target_idx ON mv_groups_groups (target_mv_id);

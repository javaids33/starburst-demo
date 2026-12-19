-- workflow_rbac: schema grants per team. Roles come from teams_members (teams feature).
CREATE TABLE IF NOT EXISTS console.workflow_rbac_grants (
    team        text NOT NULL,
    catalog     text NOT NULL,
    schema_name text NOT NULL,           -- '*' grants every schema of the catalog
    allow_write boolean NOT NULL DEFAULT true,
    created_by  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (team, catalog, schema_name)
);

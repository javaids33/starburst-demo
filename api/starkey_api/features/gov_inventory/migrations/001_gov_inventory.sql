-- gov_inventory: one row per catalog/schema/table/view/column seen by the crawler.
CREATE TABLE IF NOT EXISTS gov_inventory_objects (
    fqn           text PRIMARY KEY,
    level         text NOT NULL CHECK (level IN ('catalog', 'schema', 'table', 'view', 'column')),
    catalog       text NOT NULL,
    schema_name   text,
    table_name    text,
    column_name   text,
    data_type     text,
    trino_comment text,
    last_seen_at  timestamptz NOT NULL DEFAULT now(),
    dropped       boolean NOT NULL DEFAULT false
);

CREATE INDEX IF NOT EXISTS gov_inventory_objects_catalog_idx ON gov_inventory_objects (catalog, dropped);
CREATE INDEX IF NOT EXISTS gov_inventory_objects_level_idx ON gov_inventory_objects (level);

-- Objects with no tag row and no contact row (gov_tags). Dropped objects are included and flagged.
CREATE OR REPLACE VIEW gov_inventory_untagged AS
SELECT o.*
FROM gov_inventory_objects o
WHERE NOT EXISTS (SELECT 1 FROM gov_tags_tags t WHERE t.fqn = o.fqn)
  AND NOT EXISTS (SELECT 1 FROM gov_tags_contacts c WHERE c.fqn = o.fqn);

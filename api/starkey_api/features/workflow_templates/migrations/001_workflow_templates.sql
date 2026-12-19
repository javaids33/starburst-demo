-- workflow_templates: parameterised job templates (gallery) and five seed templates.
CREATE TABLE IF NOT EXISTS workflow_templates_templates (
    id          text PRIMARY KEY,
    name        text NOT NULL,
    description text,
    kind        text NOT NULL DEFAULT 'job' CHECK (kind = 'job'),
    parameters  jsonb NOT NULL DEFAULT '[]'::jsonb,
    body        jsonb NOT NULL DEFAULT '[]'::jsonb,
    version     int NOT NULL DEFAULT 1,
    created_by  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

INSERT INTO workflow_templates_templates (id, name, description, kind, parameters, body, version, created_by) VALUES
(
    'incremental_watermark_load',
    'Incremental load by watermark',
    'Append rows from source whose watermark is newer than the latest watermark already in target.',
    'job',
    $p$[
      {"name": "source", "type": "table", "required": true},
      {"name": "target", "type": "table", "required": true},
      {"name": "watermark", "type": "identifier", "required": true},
      {"name": "floor", "type": "date", "default": "1970-01-01"}
    ]$p$::jsonb,
    $b$[
      {"kind": "sql", "sql": "INSERT INTO ${target} SELECT * FROM ${source} WHERE ${watermark} > COALESCE((SELECT max(${watermark}) FROM ${target}), CAST(${floor} AS timestamp))"}
    ]$b$::jsonb,
    1, 'starkey'
),
(
    'dedupe_latest_per_key',
    'Dedupe: latest row per key',
    'Write the newest row per key (by order column) from source into a new target table. The helper column _starkey_rn is dropped afterwards. Target must not exist yet.',
    'job',
    $p$[
      {"name": "source", "type": "table", "required": true},
      {"name": "target", "type": "identifier", "required": true},
      {"name": "key", "type": "identifier", "required": true},
      {"name": "order_by", "type": "identifier", "required": true}
    ]$p$::jsonb,
    $b$[
      {"kind": "sql", "sql": "CREATE TABLE ${target} AS SELECT * FROM (SELECT s.*, row_number() OVER (PARTITION BY ${key} ORDER BY ${order_by} DESC) AS _starkey_rn FROM ${source} s) WHERE _starkey_rn = 1"},
      {"kind": "sql", "sql": "ALTER TABLE ${target} DROP COLUMN _starkey_rn"}
    ]$b$::jsonb,
    1, 'starkey'
),
(
    'daily_snapshot',
    'Daily snapshot',
    'Replace one day of snapshot rows with the current contents of source, stamped with snapshot_date. Snapshot table must have a snapshot_date column first.',
    'job',
    $p$[
      {"name": "source", "type": "table", "required": true},
      {"name": "snapshot", "type": "table", "required": true},
      {"name": "as_of", "type": "date", "required": true}
    ]$p$::jsonb,
    $b$[
      {"kind": "sql", "sql": "DELETE FROM ${snapshot} WHERE snapshot_date = CAST(${as_of} AS date)"},
      {"kind": "sql", "sql": "INSERT INTO ${snapshot} SELECT CAST(${as_of} AS date) AS snapshot_date, s.* FROM ${source} s"}
    ]$b$::jsonb,
    1, 'starkey'
),
(
    'iceberg_maintenance',
    'Iceberg maintenance',
    'Compact small files with OPTIMIZE and expire old snapshots for one Iceberg table.',
    'job',
    $p$[
      {"name": "table", "type": "table", "required": true},
      {"name": "retention", "type": "string", "default": "7d"}
    ]$p$::jsonb,
    $b$[
      {"kind": "sql", "sql": "ALTER TABLE ${table} EXECUTE optimize"},
      {"kind": "sql", "sql": "ALTER TABLE ${table} EXECUTE expire_snapshots(retention_threshold => ${retention})"}
    ]$b$::jsonb,
    1, 'starkey'
),
(
    'ctas_aggregate',
    'CTAS aggregate',
    'Create a new table with row counts and a value total per group. Target must not exist yet.',
    'job',
    $p$[
      {"name": "source", "type": "table", "required": true},
      {"name": "target", "type": "identifier", "required": true},
      {"name": "group_by", "type": "identifier", "required": true},
      {"name": "value", "type": "identifier", "required": true}
    ]$p$::jsonb,
    $b$[
      {"kind": "sql", "sql": "CREATE TABLE ${target} AS SELECT ${group_by} AS group_key, count(*) AS row_count, sum(${value}) AS total_value FROM ${source} GROUP BY ${group_by}"}
    ]$b$::jsonb,
    1, 'starkey'
)
ON CONFLICT (id) DO NOTHING;

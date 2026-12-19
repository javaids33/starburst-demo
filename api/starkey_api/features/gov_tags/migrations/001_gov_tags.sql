-- gov_tags: tags, contacts, history, suggestion queue, Trino-facing views.

CREATE TABLE IF NOT EXISTS gov_tags_tags (
    id         bigserial PRIMARY KEY,
    fqn        text NOT NULL,
    level      text NOT NULL CHECK (level IN ('catalog', 'schema', 'table', 'column')),
    key        text NOT NULL,
    value      text NOT NULL,
    source     text NOT NULL DEFAULT 'manual'
               CHECK (source IN ('manual', 'inferred', 'ai', 'imported', 'propagated')),
    confidence real,
    created_by text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (fqn, key)
);
CREATE INDEX IF NOT EXISTS gov_tags_tags_key_value ON gov_tags_tags (key, value);

CREATE TABLE IF NOT EXISTS gov_tags_contacts (
    fqn             text PRIMARY KEY,
    owner           text,
    team            text,
    oncall          text,
    support_channel text,
    source          text NOT NULL DEFAULT 'manual',
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS gov_tags_history (
    id        bigserial PRIMARY KEY,
    fqn       text NOT NULL,
    key       text NOT NULL,
    old_value text,
    new_value text,
    actor     text,
    source    text,
    ts        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS gov_tags_history_fqn_ts ON gov_tags_history (fqn, ts DESC);

CREATE TABLE IF NOT EXISTS gov_tags_suggestions (
    id         bigserial PRIMARY KEY,
    fqn        text NOT NULL,
    field      text NOT NULL,
    value      text NOT NULL,
    source     text NOT NULL CHECK (source IN ('inferred', 'ai', 'derived-review')),
    confidence real,
    rationale  text,
    status     text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT now(),
    decided_by text,
    decided_at timestamptz
);
CREATE INDEX IF NOT EXISTS gov_tags_suggestions_status ON gov_tags_suggestions (status, created_at DESC);
CREATE INDEX IF NOT EXISTS gov_tags_suggestions_lookup ON gov_tags_suggestions (fqn, field, value);

-- Sensitive columns: a column-level tag, or a table-level tag (column_name '*'). sensitivity != 'public'.
CREATE OR REPLACE VIEW starkey_public.gov_tags_sensitive_columns AS
SELECT t.fqn,
       split_part(t.fqn, '.', 1) AS catalog,
       split_part(t.fqn, '.', 2) AS schema_name,
       split_part(t.fqn, '.', 3) AS table_name,
       CASE WHEN t.level = 'column' THEN split_part(t.fqn, '.', 4) ELSE '*' END AS column_name,
       t.value AS sensitivity
FROM starkey.gov_tags_tags t
WHERE t.key = 'sensitivity' AND t.value <> 'public' AND t.level IN ('table', 'column');

-- Effective contacts and sensitivity per known object (closest ancestor with a non-null value wins).
CREATE OR REPLACE VIEW starkey_public.gov_tags_effective_v AS
WITH known AS (
    SELECT fqn FROM starkey.gov_tags_tags
    UNION
    SELECT fqn FROM starkey.gov_tags_contacts
)
SELECT k.fqn,
       (SELECT c.owner FROM starkey.gov_tags_contacts c
         WHERE c.owner IS NOT NULL AND (k.fqn = c.fqn OR left(k.fqn, length(c.fqn) + 1) = c.fqn || '.')
         ORDER BY length(c.fqn) DESC LIMIT 1) AS owner,
       (SELECT c.team FROM starkey.gov_tags_contacts c
         WHERE c.team IS NOT NULL AND (k.fqn = c.fqn OR left(k.fqn, length(c.fqn) + 1) = c.fqn || '.')
         ORDER BY length(c.fqn) DESC LIMIT 1) AS team,
       (SELECT c.oncall FROM starkey.gov_tags_contacts c
         WHERE c.oncall IS NOT NULL AND (k.fqn = c.fqn OR left(k.fqn, length(c.fqn) + 1) = c.fqn || '.')
         ORDER BY length(c.fqn) DESC LIMIT 1) AS oncall,
       (SELECT c.support_channel FROM starkey.gov_tags_contacts c
         WHERE c.support_channel IS NOT NULL AND (k.fqn = c.fqn OR left(k.fqn, length(c.fqn) + 1) = c.fqn || '.')
         ORDER BY length(c.fqn) DESC LIMIT 1) AS support_channel,
       (SELECT t.value FROM starkey.gov_tags_tags t
         WHERE t.key = 'sensitivity' AND (k.fqn = t.fqn OR left(k.fqn, length(t.fqn) + 1) = t.fqn || '.')
         ORDER BY length(t.fqn) DESC LIMIT 1) AS sensitivity
FROM known k;

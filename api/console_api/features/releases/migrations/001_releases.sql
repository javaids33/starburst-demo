-- releases: planned changes to catalog objects (a named change set, a target environment, an apply window).
CREATE TABLE IF NOT EXISTS releases_releases (
    id            bigserial PRIMARY KEY,
    name          text NOT NULL,
    description   text NOT NULL DEFAULT '',
    target_env    text NOT NULL DEFAULT 'prod',
    catalog       text,                                   -- default catalog for unqualified names
    source_kind   text NOT NULL DEFAULT 'ddl' CHECK (source_kind IN ('diff', 'catalog_json', 'ddl')),
    source        jsonb NOT NULL DEFAULT '{}'::jsonb,
    state         text NOT NULL DEFAULT 'draft' CHECK (state IN
                  ('draft', 'planned', 'approved', 'scheduled', 'applying', 'applied', 'failed', 'rolled_back')),
    risk          text,                                   -- low | medium | high | critical (after planning)
    summary       jsonb NOT NULL DEFAULT '{}'::jsonb,     -- counts, errors, warnings, validator notes
    impact        jsonb NOT NULL DEFAULT '[]'::jsonb,     -- per-object impact list
    window_start  timestamptz,
    schedule_id   text,
    apply_count   integer NOT NULL DEFAULT 0,
    created_by    text,
    approved_by   text,
    approved_at   timestamptz,
    planned_at    timestamptz,
    applied_at    timestamptz,
    finished_at   timestamptz,
    error         text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS releases_releases_state_ix ON releases_releases (state, window_start);

CREATE TABLE IF NOT EXISTS releases_steps (
    id            bigserial PRIMARY KEY,
    release_id    bigint NOT NULL REFERENCES releases_releases (id) ON DELETE CASCADE,
    idx           integer NOT NULL,
    kind          text NOT NULL,
    object_fqn    text,
    sql           text NOT NULL,
    risk          text NOT NULL DEFAULT 'low',
    findings      jsonb NOT NULL DEFAULT '[]'::jsonb,     -- [{severity, message}] from planning + sql_lint
    before_text   text NOT NULL DEFAULT '',
    after_text    text NOT NULL DEFAULT '',
    status        text NOT NULL DEFAULT 'pending' CHECK (status IN
                  ('pending', 'running', 'ok', 'failed', 'skipped', 'rolled_back', 'rollback_failed')),
    error         text,
    query_id      text,
    rollback_info jsonb,                                  -- {existed, snapshot_id, rollback_sql[], irreversible, note}
    started_at    timestamptz,
    finished_at   timestamptz,
    UNIQUE (release_id, idx)
);

CREATE TABLE IF NOT EXISTS releases_events (
    id          bigserial PRIMARY KEY,
    release_id  bigint NOT NULL REFERENCES releases_releases (id) ON DELETE CASCADE,
    ts          timestamptz NOT NULL DEFAULT now(),
    actor       text,
    event       text NOT NULL,
    detail      text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS releases_events_rel_ix ON releases_events (release_id, id);

-- explorer_search: one row per searchable object. Rebuilt by the crawl worker and POST /reindex.
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS explorer_search_index (
    object_type  text        NOT NULL CHECK (object_type IN ('table', 'view', 'column', 'saved')),
    fqn          text        NOT NULL,
    name         text        NOT NULL,
    column_name  text        NOT NULL DEFAULT '',
    comment      text        NOT NULL DEFAULT '',
    tsv          tsvector    GENERATED ALWAYS AS (
                     setweight(to_tsvector('simple', coalesce(name, '')), 'A')
                     || setweight(to_tsvector('simple', replace(coalesce(fqn, ''), '.', ' ')), 'C')
                     || setweight(to_tsvector('simple', coalesce(comment, '')), 'D')
                 ) STORED,
    updated_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (object_type, fqn, column_name)
);

CREATE INDEX IF NOT EXISTS explorer_search_index_tsv_idx ON explorer_search_index USING gin (tsv);
CREATE INDEX IF NOT EXISTS explorer_search_index_name_trgm_idx ON explorer_search_index USING gin (name gin_trgm_ops);

-- query_editor: saved and shared queries. Applied inside schema `console` (search_path).
CREATE TABLE IF NOT EXISTS query_editor_saved (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    owner        text NOT NULL,
    title        text NOT NULL,
    sql          text NOT NULL,
    catalog      text,
    schema_name  text,
    description  text,
    tags         text[] NOT NULL DEFAULT '{}',
    shared       boolean NOT NULL DEFAULT false,
    starred_by   text[] NOT NULL DEFAULT '{}',
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS query_editor_saved_owner_idx ON query_editor_saved (owner);
CREATE INDEX IF NOT EXISTS query_editor_saved_shared_idx ON query_editor_saved (shared) WHERE shared;
CREATE INDEX IF NOT EXISTS query_editor_saved_tags_idx ON query_editor_saved USING gin (tags);

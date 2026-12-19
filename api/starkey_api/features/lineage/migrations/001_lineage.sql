-- lineage: table/column graph store.

CREATE TABLE IF NOT EXISTS lineage_nodes (
    id                    text PRIMARY KEY,
    kind                  text NOT NULL DEFAULT 'table' CHECK (kind IN ('table', 'view', 'mv', 'job', 'external')),
    first_seen            timestamptz NOT NULL DEFAULT now(),
    last_seen             timestamptz NOT NULL DEFAULT now(),
    last_write_at         timestamptz,
    last_write_query_id   text
);

CREATE TABLE IF NOT EXISTS lineage_edges (
    src            text NOT NULL,
    dst            text NOT NULL,
    edge_type      text NOT NULL CHECK (edge_type IN ('write', 'view', 'job', 'manual')),
    first_seen     timestamptz NOT NULL DEFAULT now(),
    last_seen      timestamptz NOT NULL DEFAULT now(),
    run_count      integer NOT NULL DEFAULT 0,
    last_query_id  text,
    stale          boolean NOT NULL DEFAULT false,
    PRIMARY KEY (src, dst, edge_type)
);
CREATE INDEX IF NOT EXISTS lineage_edges_dst_idx ON lineage_edges (dst);

CREATE TABLE IF NOT EXISTS lineage_edge_runs (
    src        text NOT NULL,
    dst        text NOT NULL,
    edge_type  text NOT NULL,
    query_id   text NOT NULL,
    PRIMARY KEY (src, dst, edge_type, query_id)
);

CREATE TABLE IF NOT EXISTS lineage_column_edges (
    src_table  text NOT NULL,
    src_col    text NOT NULL,
    dst_table  text NOT NULL,
    dst_col    text NOT NULL,
    edge_type  text NOT NULL DEFAULT 'write',
    transform  text NOT NULL DEFAULT 'derived' CHECK (transform IN ('passthrough', 'cast', 'derived', 'aggregate')),
    last_seen  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (src_table, src_col, dst_table, dst_col)
);
CREATE INDEX IF NOT EXISTS lineage_column_edges_dst_idx ON lineage_column_edges (dst_table, dst_col);

CREATE TABLE IF NOT EXISTS lineage_view_errors (
    fqn    text PRIMARY KEY,
    error  text NOT NULL,
    ts     timestamptz NOT NULL DEFAULT now()
);

-- gov_tag_propagation: provenance of propagated sensitivity tags and settings.

CREATE TABLE IF NOT EXISTS gov_tag_propagation_provenance (
    fqn        text NOT NULL,
    key        text NOT NULL,
    origin_fqn text NOT NULL,
    path       text[] NOT NULL DEFAULT '{}',
    transform  text,
    PRIMARY KEY (fqn, key, origin_fqn)
);
CREATE INDEX IF NOT EXISTS gov_tag_propagation_provenance_origin ON gov_tag_propagation_provenance (origin_fqn);

CREATE TABLE IF NOT EXISTS gov_tag_propagation_settings (
    id        int PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    strict    boolean NOT NULL DEFAULT false,
    max_depth int NOT NULL DEFAULT 6 CHECK (max_depth BETWEEN 1 AND 10)
);
INSERT INTO gov_tag_propagation_settings (id) VALUES (1) ON CONFLICT DO NOTHING;

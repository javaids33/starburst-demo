-- impact_analysis: consumer (dashboard/app) registry, shared with gov_audience_flagging.

CREATE TABLE IF NOT EXISTS impact_analysis_consumers (
    id                bigserial PRIMARY KEY,
    name              text NOT NULL UNIQUE,
    kind              text NOT NULL DEFAULT 'dashboard'
                      CHECK (kind IN ('dashboard', 'app', 'notebook', 'job', 'service')),
    match_source      text,
    match_user        text,
    match_client_tag  text,
    audience_scope    text NOT NULL DEFAULT 'team' CHECK (audience_scope IN ('team', 'org', 'external')),
    audience_size     integer NOT NULL DEFAULT 0,
    owner             text,
    url               text,
    updated_at        timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE VIEW impact_analysis_consumers_v AS
SELECT id, name, kind, match_source, match_user, match_client_tag, audience_scope, audience_size, owner, url, updated_at
FROM impact_analysis_consumers;

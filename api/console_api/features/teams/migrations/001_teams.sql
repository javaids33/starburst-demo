-- teams: team registry, memberships and user/tag/source-to-team mappings (golden contract: contract.py).
-- Applied inside schema `console` (search_path). Delivery config lives ONLY in notify channels.

CREATE TABLE IF NOT EXISTS console.teams_teams (
    id                 serial PRIMARY KEY,
    name               text NOT NULL UNIQUE,
    cost_center        text,
    monthly_budget_usd numeric,
    oncall             text,
    created_at         timestamptz NOT NULL DEFAULT now()
);

INSERT INTO console.teams_teams (name) VALUES ('Unassigned') ON CONFLICT (name) DO NOTHING;

CREATE TABLE IF NOT EXISTS console.teams_members (
    team_id   integer NOT NULL REFERENCES console.teams_teams (id) ON DELETE CASCADE,
    user_name text NOT NULL,
    role      text NOT NULL DEFAULT 'viewer' CHECK (role IN ('viewer', 'editor', 'admin')),
    PRIMARY KEY (team_id, user_name)
);

CREATE INDEX IF NOT EXISTS teams_members_user_idx ON console.teams_members (user_name);

CREATE TABLE IF NOT EXISTS console.teams_mappings (
    id         serial PRIMARY KEY,
    team_id    integer NOT NULL REFERENCES console.teams_teams (id) ON DELETE CASCADE,
    match_type text NOT NULL CHECK (match_type IN (
        'user', 'user_regex', 'group', 'client_tag', 'client_info_group', 'source_prefix', 'catalog')),
    pattern    text NOT NULL,
    priority   integer NOT NULL DEFAULT 100
);

CREATE INDEX IF NOT EXISTS teams_mappings_priority_idx ON console.teams_mappings (priority, id);

CREATE OR REPLACE VIEW console.teams_user_team AS
    SELECT m.user_name, t.name AS team_name
    FROM console.teams_members m
    JOIN console.teams_teams t ON t.id = m.team_id;

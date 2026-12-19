# teams: Teams, members and user/tag-to-team mapping registry (golden contract tests)

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | notify_api, chargeback_api, gov_owner_inference, workflow_rbac, gov_audience_flagging, seed_demo_config |
| Sections | Admin |

**Wishlist asks fulfilled:** Chargeback by team or group; Alerting to the owning team; Self-service workflows

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/teams/`
- `ui/src/features/teams/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
teams_teams(id serial, name unique, cost_center, monthly_budget_usd numeric, oncall, created_at) -- delivery config lives
ONLY in notify channels (no email/webhook columns here). Seed 'Unassigned'.
teams_members(team_id, user_name, role check in ('viewer','editor','admin'), PK(team_id, user_name)).
teams_mappings(id, team_id, match_type check in ('user','user_regex','group','client_tag','client_info_group','source_prefix','catalog'), pattern, priority int).
View teams_user_team(user_name, team_name).

## Service 'teams'
resolve_team(user, groups, client_tags, source, catalog=None, client_info=None): 1 tag 'team:<name>' if team exists;
2 first mapping by priority (client_info_group matches clientInfo JSON 'group'; Trino `groups` is empty without a group provider);
3 membership; 4 'Unassigned'. members(team); team_of_user(user). Publishes bus team.changed on create/update/delete.
bundle_provider 'teams' (order 15): teams, members, mappings by name.
`features/teams/contract.py` exports GOLDEN_RESOLUTION cases; dependents (chargeback, notify) import it in their tests.

## API (/api/v1/teams)
CRUD /teams (writes admin; delete 409 when gov_tags.count_team_refs > 0); CRUD /members, /mappings; GET /resolve?user&groups&tags&source;
GET /unmapped-users?since=30d.

## UI (section Admin, path 'admin/teams')
Team list, members, mappings with suggestions from unmapped users, resolve tester.

## Acceptance
- [ ] tag beats mapping beats membership; client_info_group works; unmapped listed; GOLDEN cases pass; team.changed published.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

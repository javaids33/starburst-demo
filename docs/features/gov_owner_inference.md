# gov_owner_inference: Rule-based owner/producer inference from write events

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [gov_tags](gov_tags.md), [teams](teams.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | gov_metadata_ui |
| Sections | Governance |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/gov_owner_inference/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
gov_owner_inference_writers(fqn, user_name, writes, last_write_at, PK(fqn, user_name)) from watermark consumer 'gov_owner_inference'
(FINISHED, output_table not null). gov_owner_inference_service_accounts(user_name pk) are skipped.
## Worker
For each table without a table-level owner contact: owner suggestion = top writer over 90 days (confidence = share);
team suggestion = teams.team_of_user(user) else groups[0]; via gov_tags.add_suggestion(source='inferred') (it suppresses recently rejected values).
## API (/api/v1/gov_owner_inference)
GET /writers?fqn; CRUD /service-accounts; POST /run.
## Acceptance
- [ ] INSERT by alice -> pending owner 'alice' confidence 1.0; manual owner -> no suggestion; created-only events ignored; accept sets contact source inferred.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

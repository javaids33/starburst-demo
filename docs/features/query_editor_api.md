# query_editor_api: Query editor API: saved/shared queries and personal history

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | explorer_search |
| Sections | Query |

**Wishlist asks fulfilled:** Starburst/Galaxy-style web console

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/query_editor/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Backend for the editor (feature id `query_editor`). The UI half is task query_editor and codes against this contract.

## Data
query_editor_saved(id uuid pk default gen_random_uuid(), owner text, title text, sql text, catalog text, schema_name text,
description text, tags text[], shared bool default false, starred_by text[] default '{}', created_at, updated_at).

## API (/api/v1/query_editor)
- GET /saved?q&tag&mine -> {items:[{id, owner, title, sql, catalog, schema_name, description, tags, shared, starred, updated_at}], total}
  (own + shared; others' private never listed).
- POST /saved {title, sql, catalog?, schema_name?, description?, tags?, shared?} -> row (owner = current_user).
- GET /saved/{id} (other user's private -> 404); PUT /saved/{id}, DELETE /saved/{id} owner only (403);
  POST /saved/{id}/duplicate; POST /saved/{id}/star (toggle).
- GET /history?mine=true&q&limit=50 -> query_events rows where source='starkey-editor' and user_name=current_user
  [{query_id, state, sql, end_time, wall_s, output_rows, error_code}].

## Acceptance
- [ ] CRUD + ownership (403/404) rules; duplicate copies to caller; history returns a run within 5s of ingest.
- [ ] pytest with pg_db.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# workflow_rbac: Self-service team ownership and permissions for workflows

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [jobs_api](jobs_api.md), [dags](dags.md), [teams](teams.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** Self-service workflows; Environment promotion

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/workflow_rbac/`
- `ui/src/features/workflow_rbac/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
workflow_rbac_grants(team, catalog, schema_name, allow_write). Roles from teams_members.
## Authorization
registry authz 'workflow_rbac' check(user, action, resource): viewer view; editor edit+run; admin manage grants; settings admins bypass.
Service 'workflow_rbac'.check_writes(team, statements): sqlglot write targets outside grants rejected (soft guard; engine enforcement via OPA deferred).
POST /teams/{team}/bootstrap creates iceberg.team_<name> and grants it. bundle_provider 'workflow_rbac' (order 16) = 'permissions' in promotion bundles.
## API / UI
CRUD /grants; POST /teams/{team}/bootstrap; POST /check-writes. Admin page 'admin/workflow-permissions' (banner when auth_mode=header: identity is self-asserted).
## Acceptance
- [ ] viewer 403 on edit/run, editor ok; ungranted schema write rejected with a clear message; bootstrap creates schema; permission matrix unit tests.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

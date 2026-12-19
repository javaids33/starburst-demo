# bundle_import_api: Promotion bundle import: verify, plan (dry-run diff), secrets step, ordered apply, remote push

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [bundle_export](bundle_export.md), [environments](environments.md), [catalogs_admin_api](catalogs_admin_api.md) |
| Depended on by | bundle_tools |
| Sections | Admin |

**Wishlist asks fulfilled:** Environment promotion; Portable business logic

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/bundle_import/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
bundle_import_plans(id, bundle_sha, source_env, created_at, status, items jsonb, blob bytea); bundle_import_results(plan_id, item_id, status, sql, error, ts).
## Flow (require_admin)
POST /plans (multipart .tcbundle): verify sha256 + HMAC when CONSOLE_BUNDLE_KEY set (tamper 400, no plan). For each manifest provider in order call
bundle_provider.plan(files); missing provider -> items action conflict 'provider not installed'. Built-in schemas/ddl/comments planning compares with live
SHOW CREATE (whitespace/case normalised). Items needing secrets (catalogs, notify urls) are action 'blocked' until supplied:
POST /plans/{id}/secrets {ref: value} stores each via catalogs_admin.store_secret(ref, value) (never echoed); missing secrets block only their items.
Dry run executes zero DDL. GET /plans/{id}; POST /plans/{id}/apply {item_ids, on_conflict: skip|fail} in provider order, idempotent (IF NOT EXISTS, noop
when identical), never drops. GET /plans/{id}/results. POST /push {export_id, env}: send the bundle to the remote api /api/v1/bundle_import/plans with the env's token_env.
## Acceptance
- [ ] Export -> import into an empty schema reproduces tables/views/jobs/dags/schedules/checks/SLAs/teams/grants; re-plan after apply all noop.
- [ ] Tampered 400; dry run zero DDL (FakeTrino); missing secret blocks only that item; push to prod (profile prod) creates a plan there.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

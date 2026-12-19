# jobs_ui: Jobs UI: list, statement editor, versions and rollback, runs with statement timeline

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Self-service workflows; Visual workflow workbench

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/jobs/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
UI only (section Workflows, path 'workflows/jobs/*'), coded against the jobs_api contract (same wave).
Uses MonacoSql from components (no dependency on the query editor).

## Layout
Job list (name, team, last run state, schedule if useFeatureInstalled('schedules') via /api/v1/schedules/schedules?target_type=job&target_id=,
generated badge). Editor: one MonacoSql block per statement, add/remove/reorder, params table, session table, retries/timeout.
Version drawer with SqlDiff and Rollback. Runs list with StatusBadge; run detail with Gantt of statements, query links
(/insights/queries/:id), errors; Run now (params form).

## Acceptance
- [ ] Create, edit (new version), rollback, run, view run detail against a mocked API (vitest); typecheck/build pass.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# event_triggers: Data-driven triggers on upstream Iceberg table change

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [jobs_api](jobs_api.md), [dags](dags.md), [managed_mv_api](managed_mv_api.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Coordinated MV refresh; Ordered dependencies (a DAG) for SQL jobs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/event_triggers/`
- `ui/src/features/event_triggers/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
event_triggers_triggers(id, target_type ('job'|'dag'|'mv'), target_id, watch_fqn, debounce_s default 60, last_snapshot_id, pending_since, enabled).
## Detection
1 Watermark consumer 'event_triggers': output_table = watch_fqn; ignore events whose client_tags contain the target's stable tag
('job:<id>' / 'dag:<id>' / 'mv:<id>') -- loop protection. 2 Every 30s poll max(snapshot_id) of the watched $snapshots (writes outside Trino).
After debounce call registry schedule_target[target_type](ctx, target_id, {snapshot_id}, 'data'); last_snapshot_id persisted.
## API / UI
CRUD /triggers; page 'workflows/triggers'.
## Acceptance
- [ ] 5 rapid inserts -> 1 run; a target writing the watched table does not retrigger; non-Trino snapshot detected by polling; restart does not double-trigger.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

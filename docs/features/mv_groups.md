# mv_groups: Coordinated MV refresh: auto-derived MV chains with hold-until-fresh

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | [managed_mv_api](managed_mv_api.md), [dags](dags.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Coordinated MV refresh

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/mv_groups/`
- `ui/src/features/mv_groups/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
mv_groups_groups(id, name unique, target_mv_id, hold_until_fresh bool, dag_id, defs_fingerprint, updated_at).
## Logic
Upstream MV closure of the target from managed_mv_defs.depends_on (entries that are managed MVs). dags.create_or_replace_generated(name 'mvg_<name>',
nodes = each MV's generated job, edges = dependencies; target node hold_until_fresh). Every 60s compare max(managed_mv_defs.updated_at) / closure
fingerprint and regenerate on change. POST /groups/{id}/refresh runs the DAG with only_nodes = target + stale ancestors (managed_mv.staleness);
fresh nodes 'skipped: fresh'. Target holds with 'held: upstream mv_x failed at <ts>: <error>'.
## API (/api/v1/mv_groups)
CRUD /groups; GET /groups/{id}/plan -> {order, skipped:[{mv, reason}]}; POST /groups/{id}/refresh; scheduling via schedules target 'dag'.
## UI
registerFeaturePanel('mv.detail') (rendered by managed_mv_ui): upstream tree, status icons, hold reason; page 'workflows/mv-groups'.
## Acceptance
- [ ] Four source MVs refresh in parallel before the fifth; one failing holds the fifth with reason while others refresh; plan omits fresh with reason; changed definition regenerates edges.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

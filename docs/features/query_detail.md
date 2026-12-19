# query_detail: Query detail page: timing, plan, stages and operators, tables, lineage, failure, similar runs

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | none |
| Sections | Insights |

**Wishlist asks fulfilled:** Built-in dashboards; Anomaly detection on query runtime; Starburst/Galaxy-style web console

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/query_detail/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
UI only, path 'insights/queries/:id' (parent 'query_history', hidden in nav). Data from GET /api/v1/query_events/{id}
(includes plans) and /api/v1/query_history/similar/{id}.

## Layout
Header: state, user, source, tags, user agent, env, 'Open in Trino UI' (public_trino_url + '/ui/query.html?' + id,
available while Trino retains the query), 'Open in editor'.
Tabs: Overview (timing bar queued/analysis/planning/execution; bytes, rows, memory, spill); Plan (text);
**Stages & operators** (tree from json_plan; table + bar per operator from operator_summaries: operatorType, planNodeId,
wall, cpu, input/output rows, blocked); Tables (io_inputs with snapshotId, output_table + source); Lineage (column_lineage);
Failure; Similar runs (sparkline); Raw (JsonViewer). Panels: getFeaturePanels('query.detail') (cost_model, anomalies).

## Acceptance
- [ ] INSERT..SELECT detail shows lineage; failed query shows Failure tab; operator table renders from a fixture.
- [ ] Missing plans (store_plans off) show an EmptyState, not an error.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# lineage: Lineage graph store: table/column edges from events and view definitions

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | managed_mv_api, lineage_ui, gov_tag_propagation, impact_analysis, gov_sensitive_reads, marquez_lineage, subscriptions, dag_edge_inference |
| Sections | Observability |

**Wishlist asks fulfilled:** Visual dependency map; Impact analysis on failure; Subscribe to upstream failures; Track sensitive data after it is read

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/lineage/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (single shared store; producer contract)
lineage_nodes(id text pk (fqn), kind ('table'|'view'|'mv'|'job'|'external'), first_seen, last_seen, last_write_at, last_write_query_id).
lineage_edges(src, dst, edge_type ('write'|'view'|'job'|'manual'), first_seen, last_seen, run_count int, last_query_id, stale bool, PK(src, dst, edge_type)).
lineage_edge_runs(src, dst, edge_type, query_id, PK(all)) -- run_count = count of rows (idempotent under any replay order).
lineage_column_edges(src_table, src_col, dst_table, dst_col, edge_type, transform ('passthrough'|'cast'|'derived'|'aggregate'), last_seen, PK(src_table, src_col, dst_table, dst_col)).
lineage_view_errors(fqn, error, ts).

## Ingest
Watermark consumer 'lineage' (internal excluded, so crawls of t$snapshots never create nodes) + bus fast path.
FINISHED with output_table: edges input_tables -> output (insert edge_runs on conflict do nothing); column edges from
io_output.columns[].sourceColumns. SELECTs bump last_seen on read nodes only.
View worker every 10 min and POST /rescan: information_schema.views per catalog (verified populated on Iceberg REST),
parse view_definition with sqlglot (trino), qualify with the view's catalog/schema, write view + column edges
(bare column passthrough, CAST cast, aggregate aggregate, else derived). Parse failure -> lineage_view_errors. Edges unseen 30 days -> stale.
Run parsing in asyncio.to_thread.

## Service 'lineage'
upstream/downstream(fqn, depth=5) -> [{fqn, kind, distance, path}] (recursive CTE, cycle-safe, depth <= 10);
graph(root, direction, depth, columns=False); column_upstream(fqn_col); column_downstream(fqn_col).

## API (/api/v1/lineage)
GET /graph?root&direction=up|down|both&depth=3&columns=false -> {nodes:[{id, kind, last_write_at}], edges:[{src, dst, edge_type, run_count, last_query_id, stale}], truncated} (cap 500 nodes);
GET /node/{fqn}; GET /columns?fqn; POST /rescan; POST /edges (manual), DELETE /edges.

## Acceptance
- [ ] CTAS iceberg.scratch_lineage.x from iceberg.demo.t -> edge + column edges; t -> v1 -> v2 after rescan; seeded stg > marts > kpi graph.
- [ ] depth=1 down only children; cycles terminate; replays in any order never double count.
- [ ] Unit tests: completed_insert fixture, 5 view SQL samples (CTE, join, alias, aggregate, nested).

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

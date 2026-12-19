# cost_model: Query cost model with pricing config, compute dimensions and top spenders

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | chargeback_api, cost_alerts |
| Sections | Insights |

**Wishlist asks fulfilled:** Cost by query and by compute

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/cost_model/`
- `ui/src/features/cost_model/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
cost_model_pricing(id, effective_from timestamptz, model check in ('vcpu_hour','node_hour'), vcpu_hour_usd 0.04,
node_hour_usd 0.40, vcpus_per_node 8, mem_gb_hour_usd 0.005, scan_tb_usd 5.0, cluster_nodes 1, currency 'USD'); seed one row.
cost_model_query(query_id pk, end_time, user_name, source, fingerprint, catalogs text[], resource_group, cost_cpu_usd,
cost_mem_usd, cost_scan_usd, cost_total_usd, pricing_id, computed_at).
View cost_model_query_v (same columns). Service 'cost_model': cost_for(query_id).

## Formulas (pricing effective at end_time)
cpu = cpu_s/3600*vcpu_hour_usd; mem = cumulative_memory/(1024^3*3600)*mem_gb_hour_usd (null -> peak_user_memory_bytes*wall_s);
scan = physical_input_bytes/1e12*scan_tb_usd; node_hour model: total = wall_s/3600*node_hour_usd*max(0.05, min(1, cpu_s/(wall_s*vcpus_per_node))) + scan.
Cluster cost for a window = cluster_nodes*node_hour_usd*hours; unallocated = max(0, cluster - allocated).

## Worker
Watermark consumer 'cost_model' every 30s (internal excluded; internal spend reported separately via GET /internal).

## API (/api/v1/cost_model)
GET/PUT /pricing (PUT admin, inserts a new effective row; negatives 422); GET /queries/top?by=cost|cpu|wall|scan&since&user&limit;
GET /summary?since&group_by=user|day|fingerprint|source|catalog|resource_group|workload_type -> {rows, allocated, cluster_cost, unallocated}
(workload_type joins workload_classifier_v when present; catalog = first of catalogs); POST /recompute?since (admin, idempotent).

## UI (section Insights, path 'insights/cost')
Tiles total/allocated/unallocated (prominent)/avg; daily trend; top queries with expandable SQL; 'by compute' tab (catalog,
resource group); pricing drawer; note that this is an allocation model. registerFeaturePanel('query.detail') cost card.

## Acceptance
- [ ] cpu_s=3600 at 0.04 -> 0.04; effective_from respected; by user and by day sum equal; unallocated >= 0; recompute idempotent.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

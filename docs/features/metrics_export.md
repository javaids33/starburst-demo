# metrics_export: Prometheus metrics exporter and optional Grafana stack

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 2 |
| Low-hanging fruit | no |
| Depends on | [cluster_overview](cluster_overview.md), [infra_ops](infra_ops.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Built-in dashboards

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/metrics_export/`
- `deploy/services/observability.yaml`
- `deploy/observability/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

Trino /metrics is 401 and /v1/metrics 404, so Trino Console exports its own. GET /api/v1/metrics_export/prometheus (text format):
console_trino_queries{state}, console_trino_active_nodes, console_trino_heap_used_bytes, console_query_events_total{state},
console_query_wall_seconds{quantile="0.95"}, console_query_failure_ratio, console_incidents_open (when incidents installed).
Sources: latest cluster_overview_samples and query_events over 5 min. Profile 'obs' (deploy/services/observability.yaml, paths relative to deploy/):
Prometheus scraping api every 15s, Grafana with provisioned datasource + dashboard JSON.
## Acceptance
- [ ] Valid exposition with >= 6 metrics; Prometheus target UP; dashboard shows data; profile off by default.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## Findings / implementation notes (metrics_export)

- Endpoint: `GET /api/v1/metrics_export/prometheus`, text format 0.0.4, reads only (no migrations, no workers). Reads cluster_overview through its registry service `latest_sample()` and query_events with `NOT internal` over a 5 minute window; incidents through the `incidents_open` view when it exists (`to_regclass`). Declared as `optional` (not `requires`) on cluster_overview and incidents so the exporter degrades instead of failing.
- `console_trino_up` is 1 only when the latest cluster sample is fresh (under 120s) and `up` is true; the spec's listed names are all emitted.
- `console_query_wall_seconds` is a summary (quantile 0.95 plus `_sum` and `_count`), so the `quantile` label is valid exposition. `console_query_events_total` keeps its frozen name but is a windowed gauge; promtool flags the `_total` suffix on a non-counter (the only remaining `promtool check metrics` warning).
- Output carries aggregates only: no SQL text, users or ids.
- Profile `obs` lives in `deploy/services/observability.yaml` (Prometheus 9090, Grafana 3100 to avoid the UI on 3000), config in `deploy/observability/`. Prometheus config passes `promtool check config`.

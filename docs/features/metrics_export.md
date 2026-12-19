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

- `api/starkey_api/features/metrics_export/`
- `deploy/services/observability.yaml`
- `deploy/observability/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

Trino /metrics is 401 and /v1/metrics 404, so Starkey exports its own. GET /api/v1/metrics_export/prometheus (text format):
starkey_trino_queries{state}, starkey_trino_active_nodes, starkey_trino_heap_used_bytes, starkey_query_events_total{state},
starkey_query_wall_seconds{quantile="0.95"}, starkey_query_failure_ratio, starkey_incidents_open (when incidents installed).
Sources: latest cluster_overview_samples and query_events over 5 min. Profile 'obs' (deploy/services/observability.yaml, paths relative to deploy/):
Prometheus scraping api every 15s, Grafana with provisioned datasource + dashboard JSON.
## Acceptance
- [ ] Valid exposition with >= 6 metrics; Prometheus target UP; dashboard shows data; profile off by default.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

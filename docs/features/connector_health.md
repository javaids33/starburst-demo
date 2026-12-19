# connector_health: Per-catalog probes and error-rate monitor

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 3 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | catalog_rollout_api |
| Sections | Observability |

**Wishlist asks fulfilled:** Live config rollout with automatic rollback

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/connector_health/`
- `ui/src/features/connector_health/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
connector_health_probes(catalog, ts, ok, latency_ms, error); connector_health_stats(catalog, bucket_start, queries, failures_external, failures_user,
p95_wall_s, PK(catalog, bucket_start)) per-minute rollup (watermark consumer 'connector_health'; catalogs from query_events.catalogs; internal excluded;
USER_ERROR separate from EXTERNAL/INTERNAL_ERROR). connector_health_optout(catalog pk). Retention 7 days.
## Worker (30s)
Probe SELECT 1 FROM <cat>.information_schema.schemata LIMIT 1 per catalog except system/jmx/opt-out (10s timeout, starkey-internal).
Service 'connector_health': error_rate(catalog, since, until) -> {queries, external_failures, rate, p95_wall_s}; probe(catalog).
## API / UI
GET /catalogs; GET /catalogs/{name}/series?minutes. UI section Observability 'observability/connectors': card grid + sparklines.
## Acceptance
- [ ] Probe rows per catalog; broken catalog ok=false with error; rollup separates USER_ERROR (fixture); per-minute series.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

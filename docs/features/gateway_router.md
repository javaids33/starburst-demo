# gateway_router: Optional trino-gateway workload router (dashboards/prod vs adhoc) across dev and prod clusters

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | M / 2 |
| Low-hanging fruit | no |
| Depends on | [prod_env](prod_env.md), [workload_classifier](workload_classifier.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** RustLake prototype ideas (DAG scheduler, dbt-style transforms, query history, workload-type SQL router)

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `deploy/services/gateway.yaml`
- `deploy/gateway/`
- `api/starkey_api/features/gateway_router/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

Profile 'gateway' (requires profile prod): trinodb/trino-gateway (pinned) on host 8090 with its Postgres schema, backends trino (adhoc) and trino-prod
(dashboards/prod), routing rules generated from workload_classifier rules (source prefixes -> routing group). Feature `gateway_router`:
GET /status (backends, routing rules), POST /sync-rules (admin) regenerates the rules file from workload_classifier_rules.
## Acceptance
- [ ] With profiles prod+gateway, a superset-source query via :8090 runs on trino-prod (query_events env prod) and a trino-cli query on dev; profile off = unchanged.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

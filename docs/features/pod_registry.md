# pod_registry: Embedded data pod registry and heartbeats

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | pod_reporter, pod_freshness, pod_policy_api, pod_fleet_ui, pod_parity_check, pod_audit_ingest |
| Sections | Data |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/pod_registry/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
pod_registry_pods(pod_id uuid pk, tenant, name, version, endpoint, owner, token_sha256, heartbeat_interval_s default 15, registered_at, last_heartbeat, status).
pod_registry_tables(pod_id, schema_name, table_name, alias, row_filter, policy_version, served_snapshot_id bigint, loaded_rows bigint, loaded_at, PK(pod_id, schema_name, table_name)).
View pod_registry_v (status online; stale after 3x interval; offline after 5 min). Service 'pod_registry': list_tables().
## API (/api/v1/pod_registry) -- heartbeat contract used by pod_reporter
POST /register {tenant, name, version, endpoint, heartbeat_interval_s} -> {pod_id, token} (random; stored sha256);
POST /{pod_id}/heartbeat (Bearer token) {tables:[{schema, table, alias, row_filter, policy_version, served_snapshot_id, loaded_rows, loaded_at}], swap_count, error};
GET /; GET /{pod_id}; DELETE /{pod_id} (admin).
## Acceptance
- [ ] register -> online; wrong/missing token 401; heartbeat upserts tables; status transitions with frozen clock.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

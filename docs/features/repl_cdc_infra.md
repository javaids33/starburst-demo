# repl_cdc_infra: CDC infrastructure: Redpanda + Kafka Connect/Debezium profile and Trino kafka mounts

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [source_dbs](source_dbs.md), [catalogs_admin_api](catalogs_admin_api.md), [infra_ops](infra_ops.md) |
| Depended on by | repl_cdc |
| Sections | platform |

**Wishlist asks fulfilled:** Managed, incremental replication from other warehouses into Iceberg

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `deploy/services/cdc.yaml`
- `deploy/cdc/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

Profile 'cdc' (paths relative to deploy/): Redpanda (pinned) + Kafka Connect with the Debezium Postgres connector; src-postgres already runs wal_level=logical.
Mount deploy/cdc/topics/ into the Trino container at the kafka table-description dir (property name per docs/trino-verified.md) via a trino service
override in cdc.yaml; document the Trino restart. Provide deploy/cdc/connector-template.json and a script that registers a connector via the Connect REST API.
## Acceptance
- [ ] Profile on: a change in src-postgres appears in the Debezium topic; a test kafka catalog (CREATE CATALOG via catalogs_admin) can SELECT the topic; profile off unchanged.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

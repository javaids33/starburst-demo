# catalogs_admin_api: Dynamic catalog management: versioned definitions, secrets, drop+create with rollback, reconcile

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | bundle_export, repl_jobs, tuning_advisor, catalog_rollout_api, bundle_import_api, repl_cdc_infra |
| Sections | Admin |

**Wishlist asks fulfilled:** Live config rollout with automatic rollback; Environment promotion; Managed, incremental replication from other warehouses into Iceberg

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/catalogs_admin/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Facts (Trino 484)
No ALTER CATALOG SET PROPERTIES / CREATE OR REPLACE CATALOG / SHOW CREATE CATALOG: an edit is DROP + CREATE (brief outage).
${ENV:X} fails unless X is set in the Trino container, and Trino Console cannot change a running container's env.

## Secrets policy (FROZEN)
Trino Console-managed catalogs are created with LITERAL values; secrets are decrypted at apply time. The dynamic catalog store
(trino-catalog volume) therefore holds plaintext credentials -- documented in the UI and docs. ${ENV:} values are only kept for
pre-existing static catalogs. Bundles never carry secrets: export emits {"$secret_ref": "catalogs.<name>.<key>"} and lists
them; bundle_import asks the operator for values and stores them with service store_secret(ref, value).

## Data (producer contract)
catalogs_admin_catalogs(name pk, connector, current_version, managed bool, desired_state ('active'|'disabled'), created_at).
catalogs_admin_versions(name, version, properties jsonb (secret values as {"$secret": id}), created_by, created_at, note, PK(name, version)).
catalogs_admin_secrets(id, ref text unique null, ciphertext) Fernet(secret_key). catalogs_admin_history(id, name, action, version, outcome ('ok'|'failed'|'rolled_back'), error, actor, ts).

## Service 'catalogs_admin'
apply_version(name, version) (DROP IF EXISTS + CREATE CATALOG name USING connector WITH ("k" = 'v'), values via sql_literal);
create(name, connector, props, actor); update(name, props, actor) -> new version, failed create re-applies previous version and records
rolled_back; disable(name); get_definition(name, redacted=True); store_secret(ref, value). Publish catalog.changed.
bundle_provider 'catalogs' (order 10).

## Validation
Name ^[a-z][a-z0-9_]*$; system, jmx and unmanaged catalogs read-only (400). Keys matching password|secret|token|key must be
stored as secrets; never returned (****).

## API (/api/v1/catalogs_admin; all writes require_admin)
GET /connectors (templates: postgresql, mysql, mariadb, sqlserver, oracle, iceberg (rest), delta_lake, hive, tpch, tpcds, memory, faker,
duckdb, mongodb, kafka, elasticsearch, clickhouse, snowflake, bigquery, prometheus; fields {key, label, type, secret, required, default});
GET /catalogs (system.metadata.catalogs merged with definitions -> managed, drift unmanaged|missing|in_sync); POST /catalogs; PUT /catalogs/{name};
POST /catalogs/{name}/test (SHOW SCHEMAS + latency); POST /catalogs/{name}/disable|enable; GET /catalogs/{name}/versions;
POST /catalogs/{name}/rollback/{v}; DELETE /catalogs/{name}?confirm=name; GET /catalogs/{name}/history; POST /adopt/{name} (mark existing static catalog managed with supplied props).
Reconcile worker 60s: flag drift, re-create missing catalogs whose desired_state is active.

## Acceptance
- [ ] Create tpch catalog demo_tpch -> in SHOW CATALOGS; bad postgres URL edit rolls back, catalog still queryable, history rolled_back.
- [ ] Secret canary never in GET responses, history or logs; out-of-band DROP re-created by reconcile; o'brien escaping unit-tested; non-admin 403.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

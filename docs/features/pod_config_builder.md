# pod_config_builder: Pod tenant config builder wizard (YAML, compose, Helm values)

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 3 |
| Low-hanging fruit | yes |
| Depends on | [catalog_explorer_api](catalog_explorer_api.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/pod_config_builder/`
- `ui/src/features/pod_config_builder/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/pod_config_builder)
POST /generate {tenant, tables:[{schema, table, alias, columns?, filter?}], refresh_seconds, format: yaml|compose|helm} -> {output, size_estimate_bytes, warnings}.
Validate against information_schema.columns (422 naming the offender); size from sum(file_size_in_bytes) of t$files; warn above CONSOLE_POD_MEMORY_BUDGET (2GB).
YAML keys exactly as sidecar/examples/iceberg-sidecar/config/team-alpha.yaml (read it first) + catalog uri / s3 endpoint from settings + console.api_url.
Table pod_config_builder_configs(id, tenant, yaml, created_by, created_at); GET/POST /configs.
## UI (section Data, path 'data/pods/new', parent 'pod_fleet_ui' -- shell treats a missing parent as top-level)
Tenant, FqnPicker tables, column checkboxes, filter, size estimate, copyable output tabs.
## Acceptance
- [ ] YAML for iceberg.demo.t passes yaml.safe_load with the team-alpha keys; unknown column 422; over-budget warning.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

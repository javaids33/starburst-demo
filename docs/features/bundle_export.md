# bundle_export: Promotion bundle export (catalogs, schemas, DDL, comments, providers) with signing

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [catalogs_admin_api](catalogs_admin_api.md), [environments](environments.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | bundle_import_api, bundle_import_ui, bundle_tools |
| Sections | Admin |

**Wishlist asks fulfilled:** Environment promotion; Portable business logic

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/bundle_export/`
- `ui/src/features/bundle_export/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Format (producer contract for bundle_import and bundle_tools)
.skbundle zip: manifest.json {format_version: 1, source_env, created_at, trino_version, selection, providers:[{id, order}],
files:[{path, sha256, size}], required_secrets:[ref], signature (hmac-sha256 hex over the canonical manifest without signature, or null)} + files under '<provider>/'.
Deterministic (sorted paths, LF, sorted-key JSON indent 2). Key env STARKEY_BUNDLE_KEY.
## Built-in providers (registered here)
'schemas' (20) CREATE SCHEMA IF NOT EXISTS; 'ddl' (30) ddl/<c>/<s>/<obj>.sql from SHOW CREATE TABLE/VIEW, location stripped, excluding
objects in managed_mv.managed_fqns() and stripping comment tails; never data; 'comments' (35) COMMENT ON from table_comments/columns with
core.comments.strip_tail. Other providers self-register (catalogs, teams, workflow_rbac, jobs, managed_mv, dags, schedules, business_logic,
quality_checks, freshness_sla, gov_tags_export, notify) per core/bundles.py rules. format.py: build, read, verify(zip, key) -> errors;
service 'bundle_export': verify. bundle_export_history(id, created_at, selection, sha256, size, signed, actor, blob bytea).
## API (/api/v1/bundle_export; require_admin)
POST /exports {catalogs[], schemas[], providers[]} -> {id, files[], required_secrets}; GET /exports; GET /exports/{id}/download; GET /providers.
## UI (section Admin, path 'admin/promotion', tab Export; bundle_import adds tabs via parent)
Checklist of catalogs/schemas/providers, file preview, required secrets list, Download.
## Acceptance
- [ ] Export iceberg.demo: manifest sha256 match; t DDL re-executes in an empty schema (integration); secret canary absent; signature verifies, tamper detected.
- [ ] Dummy provider included; two exports of an unchanged env byte-identical except created_at; managed MV physical tables absent from ddl/.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

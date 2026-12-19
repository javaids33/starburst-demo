# pod_policy_api: Pod policy compiler API: row filters and column masks compiled to load queries

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | [pod_registry](pod_registry.md), [gov_tags](gov_tags.md) |
| Depended on by | pod_policy_sidecar |
| Sections | Data, Governance |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/pod_policy_compiler/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data / API (feature id pod_policy_compiler)
pod_policy_compiler_policies(id, tenant, schema_name, table_name, row_filter_sql, deny_columns text[], mask_columns jsonb {col: expr}, default_deny_pii bool, updated_at).
CRUD /policies (admin); POST /compile {tenant} -> {policy_version (sha256 of normalized policies), tables:[{schema, table, select_sql:
SELECT <allowed cols, mask exprs AS col> FROM iceberg.s.t WHERE <filter>}]}.
Validation (sqlglot trino): comparisons, AND/OR/NOT, IN, BETWEEN, IS NULL, literals, allowlisted functions (sha256, to_hex, to_utf8, regexp_replace,
substr, concat, lower, upper, coalesce); subqueries/DDL/other functions 422; then EXPLAIN dry-run. default_deny_pii adds gov_tags pii columns to deny.
The sidecar half is pod_policy_sidecar (wave 4).
## Acceptance
- [ ] filter + masked column -> masked values and excluded rows in the Trino dry-run; subquery/disallowed function 422; policy change changes policy_version.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

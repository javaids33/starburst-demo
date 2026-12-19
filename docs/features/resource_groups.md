# resource_groups: Resource groups manager (DB-backed) with UI, as the tuning target for queueing

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [cluster_overview](cluster_overview.md), [infra_ops](infra_ops.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** Config tuning suggestions; Starburst/Galaxy-style web console

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/resource_groups/`
- `ui/src/features/resource_groups/`
- `deploy/services/resource-groups.yaml`
- `deploy/trino/resource-groups/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Starburst-console parity for workload management; gives tuning_advisor R1 and anomaly 'queueing' a concrete fix.
## Service file (profile 'rg')
Mount deploy/trino/resource-groups/resource-groups.properties at /etc/trino/resource-groups.properties
(resource-groups.configuration-manager=db, resource-groups.config-db-url=jdbc:postgresql://postgres:5432/console?currentSchema=trino_rg,
user/password for a dedicated role). Verify property names against docs/trino-verified.md. Requires a Trino restart (integrator).
## Feature
Migration creates schema trino_rg + role. Trino's DB manager owns its tables (resource_groups_global_properties, resource_groups, selectors,
exact_match_source_selectors); the API edits them. GET/PUT /groups (tree: name, soft_memory_limit, hard_concurrency_limit, max_queued,
scheduling_policy, jmx_export), CRUD /selectors (user_regex, source_regex, client_tags, query_type, priority), GET /status (system.runtime.queries
grouped by resource_group_id). Seed groups: adhoc, dashboards, workflows, prod. All writes require_admin.
## UI (section Admin, path 'admin/resource-groups')
Group tree editor, selector list with test box (match a source/user/tags), live per-group running/queued.
## Acceptance
- [ ] With profile rg, a trino-cli query lands in group adhoc and a superset-source query in dashboards (system.runtime.queries); limit change applies within the refresh interval.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

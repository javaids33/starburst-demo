# gov_sensitive_reads: Sensitive column read tracking and access report

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [gov_tags](gov_tags.md), [lineage](lineage.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | gov_audience_flagging |
| Sections | Governance |

**Wishlist asks fulfilled:** Track sensitive data after it is read

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/gov_sensitive_reads/`
- `ui/src/features/gov_sensitive_reads/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
gov_sensitive_reads_reads(id, query_id, ts, user_name, principal, source, user_agent, client_tags text[], client_info, tool, fqn, column_name, sensitivity,
rows_read bigint, rows_approx bool, query_type, state, unique(query_id, fqn, column_name)).
gov_sensitive_reads_client_rules(id, field ('source'|'user_agent'|'client_tag'), pattern, tool_name) seeds trino-cli, dbt, superset, tableau, jdbc, python-client, jupyter.
View gov_sensitive_reads_v.
## Worker
Watermark consumer 'gov_sensitive_reads' batches of 200 (FINISHED; FAILED when setting on; internal excluded). Intersect io_inputs[].columns
with gov_tags_sensitive_columns (table tag = all columns); view columns resolved to base columns via lineage.column_upstream.
rows_read = input physicalInputRows, else statistics physical_input_rows for a single input (rows_approx), else null. Tool from client rules.
POST /backfill?fqn&days (also on bus tag.changed) rescans history.
## API (/api/v1/gov_sensitive_reads)
GET /summary?from&to&group_by=user|tool|column|day; GET /reads (paged filters); CRUD /client-rules.
## UI (section Governance, path 'governance/sensitive-reads')
Filters, reads/day stacked by tool, top users by rows, tabs by column/user/tool, CSV; audience flag badges when gov_audience_flagging installed.
Banner 'identity is self-asserted (header mode)' when settings/public auth_mode == header.
## Acceptance
- [ ] pii column read -> one row per column with user/tool; untagged reads nothing; idempotent; backfill finds history; group_by=tool uses rules.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

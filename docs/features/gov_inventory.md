# gov_inventory: Catalog object inventory sync for governance

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [gov_tags](gov_tags.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | gov_metadata_ui, gov_ai_fill, gov_coverage, gov_comment_sync |
| Sections | Governance |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/gov_inventory/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
gov_inventory_objects(fqn pk, level ('catalog'|'schema'|'table'|'view'|'column'), catalog, schema_name, table_name, column_name, data_type, trino_comment, last_seen_at, dropped bool).
View gov_inventory_untagged: objects with no gov_tags_tags and no gov_tags_contacts row for the fqn.
## Worker
Every 5 min and POST /refresh: crawl every catalog except system, jmx (information_schema.tables/columns + system.metadata.table_comments, source console-internal).
One catalog per transaction; failures logged and skipped; unseen -> dropped=true.
## API (/api/v1/gov_inventory)
GET /objects?level&catalog&q&untagged&limit&offset; POST /refresh.
## Acceptance
- [ ] iceberg.demo.t and columns with types; dropped flagged; failing catalog does not abort others; untagged filter.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

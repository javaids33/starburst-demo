# gov_comment_sync: Mirror governance tags into Trino COMMENTs and import existing ones

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [gov_tags](gov_tags.md), [gov_inventory](gov_inventory.md) |
| Depended on by | none |
| Sections | Governance |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps; "Last refreshed" on every MV and table

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/gov_comment_sync/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
gov_comment_sync_settings(fqn pk, enabled) + global default off.
## Export
bus tag.changed, debounced 30s per fqn: core.comments.merge_tail(existing, {owner, team, sensitivity, ...}) and COMMENT ON TABLE/VIEW/COLUMN only when
the text changes (shares the single tail format with managed_mv/freshness keys, never clobbers them). Schemas/catalogs cannot be commented on REST: skipped, documented.
## Import
Parse tails from system.metadata.table_comments and information_schema.columns; gov_tags.set_tag(source='imported') unless manual exists.
## API
GET/PUT /settings; POST /sync; GET /drift.
## Acceptance
- [ ] Enable on iceberg.demo.t + set owner -> tail in table_comments; human text and existing mv/last_refreshed keys preserved; external tail imported; no-op rerun issues no COMMENT.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

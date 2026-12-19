# gov_metadata_import: Bulk import/export of tags and contacts (YAML/CSV, data-product YAML) + bundle provider

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [gov_tags](gov_tags.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Governance |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps; Environment promotion

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/gov_metadata_import/`
- `ui/src/features/gov_metadata_import/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/gov_metadata_import)
POST /import (multipart yaml|csv; dry_run; overwrite=false): rows {fqn, owner, team, oncall, support_channel, tags{}} plus a data-product
YAML adapter (name, owner, team, tables[]). Writes via gov_tags.set_tag/contacts with source imported; manual skipped unless overwrite.
Report {created, updated, skipped, errors:[{line, message}]}; a bad row never aborts. GET /export?format=yaml|csv.
bundle_provider 'gov_tags_export' (order 70) so tags travel in promotion bundles.
## UI
Upload dialog with dry-run preview at 'governance/import'.
## Acceptance
- [ ] Dry run writes nothing; manual owner skipped; round trip identical; malformed row reported.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

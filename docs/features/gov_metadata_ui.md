# gov_metadata_ui: Governance metadata console: browse objects, edit tags/contacts, review suggestions

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [gov_tags](gov_tags.md), [gov_inventory](gov_inventory.md), [gov_owner_inference](gov_owner_inference.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Governance |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/gov_metadata_ui/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only, section Governance, path 'governance/metadata'. Left: lazy tree from /api/v1/gov_inventory/objects (search, untagged-only).
Right tabs: Tags (chips, add/remove, key autocomplete from /gov_tags/tags), Contacts (4 fields with inherited-from badge + override),
History, Suggestions (accept/reject via gov_tags; source + confidence). Page 'governance/suggestions' (parent this) with bulk accept.
support_channel renders as a link when http(s).
## Acceptance
- [ ] Owner edit on a table shows inheritance on its columns; untagged filter; bulk accept; vitest mocked API; typecheck/build.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

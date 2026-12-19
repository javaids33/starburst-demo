# gov_tag_propagation: Sensitivity tag propagation through column lineage

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [lineage](lineage.md), [gov_tags](gov_tags.md) |
| Depended on by | none |
| Sections | Governance |

**Wishlist asks fulfilled:** Track sensitive data after it is read

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/gov_tag_propagation/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
gov_tag_propagation_provenance(fqn, key, origin_fqn, path text[], transform, PK(fqn, key, origin_fqn)); gov_tag_propagation_settings(strict bool, max_depth 6).
## Worker (10 min + bus tag.changed)
BFS from columns whose sensitivity source is manual|ai|imported along lineage_column_edges downstream (depth 6, cycle-safe).
passthrough/cast -> gov_tags.set_tag(source='propagated') + provenance; aggregate/derived -> suggestion source 'derived-review'.
Removing an origin removes propagated tags without another origin. Manual never overwritten.
## API (/api/v1/gov_tag_propagation)
GET /provenance?fqn; POST /run; GET/PUT /settings.
## Acceptance
- [ ] t.name pii -> view.n propagated with provenance; aggregate -> suggestion; origin removal removes; cycles terminate.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

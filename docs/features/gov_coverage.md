# gov_coverage: Metadata coverage scorecard

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [gov_inventory](gov_inventory.md), [gov_tags](gov_tags.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Governance |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/gov_coverage/`
- `ui/src/features/gov_coverage/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

GET /summary: per catalog/schema % of tables with owner, team, oncall, support_channel, description, sensitivity decision (effective, with inheritance)
from gov_inventory_objects, gov_tags_tags, gov_tags_contacts. GET /gaps?missing=owner&schema. POST /gaps/fill {fqns}: calls gov_owner_inference /run and
gov_ai_fill /generate when useFeatureInstalled-equivalent (/api/v1/features) says installed; else reports 'not installed'.
UI 'governance/coverage': bar chart per schema, gap table, bulk actions.
## Acceptance
- [ ] Summary matches a seeded fixture; filter works; graceful when fill features absent.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

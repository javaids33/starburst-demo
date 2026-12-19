# reliability_ui: Reliability console: SLAs, checks, usage-ranked focus list, health leaderboard, products

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | L / 4 |
| Low-hanging fruit | no |
| Depends on | [freshness_sla](freshness_sla.md), [quality_checks](quality_checks.md), [usage](usage.md), [health_score](health_score.md), [impact_analysis](impact_analysis.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Freshness SLAs; Focus quality where usage is highest; Health score per table / data product; Impact analysis on failure

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/reliability_ui/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only, section Observability, path 'reliability/*' (no other module uses the reliability/ prefix; profile_to_check lives at 'checks/from-query').
Tabs: Overview (health leaderboard worst-first, open incidents, SLA breaches today, coverage gaps); SLAs (table + drawer: kind, deadline, tz, max_age);
Checks (by table, template forms per kind + MonacoSql custom, Run now, history sparkline); Usage focus (/usage/tables/top joined client-side with SLA/check
presence badges + 'Add check'/'Add SLA' prefilled with the fqn); Data products (CRUD /usage/products, members, score breakdown).
Table detail /reliability/table/:fqn: score gauge + breakdown, SLA status, checks, breaches, impact list (/impact_analysis/{fqn}) with Subscribe when installed.
Every tab handles loading/empty/error and hides when useFeatureInstalled is false.
## Acceptance
- [ ] Each tab renders from its API; creating SLA and check persists; Add check prefills; breakdown matches API; typecheck/build.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

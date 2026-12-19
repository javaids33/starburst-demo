# health_score: Health score per table and data product

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [freshness_sla](freshness_sla.md), [quality_checks](quality_checks.md), [usage](usage.md), [incidents](incidents.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | reliability_ui |
| Sections | Observability |

**Wishlist asks fulfilled:** Health score per table / data product

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/health_score/`
- `ui/src/features/health_score/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
health_score_snapshots(fqn, computed_at, score, freshness_score, quality_score, reliability_score, usage_weight, flags text[], details jsonb, PK(fqn, computed_at)) 90d;
health_score_settings(weights {freshness 0.4, quality 0.4, reliability 0.2}); view health_score_latest. Service 'health_score': get(fqn).
## Computation (5 min; tables with SLAs, checks or usage)
freshness: freshness_sla_status_v ok 100 / at_risk 60 / breached 0; none 70 + flag no_sla. quality: latest pass rate (quality_checks_summary); none 70 + no_checks.
reliability: (1 - failed-write ratio over 7d from query_events output_table)*100, -20 with an open incident. Product: usage-weighted mean of members
(usage_product_members, usage_table_30d) + worst member.
## API / UI
GET /tables/{fqn}; GET /tables/{fqn}/history; GET /products/{id}; GET /leaderboard?worst=true; GET/PUT /settings. registerTableBadge score pill with tooltip.
## Acceptance
- [ ] ok SLA + passing checks + no failures >= 95; breach drops >= 40; missing inputs set flags never errors; product mean on fixture; weight change reflected.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

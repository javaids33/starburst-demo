# seed_demo_config: Demo configuration seeder (tags, contacts, channels, routes, SLAs, checks, consumers, budgets, products)

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [gov_tags](gov_tags.md), [notify_api](notify_api.md), [freshness_sla](freshness_sla.md), [quality_checks](quality_checks.md), [impact_analysis](impact_analysis.md), [teams](teams.md), [usage](usage.md), [chargeback_api](chargeback_api.md), [traffic_generator](traffic_generator.md) |
| Depended on by | none |
| Sections | platform |

**Wishlist asks fulfilled:** Demo data for every feature

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `scripts/seed/demo_config.py`
- `deploy/seed/demo_config.yaml`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Make every governance/reliability/alerting demo non-empty. Idempotent script driven by deploy/seed/demo_config.yaml, HTTP only against the API
(X-Console-User: admin), each section skipped when GET /api/v1/features says the feature is not installed (re-run after later gates; wave-4/5 sections
included up front: health_score weights, gov_audience_flagging policy, resource groups).
## Content
teams from deploy/seed/teams.json (+ budgets, client_info_group mappings); schema-level contacts (owner/team/oncall/support_channel) on iceberg.tpch_raw,
marts, kpi; pii tags on customer name/phone/address columns of tpch_raw.customer and tpcds_raw.customer; notify channels webhook-sink (http://webhook-sink:8099/hook/<team>)
and mailpit email per team + routes (owner, team); freshness SLAs (marts daily_by 06:00 America/New_York, kpi max_age 120); quality checks on marts
(row_count_min, null_pct_max); impact consumers (superset org scope, tableau team scope, app-orders external); a data product 'Revenue' (marts + kpi);
a subscription for user 'analyst1' on kpi_exec_summary. `tc.sh seed --demo` runs it.
## Acceptance
- [ ] Second run makes no changes; after traffic --scenario break, analyst1 receives an inbox item and webhook-sink shows a message.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# cost_alerts: Cost spike, budget and runaway-query alerts

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [cost_model](cost_model.md), [chargeback_api](chargeback_api.md), [incidents](incidents.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Insights |

**Wishlist asks fulfilled:** Cost by query and by compute; Chargeback by team or group

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/cost_alerts/`
- `ui/src/features/cost_alerts/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
cost_alerts_rules(id, scope ('cluster'|'team'|'user'), scope_value, kind ('daily_spike'|'daily_budget'|'query_cost'|'monthly_budget_pct'), threshold numeric, enabled);
cost_alerts_alerts(id, rule_id, day, scope_value, observed, threshold, created_at, unique(rule_id, day, scope_value)).
## Hourly worker
daily_spike: projected cost today > threshold (3) x trailing 14-day median; daily_budget: cost today > threshold USD; query_cost: any query
in the last hour above threshold; monthly_budget_pct: chargeback_budget_alerts. New alert -> incidents.open(kind='cost', dedup 'cost:<rule>:<day>:<scope>');
team scope reads chargeback_team_daily.
## API / UI
CRUD /rules; GET /alerts. UI 'insights/cost-alerts' (parent cost_model): rule form + alert list.
## Acceptance
- [ ] 10 USD budget -> one alert/day; spike only above 3x median; query_cost fires; idempotent per (rule, day, scope).

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

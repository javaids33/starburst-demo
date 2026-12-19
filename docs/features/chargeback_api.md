# chargeback_api: Team chargeback/showback reports with budgets, idle allocation and snapshots

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | [cost_model](cost_model.md), [teams](teams.md), [workload_classifier](workload_classifier.md) |
| Depended on by | cost_alerts, seed_demo_config |
| Sections | Insights |

**Wishlist asks fulfilled:** Chargeback by team or group; Cost by query and by compute

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/chargeback/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
chargeback_query_team(query_id pk, team, resolved_by, resolved_at) filled from cost_model_query_v above a core watermark
('chargeback', joining query_events for groups, client_tags, source, client_info) via teams.resolve_team(...).
chargeback_settings(allocate_idle bool default false). chargeback_snapshots(id, period 'YYYY-MM', generated_at, pricing_ids, payload jsonb) immutable.
Views chargeback_team_daily(day, team, queries, cpu_s, scan_bytes, cost_usd) and chargeback_budget_alerts(team, period, cost_usd, budget, pct) (>= 80%).

## API (/api/v1/chargeback)
GET /report?period=YYYY-MM&group_by=team|team,user|team,workload_type|team,catalog -> {rows:[{key, queries, cpu_s, scan_bytes, cost_usd, share_pct, budget_used_pct}],
totals:{allocated, idle, cluster}} (allocate_idle spreads idle proportionally; otherwise idle is its own 'Unallocated capacity' row);
GET /report.csv; POST /snapshots {period}; GET /snapshots; GET /snapshots/{id}; GET/PUT /settings (admin); GET /teams/{team}/drill?period;
POST /reresolve?since (admin).

## Acceptance
- [ ] Totals equal cost_model summary (idle off) and cluster cost (idle on); tag team:finance -> finance; client_info group mapping works;
  unmapped -> Unassigned; snapshot unchanged after pricing change; CSV header + one row per team; budget view lists >= 80%.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## S9 addendum: real users only
GET /report and /report.csv take `hide_internal` (default true). It drops teams `platform`, `acceptance*` and `accept_*` from the rows.
Their cost also leaves `cluster`, so Unallocated capacity is unchanged. The report returns `hide_internal` and
`hidden: {teams, cost_usd, queries}`. Snapshots stay unfiltered. The UI has a "Real users only" checkbox (URL param `real_only`, default on).
Not done here (other owners): the same flag on the teams list, the incidents list, and limit/offset on /incidents.

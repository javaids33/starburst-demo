# traffic_generator: Synthetic users/teams/clients traffic, scenario switches and 30-day event backfill

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [seed_data](seed_data.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | seed_demo_config |
| Sections | platform |

**Wishlist asks fulfilled:** Demo data for every feature

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `scripts/traffic/`
- `deploy/seed/traffic.yaml`
- `deploy/seed/teams.json`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Realistic telemetry so cost, workload, usage, anomaly, freshness and incident features are demoable.

## scripts/traffic/traffic.py (asyncio, Trino HTTP protocol to localhost:8080)
Config deploy/seed/traffic.yaml: 5 teams x 3 users; sources dbt, tableau, superset, jupyter, airflow, trino-cli, app-orders;
tags team:<x>, app:<y>, job:<z>, prod; clientInfo JSON {"app":..,"group":"<team>"} (Trino groups stay empty without a group provider).
Weighted templates: point lookups, lineitem aggregations (sf1 by default via --scale sf1 so queries take seconds),
tpcds joins, kpi views, inserts into iceberg.scratch_traffic, failures (bad column, missing table, query_max_run_time='1s'
on a heavy query), repeated identical queries with varying literals, a fingerprint occasionally 4x slower.
Ops: `refresh-marts` (on a timer re-CTAS `<mart>__v1` or INSERT into marts so freshness/lineage move);
`--scenario stale` (stop refreshes), `--scenario break` (runs seed_graph --break then traffic). Flags --duration --qps --seed --burst --scale.

## --backfill 30d
POSTs synthetic created+completed pairs to http://localhost:8700/api/v1/events/trino. Event builder is a VENDORED copy of
api_events' make_trino_event in scripts/traffic/events.py (header comment names the source; host scripts cannot import starkey_api).
Only fqns from deploy/seed/graph/registry.json and seeded schemas. Diurnal pattern; daily recurring fingerprints;
writes with growing snapshot ids; one scenario per anomaly cause (queued spike, alternate json_plan/plan_hash, input
totalRecords +40%, slow operator in operator_summaries, planning spike) and a 4x slow fingerprint with >= 20 normal runs.
Writes deploy/seed/teams.json; --apply-teams POSTs teams + client_info_group mappings when teams is installed.

## Acceptance
- [ ] 60s run: >= 5 users, >= 4 sources, >= 3 query types; ~10% fail with >= 3 error names.
- [ ] Backfill spans 30 days, passes ingest, creates no unknown fqns; --seed reproducible.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

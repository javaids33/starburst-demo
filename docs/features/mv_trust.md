# mv_trust: MV trust verdict, next refresh, and proven cron refreshes

| Field | Value |
| --- | --- |
| Wave | S9 (shared catalog persona) |
| Depends on | [managed_mv_api](managed_mv_api.md), [schedules](schedules.md), [calendar](calendar.md), [freshness_sla](freshness_sla.md), [dags](dags.md) |
| Sections | Workflows |

**Persona:** one platform engineer, one shared catalog, many client teams. They need to see at a glance whether an MV can be trusted.

**Owns paths:** `api/console_api/features/managed_mv/` (`trust.py`, router, tests), `ui/src/features/managed_mv/` (`TrustBadge.tsx`, `TableTrustBadge.tsx`), and bug fixes only in `api/console_api/features/schedules/`. Additive: a `data-type` attribute, an `MV` label and one CSS rule in `ui/src/features/calendar/`.

## API
Every MV view (`GET /api/v1/managed_mv/mvs`, `/mvs/{id|fqn}`, create/update responses) now carries `trust`, `trust_verdict`, `next_refresh_at`.
- `?deep=true` on the list (default on the detail) also compares source snapshots against Trino (`sources_changed`); otherwise `sources_changed` is null and the note "source snapshots not checked" appears.
- `trust`: `verdict, label, summary, reasons[], age_s, last_refreshed_at, last_refresh_state, serving_version, sources_changed, next_refresh_at, next_refresh_in_s, overdue, sla{state,kind,due_at}, next_refresh_source{type mv|dag, name, dag?, cron, timezone}`.
- `next_refresh_at` = earliest `next_run_at` of the MV's own enabled `mv` schedules and of enabled schedules of any DAG whose current version contains the MV's refresh job.
- Verdicts: **trustworthy** (fresh, last refresh ok, next refresh known), **manual** (fresh, nothing will refresh it), **refreshing**, **stale** (never refreshed, sources changed, scheduled refresh overdue by more than 3 min, or SLA breached; the summary says when the pending refresh runs), **failing** (last refresh failed; keeps serving the last good version vN).
- Example summary: `Fresh, refreshed 4m ago, next refresh 06:00 UTC in 3h 12m, SLA ok`.
- `staleness` gains `sources_changed` (additive).

## Cron bug (schedules)
Root cause of "cron MV fired once, every later fire skipped with `max_concurrent=1 reached`": the fire stays `fired` until `run.finished` closes it. An MV run finishes as a `job` run (alias fix is in), but the event is in memory, so a restart or lag left the fire open for 24 h and blocked every later fire. `reconcile_orphans` (run each scheduler tick) replays the terminal state of finished `jobs_runs` into `handle_finished` for `job` and `mv` fires older than 30 s.

## UI
- MV list: Trust, Last refreshed, Next refresh columns (the old Freshness column is now "Sources").
- MV detail header: trust badge plus the summary sentence.
- Catalog table page: `MV: <verdict>` badge (links to the MV) via `registerTableBadge`; nothing for non-MVs.
- Calendar: MV occurrences are labelled `MV <name>` with an accent edge.

## Acceptance (`api/tests_acceptance/test_s9_mv_trust.py`)
- [ ] 1-minute cron MV: 3 consecutive successful scheduled fires, no `max_concurrent` skips, 3 succeeded refreshes.
- [ ] Calendar shows that MV as `mv` with succeeded (past) and planned (future) occurrences.
- [ ] Trust walks trustworthy, stale (source moved), failing (still serving v1).
- [ ] Listing carries a verdict for every MV; seeded MVs report a next refresh.

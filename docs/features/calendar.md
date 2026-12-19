# calendar: Calendar view for schedules with overlaps and detected schedules

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | yes |
| Depends on | [schedules](schedules.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Calendar view for schedules

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/calendar/`
- `ui/src/features/calendar/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/calendar)
Table calendar_adopted(fingerprint pk, schedule_id).
GET /occurrences?from&to&owner&target_type -> [{schedule_id, name, target_type, start, end, state: planned|fired|succeeded|failed|skipped}]
(croniter tz-aware expansion of enabled schedules_schedules; end = start + est_duration_s (300); past from schedules_fires_v; > 5000 -> 413).
GET /conflicts?from&to&min_concurrency=3 (interval sweep); GET /next?limit=10;
GET /detected: query_events fingerprints with >= 5 runs by the same user+source and gap stddev < 10% of median gap -> {fingerprint, interval_s, suggested_cron, sample_sql, user}.
## UI (section Workflows, path 'workflows/calendar')
Day/week/month CSS grid colored by state; overlap bands; Up next; timezone selector; detected list with links to make a job/check; > 20/hour collapse.
## Acceptance
- [ ] '0 * * * *' -> 24/day; past states real; 3 simultaneous 10-min jobs -> one conflict of 3; DST correct; cap 413; hourly fixture detected, random not.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

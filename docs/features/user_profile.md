# user_profile: Per-user workload profile and personal recurring-query profile (My queries)

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | profile_to_check |
| Sections | Insights, Query |

**Wishlist asks fulfilled:** Per-user workload profile; Personal query profile

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/user_profile/`
- `ui/src/features/user_profile/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/user_profile; SQL over query_events_completed, internal excluded, 60s cache)
GET /users?since&q -> [{user, queries, cpu_s, wall_s, scan_bytes, failure_rate, last_seen, top_source}];
GET /users/{user}/profile?days=30 -> daily series, heatmap[7][24], sources, top_fingerprints[10] (count, p50/p95 wall, cpu, sample_sql), top_tables,
top_errors, p95 queued_s, p95 peak memory, cost (cost_model_query_v if present else null), workload mix (workload_classifier_v if present);
GET /users/{user}/queries?fingerprint&state&limit;
GET /me/recurring?days=30 (admins: /users/{u}/recurring) -> [{fingerprint, sample_sql, runs, active_days, last_run, median_hour, avg_wall_s, cpu_s_total, daily, suggested_cron}]
(SELECT, INSERT, CTAS, MERGE only; daily = active_days >= 0.6*days AND runs on >= 5 of last 7 days; suggested_cron '0 <median_hour> * * *').
Non-admins only their own profile (403).
## UI
Insights 'insights/users' (table -> profile page: KPI tiles, daily chart, Heatmap, fingerprint/error tables).
Query 'query/mine' (My queries): recurring table with sparklines, Open in editor, 'Schedule check' linking to
/checks/from-query?fingerprint= shown only when useFeatureInstalled('profile_to_check').
## Acceptance
- [ ] Seeded counts; heatmap sums to total; p50/p95 on fixture; 6-of-7-days flagged daily; suggested_cron; unknown user 404; other's recurring 403.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

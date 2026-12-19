# profile_to_check: One-click scheduled check from personal query profile

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [user_profile](user_profile.md), [quality_checks](quality_checks.md), [schedules](schedules.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Query |

**Wishlist asks fulfilled:** Personal query profile

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/profile_to_check/`
- `ui/src/features/profile_to_check/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/profile_to_check)
POST /from-fingerprint {fingerprint, cron?, assertion: {type: non_empty|row_count_between|scalar_threshold, min?, max?}, notify_channel_id?}:
caller must be the fingerprint's user or admin (query_events) else 403; SELECT only else 422; sample_sql = latest sql for that fingerprint+user;
quality_checks.create(kind mapped; custom sql = SELECT count(*) FROM (<sample_sql>) or first scalar); cron default suggested_cron from user_profile;
with notify_channel_id also create a subscription when subscriptions installed. -> {check_id, schedule_id}.
## UI
Route 'checks/from-query' (hidden; ?fingerprint) -- linked from My queries. Modal: cron presets (hourly, daily at usual hour, weekly), assertion picker, channel; <= 3 clicks.
## Acceptance
- [ ] Creates check + schedule; 08:xx runs -> '0 8 * * *'; non-SELECT 422; other user's fingerprint 403; violated row_count_between fails and opens an incident.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

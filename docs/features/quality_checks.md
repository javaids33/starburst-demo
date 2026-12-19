# quality_checks: SQL data quality checks with templates, schedules, write triggers and history

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [schedules](schedules.md), [incidents](incidents.md) |
| Depended on by | health_score, profile_to_check, seed_demo_config, reliability_ui |
| Sections | Observability |

**Wishlist asks fulfilled:** Focus quality where usage is highest; Health score per table / data product; Personal query profile

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/quality_checks/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
quality_checks_checks(id, fqn, name, kind ('row_count_min'|'null_pct_max'|'unique'|'range'|'custom_sql'|'non_empty'|'row_count_between'|'scalar_threshold'),
params jsonb, sql, trigger_on_write bool, severity, owner, enabled, source_fingerprint, created_by, created_at).
quality_checks_runs(id, check_id, run_id uuid, started_at, duration_ms, status ('pass'|'fail'|'error'), observed_value numeric, message, query_id).
View quality_checks_summary(fqn, checks, last_status, pass_rate_30d, failing).

## Execution
Templates compile to SQL returning one number (null_pct_max 100.0*count_if(col IS NULL)/count(*); unique count(*)-count(DISTINCT col); ...);
custom_sql passes on zero rows or first cell true/0; optional TABLESAMPLE BERNOULLI(p). Source 'console-quality_checks',
tags console_tags('quality_checks', check=id, run=run_id), timeout 300s, concurrency 3.
schedule_target 'check' returns run_id and ALWAYS calls core.runs.finish(target_type='check', state succeeded on pass,
failed on fail/error, outputs=[]). Watermark consumer 'quality_checks' on writes: output_table == fqn triggers trigger_on_write checks.
Fail -> incidents.open(kind='quality_fail', fqn, dedup 'check:<id>'); pass resolves. Service 'quality_checks': create(spec).
bundle_provider 'quality_checks' (order 65; by fqn + name; cron carried by schedules provider).

## API (/api/v1/quality_checks)
CRUD /checks (optional cron -> schedules.upsert_for_target('check', id, cron)); POST /checks/{id}/run; GET /checks/{id}/runs; GET /summary?fqn.

## Acceptance
- [ ] row_count_min 1 passes on iceberg.demo.t; 1e6 fails and opens an incident; custom_sql semantics; SQL error -> status error, no crash.
- [ ] trigger_on_write fires after an insert; queries carry the tag; scheduled run moves the schedule fire to succeeded/failed.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# catalog_rollout_api: Live connector config rollout via canary catalog with automatic rollback

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [catalogs_admin_api](catalogs_admin_api.md), [connector_health](connector_health.md), [incidents](incidents.md) |
| Depended on by | catalog_rollout_ui |
| Sections | Admin |

**Wishlist asks fulfilled:** Live config rollout with automatic rollback

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/catalog_rollout/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
catalog_rollout_runs(id, catalog, from_version, to_version, state ('planned'|'canary'|'promoting'|'watching'|'succeeded'|'rolled_back'|'failed'|'aborted'),
policy jsonb {probe_sql[], probe_interval_s 30, watch_minutes 10, max_error_rate 0.05, max_p95_wall_ratio 2.0, min_samples 5}, started_at, phase_started_at, finished_at, reason);
catalog_rollout_checks(run_id, ts, phase, probe_sql, ok, wall_ms, error, error_rate, p95_wall_s).
## State machine (worker, resumable)
probe_sql uses {catalog}. canary: create '<name>__canary' with new props (secrets resolved by catalogs_admin), all probes must pass else drop canary,
failed (live untouched). promoting: catalogs_admin.update(name, props), drop canary, rerun probes. watching: for watch_minutes compare
connector_health.error_rate(catalog, since promotion) with an equal baseline window before (USER_ERROR excluded); probes each interval.
Breach -> catalogs_admin.apply_version(from_version), rolled_back + reason, incidents.open(kind='run_failed', fqn=catalog, title 'catalog rollout rolled back').
Pure decide(samples, baseline, policy) table-driven tests.
## API (/api/v1/catalog_rollout; require_admin)
POST /rollouts; GET /rollouts; GET /rollouts/{id}; POST /rollouts/{id}/abort; POST /rollouts/{id}/rollback.
## Acceptance
- [ ] Valid rollout succeeds; failing canary never touches live; injected error events roll back to from_version; resumes after restart; USER_ERROR excluded.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

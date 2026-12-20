# incidents: Central incident store: failed writes, failed runs, cluster down; auto-resolve

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | quality_checks, freshness_sla, workload_impact, subscriptions, cost_alerts, repl_jobs, health_score, catalog_rollout_api, gov_audience_flagging |
| Sections | Observability |

**Wishlist asks fulfilled:** Alerting to the owning team; Subscribe to upstream failures; Observability for cron-scheduled MVs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/incidents/`
- `ui/src/features/incidents/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
incidents_incidents(id bigserial, fqn text null, kind, severity ('info'|'warning'|'critical'), title, detail jsonb,
dedup_key, status ('open'|'ack'|'resolved'), source_feature, opened_at, last_seen_at, count int, acked_by, resolved_at,
resolution); unique index on dedup_key where status <> 'resolved'. kinds: write_failed, run_failed, refresh_failed,
sla_breach, quality_fail, cluster_down, schedule_paused, anomaly, cost, workload_impact, sensitive_exposure.
incidents_rules(kind pk, enabled, params jsonb). View incidents_open (all columns, status <> 'resolved').

## Service 'incidents'
open(kind, title, severity, fqn=None, detail={}, dedup_key=None, source_feature=None): upsert; existing open -> count++, last_seen.
resolve(dedup_key=None, id=None, resolution=''). bus incident.opened only for new rows; incident.resolved on resolve.

## Built-in rules (watermark consumer 'incidents' + bus)
- FAILED event with output_table (io or parsed): write_failed (dedup 'write:<fqn>'); USER_ERROR from adhoc sources
  (workload_classifier_v adhoc when present, else source in trino-cli|console-editor|jupyter) ignored (rule params).
  A later FINISHED write to the fqn resolves it.
- run.finished failed (target_type job, dag, repl, cdc; 'check' is owned by quality_checks, 'mv' jobs by managed_mv): one incident per output fqn (dedup '<target_type>:<target_id>:<fqn>', fqn null when no outputs),
  detail {run_id, error, outputs, owner, team} (owner and team of the job or DAG when run.finished carries them, so
  the incident is attributed to that team); a later success resolves them. managed_mv's refresh_failed incidents carry
  the MV's owner and team the same way.
- Every 60s: cluster_overview.latest_sample() up=false, or /v1/info unreachable twice -> cluster_down; auto-resolve.

## API (/api/v1/incidents)
GET /?status&kind&fqn; GET /{id} (+ downstream impact from lineage.downstream when present); POST /{id}/ack; POST /{id}/resolve;
POST /simulate {kind, fqn} (admin); GET/PUT /rules (admin).

## UI (section Observability, path 'observability/incidents')
List with kind/severity chips; drawer with impact list, error, query/run links.

## Acceptance
- [ ] Failed INSERT into iceberg.scratch_incidents.t (runtime and analysis failure) opens write_failed once; later success resolves.
- [ ] Two failures increment count without a second bus event; failed job run with outputs opens per output and resolves on success.
- [ ] Ad hoc syntax errors ignored; unit tests on fixtures.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## Incidents at scale

- `GET /api/v1/incidents` adds `team` (attributed team) and `show_noise` (default false) filters. Each row carries
  `team` and `noise`; the response carries `noise_hidden` (how many incidents the noise filter hides for the other filters).
- **Noise** = test and synthetic incidents: the object, a user/consumer/owner/app, the dedup key or the tables contain a
  name starting with `accept_`, `scratch_` or `test_` (at a word start, so `latest_orders` is not noise).
- **Team** = `detail.team`, else the team of `detail.user | consumer | owner | affected_users[0]` resolved by the teams
  service, else `Unassigned`.
- `GET /api/v1/incidents/summary?object_level=table|schema|catalog&limit=20` (same filters) returns buckets by `kind`,
  `object`, `team`, `severity` and `status`, each with `incidents`, `occurrences` (sum of count), `open`, `critical`,
  `last_seen_at`, plus `totals` with `noise_hidden`.
- UI: summary tiles, a "By kind / By object / By team" panel (click a bucket to filter), a team filter, and a
  "Show test and synthetic" toggle.

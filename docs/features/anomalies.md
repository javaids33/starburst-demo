# anomalies: Runtime anomaly detection with likely cause (growth, plan change, queueing, connector latency)

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | L / 4 |
| Low-hanging fruit | no |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | none |
| Sections | Insights |

**Wishlist asks fulfilled:** Anomaly detection on query runtime

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/anomalies/`
- `ui/src/features/anomalies/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
anomalies_baselines(fingerprint pk, n, median_wall, mad_wall, p95_wall, median_in_bytes, median_queued, median_planning, mode_plan_hash, updated_at).
anomalies_anomalies(id, query_id unique, fingerprint, user_name, direction ('slower'|'faster'), wall_s, baseline_median, ratio, zscore, cause,
cause_details jsonb, severity, detected_at, acknowledged_by, acknowledged_at). anomalies_settings(z 3.5, min_runs 10, min_wall_s 2). View anomalies_open.

## Worker (60s, watermark consumer 'anomalies' with_plans=True)
FINISHED queries whose fingerprint has >= min_runs in 30 days. Robust z = 0.6745*(wall-median)/max(MAD, 0.05*median);
slower: z > 3.5, ratio >= 1.5, wall >= 2s; faster: z < -3.5, ratio <= 0.5. Causes in order (all matches in cause_details):
queueing (queued_s/wall > 0.4 or > 3x baseline; include resource_group), plan_change (plan_hash != mode), data_growth
(physical_input_bytes > 1.3x median or io_inputs snapshot changed with records +30%), planning_slow (> 3x), connector_latency
(bytes within 20%, cpu/wall < 0.3, no queueing; dominant operator from operator_summaries), unknown.
Baselines from last 100 runs. Slower + high severity -> incidents.open(kind='anomaly') when present.

## API (/api/v1/anomalies)
GET /?since&user&direction&cause; GET /{query_id} (baseline + last 50 runs); POST /{id}/ack; GET /baselines/{fp}; GET/PUT /settings.

## UI (section Insights, path 'insights/anomalies')
List with direction, cause chip, ratio; drawer with run-history chart marking the outlier + evidence; registerFeaturePanel('query.detail').

## Acceptance
- [ ] 20 runs ~10s then 40s flagged slower ratio ~4; 10.5s not flagged; under min_runs never flagged; each cause rule unit-tested; ack removes from open.
- [ ] The traffic_generator backfill scenarios produce one anomaly per cause.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

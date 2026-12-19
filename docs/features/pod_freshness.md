# pod_freshness: Pod snapshot lag vs Iceberg head

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [pod_registry](pod_registry.md) |
| Depended on by | pod_fleet_ui, pod_parity_check |
| Sections | Data |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/pod_freshness/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
pod_freshness_samples(pod_id, schema_name, table_name, head_snapshot_id, served_snapshot_id, lag_snapshots, lag_seconds, state, sampled_at) 7d;
pod_freshness_settings(lagging_s 60, stale_s 600).
## Worker (30s)
Per distinct pod_registry.list_tables(): validate identifiers; head = SELECT snapshot_id, committed_at FROM iceberg.s."t$snapshots" ORDER BY committed_at DESC LIMIT 1;
served != head -> lag_snapshots = commits after served committed_at, lag_seconds = now - first newer committed_at; served missing -> unknown; fresh/lagging/stale by thresholds.
Service 'pod_freshness': current(pod_id). GET /current; GET /history?pod_id&table.
## Acceptance
- [ ] head served -> fresh lag 0; insert without reload -> lag 1 then lagging; missing -> unknown; history ordered; FakeTrino unit + one integration on iceberg.demo.t.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

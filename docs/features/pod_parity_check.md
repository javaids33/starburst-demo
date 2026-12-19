# pod_parity_check: Pod vs Trino parity validator at the pod's pinned snapshot

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [pod_registry](pod_registry.md), [pod_freshness](pod_freshness.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/pod_parity_check/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

pod_parity_check_runs(id, pod_id, table_name, snapshot_id, ok, diffs jsonb, error, ran_at).
POST /run {pod_id, table}: Trino FOR VERSION AS OF served_snapshot_id: count(*), sum/min/max of numeric columns, with the pod's row_filter / compiled select;
same aggregates on the pod's POST /query endpoint (pod_registry endpoint); logic adapted (copied, not imported) from
sidecar/examples/iceberg-sidecar/scripts/validate.py. Unreachable pod -> error row, never 500. Optional nightly worker. GET /runs.
## Acceptance
- [ ] Matching pod ok=true; mocked mismatch diff list; pinned snapshot not head; unreachable handled.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

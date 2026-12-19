# pod_audit_ingest: Pod audit/usage ingest and per-pod usage summary

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | haiku |
| Effort / impact | M / 2 |
| Low-hanging fruit | no |
| Depends on | [pod_registry](pod_registry.md), [pod_reporter](pod_reporter.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/pod_audit_ingest/`
- `sidecar/src/dlsidecar/governance/audit.py`
- `sidecar/src/dlsidecar/console_reporter.py`
- `sidecar/tests/test_audit_flush.py`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API
pod_audit_ingest_events(id, pod_id, ts, sql_hash, sql_text null, engine, duration_ms, rows, snapshot_id, user_name) 30d.
POST /batch (Bearer pod token verified against pod_registry_pods.token_sha256; <= 5MB; bad token 401) -> {inserted};
GET /summary?pod_id: qps, p50/p95 duration (percentile_cont), engine split, error rate, top tables (sqlglot when sql_text present).
## Sidecar (subtree; ownership of console_reporter.py passes from pod_reporter to this task)
audit.py buffers records; register a flusher via ConsoleReporter.add_flusher that POSTs to /batch each interval; sql_text only when console.audit_sql_text=true.
## Acceptance
- [ ] batch inserts + count; bad token 401; p50/p95 on fixture; retention deletes only old rows; 5MB limit; sidecar tests pass.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

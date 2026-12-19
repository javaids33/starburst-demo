# pod_reporter: Sidecar-side Trino Console registration and heartbeat reporter

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [pod_registry](pod_registry.md), [pod_trino_spike](pod_trino_spike.md) |
| Depended on by | pod_policy_sidecar, pod_audit_ingest |
| Sections | Data |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `sidecar/src/starkey/console_reporter.py`
- `sidecar/tests/test_console_reporter.py`
- `sidecar/examples/iceberg-sidecar/sidecar/app.py`
- `sidecar/src/starkey/main.py`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Scope
sidecar/ is a git subtree: never push; the orchestrator syncs. main.py edits limited to a <= 3-line opt-in hook (listed in the report).
## console_reporter.py
ConsoleReporter(api_url, tenant, name, version, endpoint, interval_s=15, state_provider: callable -> list[table dict]): register() POST
/api/v1/pod_registry/register; background task heartbeats with Bearer token per the pod_registry contract (tables [{schema, table, alias, row_filter,
policy_version, served_snapshot_id, loaded_rows, loaded_at}]); backoff; never blocks readiness, never raises; no-op when api_url unset
(config console.api_url or env CONSOLE_API_URL on the console side; sent to the pod as STARKEY_CONSOLE_URL). Extension point `add_flusher(callable)` for pod_audit_ingest (wave 4 takes over this file sequentially).
Wire into examples/iceberg-sidecar/sidecar/app.py and the main.py hook.
## Acceptance
- [ ] Existing sidecar tests pass; MockTransport sees register then heartbeat with matching payload; API outage does not affect /health; example pod appears in /api/v1/pod_registry.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

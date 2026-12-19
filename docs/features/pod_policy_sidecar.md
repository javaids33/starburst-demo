# pod_policy_sidecar: Sidecar: apply compiled select/filter policies at load time and report policy_version

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [pod_policy_api](pod_policy_api.md), [pod_reporter](pod_reporter.md) |
| Depended on by | none |
| Sections | Data, Governance |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `sidecar/src/dlsidecar/config.py`
- `sidecar/src/dlsidecar/iceberg/reader.py`
- `sidecar/src/dlsidecar/iceberg/manager.py`
- `sidecar/tests/test_policy_load.py`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

sidecar/ subtree (never push; orchestrator syncs). Extend table config with `select:` (in addition to `filter:`) and `policy_version`, applied at load time
so denied rows and clear-text columns never enter DuckDB; keep governance/row_filter.py as defense in depth; expose policy_version in the state dict that
ConsoleReporter heartbeats (no edits to console_reporter.py). Optional: fetch POST /api/v1/pod_policy_compiler/compile at startup when console.api_url set.
## Acceptance
- [ ] DuckDB test: denied column absent, masked values masked, filtered rows absent; heartbeat shows policy_version; existing tests pass.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# pod_trino_spike: Spike: run dlsidecar against public Trino 484 (router paths, auth headers, paging)

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | pod_reporter |
| Sections | Data |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `sidecar/src/dlsidecar/sources/starburst.py`
- `sidecar/src/dlsidecar/engine/query_router.py`
- `sidecar/src/dlsidecar/engine/scale_router.py`
- `sidecar/tests/test_trino_live.py`
- `sidecar/docs/oss-trino.md`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Retire the sidecar's biggest risk (OSS engine support) before pod features are built. Work in sidecar/ (git subtree;
never push -- the orchestrator runs `scripts/tc.sh sidecar-sync push` once per wave).

## Task
Run the full dlsidecar (src/dlsidecar/main.py) in Docker on network trino-console_default against http://trino:8080 (no JWT on dev):
X-Trino-User, X-Trino-Source 'dlsidecar', Client-Tags ['dlsidecar', tenant]. Confirm path B (/*+ ENGINE(starburst) */ hint)
and path D (heavy-scan routing) return results for iceberg.demo.t; large results page correctly. Fix auth-header,
session-property and paging differences in owned files only. tests/test_trino_live.py marked integration.
sidecar/docs/oss-trino.md documents OSS-vs-Starburst differences and what pod_* tasks must assume.

## Acceptance
- [ ] Hinted query returns Trino results; query_events shows source dlsidecar with the tenant tag (after wave-0 gate).
- [ ] Integration test passes against the stack; existing sidecar unit tests pass. Report lists sidecar files changed.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

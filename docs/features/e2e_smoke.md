# e2e_smoke: End-to-end smoke script used by every wave gate

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | none |
| Depended on by | ci_github_actions |
| Sections | platform |

**Wishlist asks fulfilled:** Swarm verification after each wave

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `scripts/smoke.py`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Read-only, re-runnable smoke test the orchestrator runs at each wave gate via `scripts/verify.sh --integration`.
Written in wave 0 against frozen contracts; it adapts to whatever features are installed.

## scripts/smoke.py (httpx, stdlib otherwise)
1. POST /api/v1/query 'SELECT count(*) FROM tpch.tiny.nation' client_tags ['smoke-<uuid>'].
2. Poll /api/v1/query_events?tag=smoke-<uuid> up to 20s; assert cpu_s, wall_s, output_rows set and internal=false.
3. Query iceberg.demo.t$snapshots via /query; assert rows.
4. Failing query on iceberg.nope.t; assert the stored error_code.
5. GET /api/v1/features: no failed. For each installed feature, GET every route without path params from /openapi.json
   (with X-Starkey-User: admin); none returns 5xx.
6. GET localhost:3000/ returns HTML; GET localhost:3000/api/v1/features/ returns JSON (no redirect).
Flags: --api, --ui, --json. Exit non-zero on failure with a summary table.

## Acceptance
- [ ] Exits 0 on the live stack after the wave-0 gate; fails when ingest is broken (stop the api writer).

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

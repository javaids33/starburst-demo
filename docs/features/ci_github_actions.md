# ci_github_actions: CI workflow (lint, unit tests, UI build, gated stack smoke)

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [infra_ops](infra_ops.md), [e2e_smoke](e2e_smoke.md) |
| Depended on by | none |
| Sections | platform |

**Wishlist asks fulfilled:** Swarm verification after each wave

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `.github/workflows/ci.yml`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
.github/workflows/ci.yml with jobs: api (Python 3.12, ruff, pytest -m 'not integration', Postgres 17 service with
CONSOLE_TEST_DATABASE_URL); ui (Node 20, npm ci, typecheck, lint, test, build, size); stack (workflow_dispatch or label 'e2e':
compose up --wait, tc.sh seed, python scripts/smoke.py, upload logs on failure). Cache pip/npm; same commands as verify.sh. Do not push.

## Acceptance
- [ ] YAML valid (actionlint if available); commands mirror verify.sh; stack job gated.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

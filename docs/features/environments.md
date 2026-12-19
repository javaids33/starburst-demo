# environments: Environment registry (dev/uat/prod) with remote ping and env switcher

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | bundle_export, prod_env, bundle_import_api |
| Sections | Admin |

**Wishlist asks fulfilled:** Environment promotion

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/environments/`
- `ui/src/features/environments/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
environments_envs(name pk, kind ('dev'|'uat'|'prod'), trino_url, api_url, token_env (env var NAME, never a value), air_gapped bool, is_local bool, color).
Seed the local env from settings (env, http://trino:8080). UAT is registered the same way as prod (prod_env profile is parameterised).
Service 'environments': trino_url(name), api_url(name), list().

## API (/api/v1/environments; writes require_admin)
CRUD /envs (plaintext token fields 422; invalid kind 422); POST /envs/{name}/ping -> {ok, version, features} (ok=false when unreachable, never 500); GET /current.

## UI (section Admin, path 'admin/environments')
Cards with ping chip. registerTopbarItem env switcher storing localStorage 'starkey.env' (shell trino.ts already sends it).

## Acceptance
- [ ] CRUD; ping up/down; local env seeded; switching env makes editor queries carry env.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

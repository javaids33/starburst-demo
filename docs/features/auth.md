# auth: Local authentication: users, login, session cookie, roles (opt-in auth_mode=session)

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** Starburst/Galaxy-style web console; Track sensitive data after it is read; Self-service workflows

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/auth/`
- `ui/src/features/auth/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Make identity trustworthy when STARKEY_AUTH_MODE=session (default stays 'header' for dev). Real SSO (OIDC/LDAP) stays deferred.
## Data
auth_users(user_name pk, password_hash (scrypt via hashlib), roles text[] ('admin','user'), disabled bool, created_at); auth_sessions(id pk (random 32B), user_name, created_at, expires_at).
## Design
Registers registry authn 'session' resolver: cookie 'starkey_session' -> user (401 if missing/expired). is_admin consults roles.
Bootstrap: when auth_users is empty, create 'admin' with password from STARKEY_ADMIN_PASSWORD (or print a generated one once).
Trino queries still run with X-Trino-User = the authenticated user (no Trino auth on dev; documented).
## API (/api/v1/auth)
POST /login {user, password} -> sets HttpOnly SameSite=Lax cookie; POST /logout; GET /me {user, roles, auth_mode}; CRUD /users (admin).
## UI
Route 'login' (hidden): login form; Admin 'admin/users' user management.
## Acceptance
- [ ] header mode unchanged; session mode: no cookie -> 401 on protected routes; login works; X-Starkey-User header ignored; non-admin 403 on admin routes.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

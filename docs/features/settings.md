# settings: User preferences, Trino session properties browser and About page

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 2 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** Config tuning suggestions

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/settings/`
- `ui/src/features/settings/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
settings_prefs(user_name pk, prefs jsonb, updated_at): theme, default_catalog, default_schema, editor_font_size, session_defaults {name: value}.
## API (/api/v1/settings)
GET/PUT /prefs (current_user); GET /session-properties?q (SHOW SESSION -> {name, value, default, type, description}); GET /about (versions, features, links).
## UI (section Admin, path 'admin/settings')
Tabs Profile, Session properties (override toggles saved to session_defaults), About. registerSessionProvider('settings', ...) returns
session_defaults (cached from /prefs) so every runSql sends them.
## Acceptance
- [ ] > 100 session properties incl. query_max_run_time; prefs round-trip; a session default shows in SHOW SESSION from the editor; About lists features.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

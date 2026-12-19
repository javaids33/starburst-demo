# notify_ui: Alerts UI: inbox, outbox, channels and routing admin, topbar bell

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Observability, Admin |

**Wishlist asks fulfilled:** Alerting to the owning team

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/notify/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
UI only against notify_api. Pages: 'observability/alerts' (inbox with mark-read, outbox with status filter);
'admin/alert-routing' (channels CRUD + Test button, routes ordered list, simulate box showing the trace, Mailpit :8025 link).
registerTopbarItem bell with unread count (/api/v1/notify/inbox/count, 30s poll) when the feature is installed.
## Acceptance
- [ ] Mocked-API vitest for inbox, routes, simulate; typecheck/build pass.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

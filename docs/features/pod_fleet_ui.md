# pod_fleet_ui: Pods fleet page: status, tables, snapshot lag

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [pod_registry](pod_registry.md), [pod_freshness](pod_freshness.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Embedded data pod for applications

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/pod_fleet_ui/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only, section Data, path 'data/pods'. Pods table (name, tenant, version, status badge, last heartbeat, tables, worst lag) from /api/v1/pod_registry and
/api/v1/pod_freshness/current, 10s refresh; drawer per pod: per alias served vs head snapshot, lag, rows, row_filter, policy_version, lag chart
(/pod_freshness/history). Empty state links to data/pods/new.
## Acceptance
- [ ] Status badges, drawer chart, empty/error states; typecheck.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

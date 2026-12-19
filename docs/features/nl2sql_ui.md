# nl2sql_ui: NL-to-SQL chat panel

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | haiku |
| Effort / impact | S / 4 |
| Low-hanging fruit | yes |
| Depends on | [nl2sql_assistant](nl2sql_assistant.md), [query_editor](query_editor.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Query |

**Wishlist asks fulfilled:** NL to SQL on Trino

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/nl2sql_ui/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

UI only, section Query, path 'query/ask'. Left: conversation + question box, history from /api/v1/nl2sql_assistant/history. Right: SqlBlock with SQL,
validated badge, tables used. Buttons: Open in editor (openInEditor), Run and preview (runSql of SELECT * FROM (<sql>) LIMIT 100, SHOW as-is),
thumbs up/down. 503 -> provider banner. Ctrl+Enter submits.
## Acceptance
- [ ] Question shows SQL + badge; Open in editor loads it; preview <= 100 rows; banner on 503; typecheck.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

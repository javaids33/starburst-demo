# nl2sql_assistant: NL-to-SQL assistant API with safety guard and validate-repair loop

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [nl2sql_context](nl2sql_context.md), [llm_gateway](llm_gateway.md) |
| Depended on by | nl2sql_ui, nl2sql_eval |
| Sections | Query |

**Wishlist asks fulfilled:** NL to SQL on Trino

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/nl2sql_assistant/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

POST /ask {question, catalog?, schema?, conversation_id?} -> {id, sql, explanation, validated, attempts, tables, provider, latency_ms}.
Flow: system prompt = Trino dialect rules + nl2sql_context.prompt(question); llm.complete; extract fenced SQL; sqlglot guard: exactly one statement of
SELECT/WITH/SHOW/DESCRIBE/EXPLAIN else rejected without calling Trino; EXPLAIN (TYPE VALIDATE) as current_user; on error feed message back, <= 2 repairs.
SQL is never executed. nl2sql_assistant_history(id, user_name, conversation_id, question, sql, validated, provider, latency_ms, tokens, feedback smallint, created_at);
POST /feedback {id, value}; GET /history. No provider -> 503 with actionable message.
## Acceptance (stub provider)
- [ ] valid SQL validated; DROP or multiple statements rejected with no Trino call; unknown column -> repair succeeds; provider none 503.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

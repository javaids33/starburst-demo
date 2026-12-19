# nl2sql_eval: NL-to-SQL evaluation harness on tpch

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | haiku |
| Effort / impact | M / 2 |
| Low-hanging fruit | no |
| Depends on | [nl2sql_assistant](nl2sql_assistant.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** NL to SQL on Trino

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/nl2sql_eval/`
- `ui/src/features/nl2sql_eval/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

nl2sql_eval_cases(id, question, gold_sql, catalog 'tpch', schema 'tiny') seeded with 30 cases whose gold SQL runs on tpch.tiny;
nl2sql_eval_runs(id, provider, model, started_at, accuracy, validated_rate, avg_latency_ms); nl2sql_eval_results(run_id, case_id, generated_sql, validated, match, error).
POST /runs (background): ask the assistant per case, execute both read-only (LIMIT 1000, source starkey-nl2sql_eval), compare result sets
order-insensitive with float tolerance 1e-6. GET /runs, /runs/{id}. UI 'admin/nl2sql-eval' compares runs.
## Acceptance
- [ ] All 30 gold SQL run; mock assistant returning gold scores 100%; comparison ignores order and float noise.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

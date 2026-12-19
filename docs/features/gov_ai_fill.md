# gov_ai_fill: AI fill of metadata gaps (descriptions, domain, sensitivity) with heuristics fallback

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [llm_gateway](llm_gateway.md), [gov_inventory](gov_inventory.md), [gov_tags](gov_tags.md) |
| Depended on by | none |
| Sections | Governance |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/gov_ai_fill/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Logic
Worker or POST /generate?fqn over gov_inventory_untagged tables lacking description or sensitivity.
1 Heuristics (no LLM): column-name regex (email, ssn, phone, dob, birth, card, iban, address, ip) -> pii suggestions confidence 0.6.
2 LLM when service 'llm' available: prompt with catalog/schema/table, columns+types+comments, neighbours' tags; up to 5 sample rows ONLY when
gov_ai_fill_settings.sampling is on AND the table has no sensitivity tag. Strict JSON {description, domain, sensitivity, column_sensitivity, confidence}
validated with pydantic; invalid discarded + logged. Everything via gov_tags.add_suggestion(source='ai'); never writes tags directly.
## Data / API
gov_ai_fill_settings(sampling bool, max_tables_per_run 20); gov_ai_fill_runs(id, fqn, provider, ok, error, tokens, ts). POST /generate?fqn; GET /status; GET/PUT /settings (admin).
## Acceptance
- [ ] No LLM: email/ssn columns still get suggestions; stub valid JSON -> ai suggestions; invalid JSON -> nothing; no samples unless allowed; manual tags untouched.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# llm_gateway: LLM gateway (Anthropic, Ollama, stub) with optional Ollama service

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | gov_ai_fill, nl2sql_assistant |
| Sections | Admin |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps; NL to SQL on Trino

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/llm_gateway/`
- `deploy/services/ollama.yaml`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Service file
deploy/services/ollama.yaml profile 'ai': ollama/ollama (pinned), 11434, volume, init container pulling OLLAMA_MODEL (default qwen2.5-coder:7b).
## Feature
Env CONSOLE_LLM_PROVIDER anthropic|ollama|stub|none (default none), ANTHROPIC_API_KEY, CONSOLE_LLM_MODEL, CONSOLE_OLLAMA_URL (http://ollama:11434).
Providers complete(system, messages, max_tokens, json_mode) -> {text, input_tokens, output_tokens, latency_ms}: Anthropic Messages API via httpx;
Ollama OpenAI-compatible /v1/chat/completions; Stub (regex canned text). Service 'llm': complete, status(); raises LLMUnavailable.
llm_gateway_usage(user_name, day, requests, tokens) rate limit (default 200 req/day).
## API (/api/v1/llm_gateway)
GET /status; POST /complete {system, prompt, json_mode} (admin; none -> 503 with actionable message). Keys never logged.
## Acceptance
- [ ] stub canned text; none 503; ollama profile non-empty text (integration); httpx mocked per provider; logs contain no key.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

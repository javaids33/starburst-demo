# impact_analysis: Impact analysis API with consumer (dashboard/app) registry

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [lineage](lineage.md), [usage](usage.md), [gov_tags](gov_tags.md) |
| Depended on by | gov_audience_flagging, seed_demo_config, reliability_ui |
| Sections | Observability, Governance |

**Wishlist asks fulfilled:** Impact analysis on failure; Track sensitive data after it is read

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/impact_analysis/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract; consumer registry shared with gov_audience_flagging)
impact_analysis_consumers(id, name, kind ('dashboard'|'app'|'notebook'|'job'|'service'), match_source regex, match_user regex, match_client_tag regex,
audience_scope ('team'|'org'|'external'), audience_size int, owner, url, updated_at). View impact_analysis_consumers_v.
## API (/api/v1/impact_analysis)
GET /{fqn}?depth=5 (clamp 10; unknown 404) -> {root, downstream:[{fqn, kind, distance, owner, team, queries_7d, last_read}],
consumers:[{name, kind, owner, last_seen, matched_by, discovered}], owners:[dedup]}. Consumers come from non-internal query_events (30d)
touching any downstream node; unregistered (source, first client tag) tuples listed with discovered=true.
Service 'impact_analysis': impact(fqn, depth), match_consumer(user, source, tags). CRUD /consumers; POST /report/{fqn} (markdown).
## Acceptance
- [ ] t -> v1 -> v2 distances 1,2; owners dedup; consumer with match_client_tag tableau appears after a read; queries_7d windowed; report lists all downstream.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# lineage_ui: Visual dependency map with freshness, failures, owners and broken-flow mode

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [lineage](lineage.md), [freshness](freshness.md), [gov_tags](gov_tags.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Visual dependency map; Impact analysis on failure

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/features/lineage_ui/`
- `api/starkey_api/features/lineage_ui/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/lineage_ui)
GET /decorated?root&direction&depth&columns -> lineage.graph with each node enriched (each source optional, null when missing):
last_refreshed_at (freshness.get), owner/team (gov_tags.effective_contacts), open_incidents (incidents_open by fqn),
last_run_state (latest of jobs_runs_v where fqn = ANY(outputs), managed_mv_refreshes_v by target_fqn), health_score (service health_score).
## UI (section Observability, path 'observability/lineage')
DagView LR; typeahead search; upstream/downstream depth sliders; node badges (kind icon, relative refresh time green/amber/grey;
red ring for open incident or failed last run); side panel (owner, freshness, recent runs/incidents, columns, Open in catalog -> /catalogs/..., Open in editor);
column mode; 'Broken flows only' tints descendants of failing/stale nodes and lists root causes first; edge hover run_count/last_query_id;
deep link ?root=fqn; 30s poll; 500-node cap warning. registerTableTab 'Lineage' (mini map depth 2).
## Acceptance
- [ ] Seeded stg > marts > kpi renders LR; failing node red ring + tinted descendants; side panel owner/freshness; deep link selects; vitest mocked API.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

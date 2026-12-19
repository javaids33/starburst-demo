# dag_edge_inference: Suggest DAG edges from observed lineage

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [dags](dags.md), [jobs_api](jobs_api.md), [lineage](lineage.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Ordered dependencies (a DAG) for SQL jobs; Better import

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/dag_edge_inference/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

View dag_edge_inference_job_io(job_id, fqn, direction) from query_events (30d; job from tag 'job:<id>' with 'feature:jobs'; writes output_table, reads input_tables).
GET /suggestions?dag_id: (A writes T, B reads T), both in the DAG, not connected; confidence = observation count; cycle-creating pairs filtered.
POST /accept {dag_id, from, to}: new DAG version via dags API; POST /dismiss (dag_edge_inference_dismissed).
## Acceptance
- [ ] CTAS into x then read of x suggests A -> B; cycles filtered; accept creates a version; dismissed do not return.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

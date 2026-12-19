# workflow_templates: Workflow templates gallery for self-service

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | S / 3 |
| Low-hanging fruit | yes |
| Depends on | [jobs_api](jobs_api.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Self-service workflows

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/workflow_templates/`
- `ui/src/features/workflow_templates/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
workflow_templates_templates(id, name, description, kind 'job', parameters jsonb [{name, type ('identifier'|'table'|'string'|'int'|'date'), default, required}],
body jsonb (statements with ${param}), version, created_by). Seed 5: incremental load by watermark, dedupe latest per key, daily snapshot,
Iceberg maintenance (optimize, expire 7d), CTAS aggregate.
## API (/api/v1/workflow_templates)
CRUD /templates; POST /templates/{id}/preview {params} -> SQL; POST /templates/{id}/instantiate {params, name, team} -> jobs.create_job with template_id.
Identifiers validated; table params must exist; quote or ; in identifiers -> 422.
## UI (section Workflows, path 'workflows/templates')
Cards and generated form with live SQL preview.
## Acceptance
- [ ] 5 seeds; maintenance template yields a job for the table; bad identifiers 422; job records template_id.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

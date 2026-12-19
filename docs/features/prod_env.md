# prod_env: Second Trino environment (prod, reusable for UAT) for promotion demos

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | L / 4 |
| Low-hanging fruit | no |
| Depends on | [environments](environments.md), [infra_ops](infra_ops.md) |
| Depended on by | gateway_router |
| Sections | platform |

**Wishlist asks fulfilled:** Environment promotion; Live config rollout with automatic rollback

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `deploy/services/prod-env.yaml`
- `deploy/trino-prod/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Compose (profile prod; paths relative to deploy/)
trino-prod trinodb/trino:484 host 8081, 1G heap, node.environment=starkey_prod (ingest maps it to env 'prod' via env_map; verified that
context.environment is in every event), own dynamic catalog volume, same starkey entrypoint convention with its own deploy/trino-prod/etc
(HTTP listener to http://api:8700/api/v1/events/trino). iceberg-rest-prod 8182 warehouse s3://warehouse-prod; mc init creates the bucket.
Seed catalogs iceberg, tpch. Parameterised by PROD_ENV_NAME/PORT so a 'uat' copy can run (documented, not default).
One-shot init (curl image) POSTs /api/v1/environments/envs {name: prod, kind: prod, trino_url: http://trino-prod:8080}.
## Acceptance
- [ ] /v1/info on 8081 shows 484 + starkey_prod; dev table absent on prod; prod queries land with env='prod'; POST /query env=prod runs on prod; default stack unchanged with profile off.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# storage_bucket_usage: Object-store bucket usage trends and orphan-file estimates

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [storage_growth](storage_growth.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Storage growth trends

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/storage_bucket_usage/`
- `ui/src/features/storage_bucket_usage/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
storage_bucket_usage_samples(sampled_at, bucket, prefix, fqn null, object_count, total_bytes, truncated).
## Worker (daily + POST /sample)
boto3 to CONSOLE_S3_ENDPOINT with AWS env credentials, paginated list_objects_v2 per bucket. Map objects to tables by table LOCATION
(storage_growth_latest.location; REST tables live under <schema>/<table>-<uuid>, not fixed prefix depth); objects under no known location are
'unmapped/possible orphan'. Cap 1M objects -> truncated.
Orphan estimate per table = bytes under location - storage_growth_latest.total_bytes.
## API / UI
GET /series?bucket&prefix&days; GET /orphans (candidates + generated, not executed, ALTER TABLE ... EXECUTE remove_orphan_files(retention_threshold => '7d')).
UI 'observability/storage-buckets' (parent storage_growth).
## Acceptance
- [ ] Warehouse bytes within 1% of mc du; iceberg.demo.t mapped by location (MinIO integration test); truncated at cap; zero-difference prefixes excluded; boto3 stubbed in unit tests.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

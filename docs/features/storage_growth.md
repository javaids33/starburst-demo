# storage_growth: Storage growth trends per catalog/schema/table from Iceberg metadata

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | storage_bucket_usage |
| Sections | Observability |

**Wishlist asks fulfilled:** Storage growth trends

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/storage_growth/`
- `ui/src/features/storage_growth/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
storage_growth_samples(sampled_at, catalog, schema_name, table_name, total_bytes, file_count, record_count, snapshot_count, small_file_count, location,
PK(sampled_at, catalog, schema_name, table_name)). View storage_growth_latest.
## Worker (hourly STARKEY_STORAGE_SAMPLE_MINUTES + POST /sample)
Per Iceberg table: sum(file_size_in_bytes), count(*), sum(record_count), count_if(file_size_in_bytes < 33554432) FROM "t$files";
count(*) FROM "t$snapshots"; location from "t$properties" (key 'location' or write path) for storage_bucket_usage.
Concurrency 4, 60s/table, cap 500 tables per run round-robin; skip views; failures do not abort. Samples > 90d reduced to daily.
## API (/api/v1/storage_growth)
GET /series?level=catalog|schema|table&catalog&schema&table&days=30; GET /top?by=bytes|growth_7d&limit=20 (growth null with < 2 samples); POST /sample.
## UI (section Observability, path 'observability/storage')
Area chart with level toggle and drill-down; top growers + small-file warnings; registerTableTab 'Storage' (iceberg only).
## Acceptance
- [ ] total_bytes == $files sum; schema series == sum of tables; growth after insert + resample; FakeTrino unit tests.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

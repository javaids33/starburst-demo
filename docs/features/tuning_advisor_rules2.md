# tuning_advisor_rules2: Tuning advisor rules R5-R9 (small files, JDBC pushdown, read/write ratio, snapshots, partition suggestions)

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [tuning_advisor](tuning_advisor.md) |
| Depended on by | none |
| Sections | Insights |

**Wishlist asks fulfilled:** Config tuning suggestions; RustLake prototype ideas (DAG scheduler, dbt-style transforms, query history, workload-type SQL router)

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/tuning_advisor/rules/r5_small_files.py`
- `api/console_api/features/tuning_advisor/rules/r6_jdbc.py`
- `api/console_api/features/tuning_advisor/rules/r7_rw_ratio.py`
- `api/console_api/features/tuning_advisor/rules/r8_snapshots.py`
- `api/console_api/features/tuning_advisor/rules/r9_partitioning.py`
- `api/console_api/features/tuning_advisor/rules/test_rules2.py`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

Rules in tuning_advisor's framework (RULE_ID + evaluate(ctx, window)):
R5 small files ($files avg < 32MB) -> optimize + target_max_file_size; R6 JDBC catalogs with large physical_input_bytes -> predicate pushdown /
system.query passthrough, pool sizes read from catalogs_admin.get_definition; R7 read/write ratio per catalog; R8 snapshot count > 100 -> expire_snapshots >= 7d;
R9 partition suggestions (Adaptive-Partitioning idea): columns most often in WHERE/JOIN predicates of query_events SQL (sqlglot) for an Iceberg table
vs its current partition spec and $partitions skew -> suggested partition transform (day(ts), bucket(n, k)). JVM/config.properties advice text only.
## Acceptance
- [ ] Each rule has firing and non-firing fixtures; R9 suggests day(orderdate) for a fixture filtering on orderdate ranges.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

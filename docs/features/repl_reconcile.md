# repl_reconcile: Replication reconciliation and hard-delete detection

| Field | Value |
| --- | --- |
| Wave | 4 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [repl_jobs](repl_jobs.md) |
| Depended on by | none |
| Sections | Workflows |

**Wishlist asks fulfilled:** Managed, incremental replication from other warehouses into Iceberg

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/repl_reconcile/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
repl_reconcile_runs(id, job_id, mode, source_count, target_count, missing_in_target, extra_in_target, extra_keys_sample jsonb, applied, ran_at, error);
repl_reconcile_settings(job_id pk, nightly bool).
## Modes (POST /run {job_id, mode: counts|keys, apply_deletes=false})
counts: count(*) and max(cursor) both sides. keys: row_key = concat_ws('|', CAST(pk1 AS varchar), ...) with NULL -> '\N' via coalesce;
h = from_big_endian_64(xxhash64(to_utf8(row_key))); bucket = bitwise_and(h, 255) (no abs overflow); per bucket compare count(*) and bitwise_xor_agg(h)
(both verified on 484; checksum() is varbinary and not summable); fetch keys only for differing buckets. Same cast rules both sides; record whether the
source side is pushed down. apply_deletes: DELETE FROM target WHERE pk IN extra keys, batches of 1000. PK columns only from the job, validated.
Optional nightly worker. GET /runs?job_id.
## Acceptance
- [ ] Source deletes reported as extra keys; apply_deletes removes exactly those, rerun zero drift; counts mode works without numeric PK; composite PK with NULL handled.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

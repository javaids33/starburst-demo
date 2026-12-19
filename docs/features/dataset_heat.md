# dataset_heat: Dataset heat, stale-data cleanup and safe drops

| Field | Value |
| --- | --- |
| Wave | 9 (shared-catalog demo) |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | api_core, api_events (hard). Optional: [storage_growth](storage_growth.md), [lineage](lineage.md), [managed_mv](managed_mv.md), [import_dbt](import_dbt.md), [impact_analysis](impact_analysis.md), [gov_tags](gov_tags.md), [notify](notify.md), [cost_model](cost_model.md), [freshness](freshness.md), `releases` (planned-release feature, name and contract below) |
| Depended on by | none |
| Sections | Observability (nested under `obs_dashboard`, path `observability/heat`) |

**Persona:** one platform engineer runs a single Trino/Starburst instance with a shared catalog of 1000+ ETL'd tables, dbt models, managed MVs and
federated tables, read by many teams through many tools. They need to see where traffic goes, which datasets are dead weight, and clean up without
breaking anyone.

**Owns paths** (edit nothing else):

- `api/console_api/features/dataset_heat/`
- `ui/src/features/dataset_heat/`
- `api/tests_acceptance/test_s9_dataset_heat.py`

Follows the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task).

## Data flow

1. **Rollup (worker, 15 s).** `core.watermark.batch(ctx, 'dataset_heat', limit=2000)` drains completed, non-internal `query_events`
   and folds them into `dataset_heat_daily(fqn, day, user_name, tool, reads, writes, last_read_at, last_write_at, last_seq)`.
   - A *read* is each table in `input_tables` or `tables` of a query (views appear only in `tables`), once per query, any state. A *write* is `output_table` of a FINISHED query.
   - `tool` is the lowercased `source` (fallback: user agent); every `console-*` source folds into `console`.
   - `system`/`jmx` catalogs and `information_schema` are skipped; `t$meta` suffixes are stripped; a managed MV's physical `mv__vN` folds into the MV's own fqn.
   - The rollup **outlives `query_events` retention** (default 30 days): counts are kept for 400 days. Idempotent: a stored row only accepts a batch whose
     lowest `completed_seq` is above its `last_seq` (a replay of the same batch is a no-op).
2. **Inventory (worker, every `inventory_minutes`, default 30).** `information_schema.tables` of every catalog not in `exclude_catalogs`
   (`system, jmx, tpch, tpcds, memory, postgres`), source `console-internal`, into `dataset_heat_objects` so never-read objects are listed. Managed-MV physical versions are hidden.
   Objects that disappear are flagged `present=false`, including every object of a catalog that was dropped or is now excluded; reads of an inventoried catalog's absent object are dropped from the listing.
3. **Read model** (`service.build_rows`, per request, no cache): rollup windows + inventory + optional sources below. Each optional source degrades to "unknown"
   and is reported in `sources` (`GET /overview`).

| Field | Source |
| --- | --- |
| reads 7/30/90 d, users, tools, last read/write | `dataset_heat_daily` (calendar-day windows, `current_date - N`) |
| storage bytes | `storage_growth_latest` (an MV uses its live `name__vN` table); views are 0 |
| kind `table`/`view`/`mv`, origin `native`/`dbt`/`mv`/`federated` | inventory, `managed_mv_defs`, `import_dbt_batches.created.mvs`, tool `dbt` writing it; federated = catalog in `federated_catalogs` or a non-lake connector |
| last write | greatest of rollup writes and `freshness_tables.last_data_change_at` |
| owner, team, tags | `gov_tags_contacts` / `gov_tags_tags`, closest ancestor wins (object, schema, catalog); an MV's own owner wins |
| downstream dependents | `lineage_edges` (non-stale) plus `managed_mv_defs.depends_on` |
| registered consumers | `impact_analysis` service `match_consumers(user, tool, [])` over the (user, tool) pairs that read the object |
| rebuild cost | `cost_model_query` joined to `query_events.output_table`, 30 days |

## Heat rating (thresholds are config, see `GET/PUT /config`)

Evaluated top to bottom; first match wins. `idle` = days since last read.

| Rating | Rule | Default |
| --- | --- | --- |
| hot | reads in last 7 days >= `hot_reads_7d` | 25 |
| warm | reads in last 30 days >= `warm_reads_30d` | 5 |
| cool | `idle <= cool_days` | 30 |
| cold | `idle <= cold_days` | 90 |
| dormant | idle beyond `cold_days`, or never read while the usage history already covers `cold_days` | |

Honesty rule: a never-read object when the history is shorter than `cold_days` is only `cold`, marked `history_limited` (UI shows `cold*`), and its
idle time for cleanup is "at least the observed history". The overview and cleanup pages warn when the history is shorter than the window.
`pipeline_only` = every tool that read it in 30 days is in `pipeline_tools` (`dbt, airflow, dagster, spark, console`).

## Cleanup candidates and the safety check

Candidate: effective idle days >= X (`?idle_days=`, default `idle_days` = 60). Blockers:

| Blocker | Severity | When |
| --- | --- | --- |
| `dependents` | hard | a downstream dependent (lineage or MV `depends_on`) that is not itself idle >= X (unknown dependents count as live) |
| `feeds_mv` | hard | one of those live dependents is a managed MV |
| `written_recently` | hard | last write < `write_grace_days` (7) |
| `registered_consumer` | hard | an impact_analysis consumer read it within `consumer_lookback_days` (365) |
| `keep_tag` | hard | tag in `keep_tags` (`keep, critical, do_not_delete, retain`) truthy, or `tier` in `keep_tier_values` (inherited from schema/catalog) |
| `dependents_idle` | soft | dependents exist but are all idle: drop them together |
| `drop_scheduled`, `certified`, `pipeline_reads` | soft | warnings |

`safe` = no hard blocker. Default sort `safe`: clean safe rows, then safe with warnings, then blocked; by bytes then idle days. Summary: candidates, safe, blocked,
reclaimable bytes (safe rows), reclaim `$`/month (`storage_usd_per_gb_month`, default 0.023; currency from `cost_model_pricing`), and 30-day rebuild spend from cost_model rates.

## Actions (`POST /actions`)

| Action | Effect | Who |
| --- | --- | --- |
| `deprecate` / `undeprecate` | gov_tags `lifecycle=deprecated`, `deprecated_on`, `deprecated_reason` (or remove them) | any user |
| `keep` | gov_tags `keep=true` (exempts; clears deprecated/scheduled state) | any user |
| `notify` | `notify.send(kind='dataset_heat.cleanup', fqn=...)`: routed to the owner by the object's contacts | any user |
| `schedule_drop` | re-runs the safety check; refuses objects with hard blockers (admin may `force`); creates one planned release when the `releases` service is registered, then tags `lifecycle=scheduled_drop`, `drop_planned_for`. **Never drops anything itself.** | admin |

Optional `releases` contract (registry service `releases`): `async create_planned(*, title, description, planned_for: date, items: list[dict], created_by) -> dict`
returning a dict with `id`. Items: `{type: drop_table|drop_view|drop_mv, fqn, sql}` (`sql` is null for an MV). Without it the action is `mode: "tag_only"`.
Every action is logged in `dataset_heat_actions` (shown on the object detail).

## API (`/api/v1/dataset_heat`)

| Route | Notes |
| --- | --- |
| `GET /overview` | counts and bytes per rating, kinds, origins, per-schema heat grid (`by_schema[].cells`), top hot, thresholds, history days, source availability |
| `GET /datasets` | filters `rating` (comma list), `schema`, `catalog`, `kind`, `origin`, `owner` (owner or team substring), `q`, `min_idle_days`; `sort` (`reads_30d` default, `reads_7d`, `reads_90d`, `size`, `idle`, `rating`, `users`, `name`), `order`, `limit` (<= 5000), `offset`; `{items, total, history_days}` |
| `GET /datasets/{fqn}` | detail: 90-day reads/day, top users and tools, dependents with their heat, blockers, action history |
| `GET /cleanup` | `idle_days`, `min_bytes`, `safe_only`, `sort` (`safe`, `bytes`, `idle`, `cost`, `name`), `q`, `schema`, `limit`; `{items, total, summary}` |
| `POST /actions` | `{action, fqns[], note?, planned_for?, force?}` -> `{results[], release, mode}`; schedule_drop and force are admin only (403) |
| `GET /config`, `PUT /config` (admin) | thresholds and policy; invalid or inconsistent values (cool_days > cold_days) are 422 |
| `POST /refresh` (admin) | roll up pending events and refresh the inventory now |

Registry: `service/dataset_heat` (`rating(fqn)`), registered in `on_startup` (needs adding to api_core.md's Registry index).

## UI (`/observability/heat`, tabs Overview, Datasets, Cleanup candidates; `?tab=` is honoured)

- Overview: five rating tiles (count, storage, share; click to filter), threshold legend, **heat grid** (one square per object, grouped by schema, hottest first;
  click a square for the detail drawer, a schema name to list it), hottest bars, history warning.
- Datasets: filter bar (heat, schema, kind, origin, owner or team, name, **days since last read >= X**), sortable table with reads 7/30/90, users, tools, last read/write, size, owner, status.
- Cleanup: "No reads in the last X days" input, sort (safe first, largest, idle longest, most expensive), safe-only toggle, tiles (candidates, safe, blocked, reclaimable, $ saved per month, rebuild spend),
  per-row blocker badges (hover for the reason), checkbox selection with "Select all safe", **Mark deprecated**, **Notify owner**, **Keep**, **Schedule drop** (date picker; only safe rows).

## Known limits

- Usage history only goes back as far as the rollup has been running or the events were retained. Run the API with `CONSOLE_EVENT_RETENTION_DAYS=200` before seeding a 90-day backfill.
- Storage comes from `storage_growth` samples (hourly, 500 tables per pass); unsampled objects show no size and add 0 to reclaim.
- A crash between the upsert and the watermark advance can drop (never double count) events that arrived in between.
- Cross-feature reads: `gov_tags_contacts`/`gov_tags_tags`, `lineage_edges`, `managed_mv_defs`, `import_dbt_batches`, `freshness_tables`, `storage_growth_latest`, `cost_model_query`, `cost_model_pricing`
  are read-only bulk SELECTs (a per-object service call would be 1000+ round trips); each is optional and tolerated missing. Writes go only through the `gov_tags`, `notify` and `releases` services.

## Acceptance

- [x] Unit tests (FakeDb/FakeTrino) and a real-Postgres test (`test_pg.py`, `CONSOLE_TEST_DATABASE_URL`) for rating thresholds, rollup idempotency, windows, filters, blockers, actions, permissions.
- [ ] Live: `api/tests_acceptance/test_s9_dataset_heat.py` (after rebuild + seed): overview rates 1000+ objects, 40+ idle `_legacy` objects, safe-first sort, deprecate / notify / schedule_drop round trip with cleanup, blocked drop refused, non-admin 403, thresholds editable.

## Definition of done

- [x] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Integrator: rebuild api + ui, set `CONSOLE_EVENT_RETENTION_DAYS=200`, run the acceptance file.

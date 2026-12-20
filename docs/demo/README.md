# Trino Console demo video

[trino-console-demo.mp4](trino-console-demo.mp4) (12:54, 1280x800, H.264). Recorded on 19 and 20 Dec 2026 with a headless Chromium (Playwright) against the running stack on the stock `trinodb/trino:484` image. Every caption was checked against the page it sits on; numbers in the chapter 4 to 6 captions are read from the screen while recording. The break and the fix were applied live between chapters 2 and 3 with `scripts/scenario/acme_retail.py`.

| Time | Chapter | What it shows |
| --- | --- | --- |
| 0:00 | 1. Healthy pipeline | A query in the editor; the `acme_daily_revenue` DAG (land, staging, 4 MVs, then `exec_kpi` held until all 4 are fresh); a healthy run and its Gantt; the five Acme MVs, all Trustworthy; the calendar filtered to DAGs; automatic lineage; "last refreshed" on the table page; chargeback: cost per team against budget, idle capacity spread across teams, the platform team behind "Real users only", and a drill-down into finance. |
| 1:53 | 2. Break and debug | `acctbal` is renamed upstream. An incident is routed to data-eng; `supplier_scorecard` fails and `exec_kpi` is held with its reason; Trino's exact error; the failed MV keeps serving its last good version; broken-flows lineage; SLA breach and health score; the finance subscriber's alerts. |
| 3:13 | 3. Recovery | The column is renamed back and **Retry failed** re-runs only the failed and held nodes; `exec_kpi` is fresh again; no Acme incident is left open. |
| 3:46 | 4. Running a shared catalog | The 1,000+ object shared catalog (24 raw, stg and mart schemas) with facets and heat; dbt models as the `shared_dbt_nightly` DAG; direct connections with pushdown verdicts and source load; dataset heat, per-object traffic and cleanup candidates with safety blockers; MV trust verdicts and "next refresh in"; MV cron schedules on the calendar; catalog as code (drift, diff, commit, history); planned releases with plan, impact, diff and rollback, also on the calendar; join suggestions from other people's usage and "How others use this". |
| 8:53 | 5. Operating the platform | Platform metrics over 30 days, all four tabs: query plane (failures and error codes, queue wait p50/p95/p99, planning vs execution, cost by team, scan efficiency, write footprint, table heat, view usage, repeated queries, clients and drivers, memory), capacity plane (seeded history, flagged), governance and platform, cross-plane. |
| 11:59 | 6. Protections | Risky SQL flagged before it runs; write grants per team; PII read tracking; a canary catalog rollout that rolled back automatically on errors; Starkey sidecar pods; closing card. |

Waits that take longer than a viewer should sit through (the catalog-as-code drift check and the export, 25 to 80 seconds each on 1,131 objects) are cut out of chapter 4; the captions say so.

## Checklist: shared-catalog items

| # | Item | Where |
| --- | --- | --- |
| 1 | MV cron schedules on the calendar (day view, type "mv"; then all types with `shared_dbt_nightly` at 03:00) | 6:04 to 6:21 |
| 2 | Catalog as code: clean baseline, ALTER outside a release, drift banner, diff (unified and side by side), export and commit, compare a commit with its parent | 6:21 to 7:26 |
| 3 | Planned release #2 (plan, impact with owners and consumers, diff), applied release #1 with its rollback step, release on the calendar | 7:26 to 8:17 |
| 4 | MV trust column and the `mv_revenue_15m` header with next refresh, refresh history | 5:39 to 6:04 |
| 5 | Dataset heat: tiles and heat grid, per-object reads/users/tools, cleanup candidates at 90 days with blockers and actions | 4:49 to 5:39 |
| 6 | Shared catalog at scale: `iceberg.sales_mart` grid and facets, dbt DAG, direct connections and pushdown, catalog probes and pulled rows | 3:54 to 4:49 |
| 7 | Join suggestion "used by N people - M queries" on Ctrl+Space, then "How others use this" | 8:17 to 8:53 |
| 8 | Chargeback by team with budgets, idle capacity, "Real users only", drill-down | 1:19 to 1:53 |
| 9 | Platform metrics (chapter 5) | 8:53 to 11:59 |

Known gaps shown as they are: this demo Trino runs without access control, so the access-denied and denied-then-retried cards only hold acceptance-test events (the caption says so), and some acceptance-test users appear in the per-user tables of the platform metrics. Chapters 2 and 3 were recorded before the test-data cleanup, so the catalog tree there still lists `accept_*` schemas.

## Re-record it

```bash
scripts/tc.sh up && scripts/tc.sh seed --demo
python scripts/scenario/acme_retail.py setup && python scripts/scenario/acme_retail.py run
# Record each chapter with scripts/scenario/record_demo.js <A|B|C|D|E|F> inside the mcp/playwright image on the
# trino-console_default network, with the work dir (params.json, raw/) mounted at /work:
#   A healthy (run `acme_retail.py run` just before, so the 10-minute SLA on supplier_scorecard is met),
#   `acme_retail.py break`, B, `acme_retail.py fix`, C, E, F, D.
# Chapter E runs an ALTER and a catalog-as-code commit: afterwards drop iceberg.finance_raw.customer_daily.demo_col2
# and point the catalog-git ref back at the baseline. It also marks long waits with a magenta 12x12 square in the
# top-left corner; cut those frames (ffmpeg select) before joining.
# Join A, B, C, E, F, D with the ffmpeg concat filter (libx264, CRF 23, yuv420p, +faststart).
```

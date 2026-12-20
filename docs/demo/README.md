# Trino Console demo video

[trino-console-demo.mp4](trino-console-demo.mp4) (13:32, 1280x800, H.264). Recorded on 19 and 20 Dec 2026 with a headless Chromium (Playwright) against the running stack on the stock `trinodb/trino:484` image. Every caption was checked against the page it sits on; numbers in the captions of chapters 2 to 6 are read from the screen while recording. The break and the fix were applied live between chapters 2 and 3 with `scripts/scenario/acme_retail.py`. Chapters 2, 3 and 5 and the dataset-heat scene of chapter 4 were recorded again on 20 Dec, after the test-data cleanup.

| Time | Chapter | What it shows |
| --- | --- | --- |
| 0:00 | 1. Healthy pipeline | A query in the editor; the `acme_daily_revenue` DAG (land, staging, 4 MVs, then `exec_kpi` held until all 4 are fresh); a healthy run and its Gantt; the five Acme MVs, all Trustworthy; the calendar filtered to DAGs; automatic lineage; "last refreshed" on the table page; chargeback: cost per team against budget, idle capacity spread across teams, the platform team behind "Real users only", and a drill-down into finance. |
| 1:53 | 2. Break and debug | `acctbal` is renamed upstream. The incidents list filtered to `iceberg.acme` shows the failed write, the failed runs, the MV refresh failure and the SLA breach, all routed to data-eng (By team); `supplier_scorecard` fails and `exec_kpi` is held, and its node explains the hold; Trino's exact error; the failed MV keeps serving its last good version; broken-flows lineage; SLA breach and health score; the finance subscriber's alerts. |
| 3:21 | 3. Recovery | The column is renamed back and **Retry failed** re-runs only the failed and held nodes; `exec_kpi` is fresh again; no Acme incident is left open, and the resolved ones stay in the history. |
| 4:02 | 4. Running a shared catalog | The 1,000+ object shared catalog (24 raw, stg and mart schemas) with facets and heat; dbt models as the `shared_dbt_nightly` DAG; direct connections with pushdown verdicts and source load; dataset heat (1,096 tables, views and MVs, no system or metadata tables), per-object traffic and cleanup candidates with safety blockers; MV trust verdicts and "next refresh in"; MV cron schedules on the calendar; catalog as code (drift, diff, commit, history); planned releases with plan, impact, diff and rollback, also on the calendar; join suggestions from other people's usage and "How others use this". |
| 9:19 | 5. Operating the platform | Platform metrics over 30 days, all four tabs: query plane (failures and error codes, queue wait p50/p95/p99, planning vs execution, cost by team, scan efficiency, write footprint, table heat, view usage, repeated queries, clients and drivers, memory), capacity plane (seeded history, flagged), governance and platform (access denials: 14 console refusals from 13 users, 0 denied Trino queries; who was denied and where), cross-plane (denied, then retried: 7 of 14 retried, 6 then succeeded). |
| 12:37 | 6. Protections | Risky SQL flagged before it runs; write grants per team; PII read tracking; a canary catalog rollout that rolled back automatically on errors; Starkey sidecar pods; closing card. |

Waits that take longer than a viewer should sit through (the catalog-as-code drift check and the export, 25 to 80 seconds each on 1,131 objects) are cut out of chapter 4; the captions say so.

## Checklist: shared-catalog items

| # | Item | Where |
| --- | --- | --- |
| 1 | MV cron schedules on the calendar (day view, type "mv"; then all types with `shared_dbt_nightly` at 03:00) | 6:30 to 6:47 |
| 2 | Catalog as code: clean baseline, ALTER outside a release, drift banner, diff (unified and side by side), export and commit, compare a commit with its parent | 6:47 to 7:52 |
| 3 | Planned release #2 (plan, impact with owners and consumers, diff), applied release #1 with its rollback step, release on the calendar | 7:52 to 8:43 |
| 4 | MV trust column and the `mv_revenue_15m` header with next refresh, refresh history | 6:05 to 6:30 |
| 5 | Dataset heat: tiles and heat grid, per-object reads/users/tools, cleanup candidates at the default 60 idle days (114, none safe yet: every one was written within the 7-day write grace when the demo was seeded), blockers and actions | 5:06 to 6:05 |
| 6 | Shared catalog at scale: `iceberg.sales_mart` grid and facets, dbt DAG, direct connections and pushdown, catalog probes and pulled rows | 4:11 to 5:06 |
| 7 | Join suggestion "used by N people - M queries" on Ctrl+Space, then "How others use this" | 8:43 to 9:19 |
| 8 | Chargeback by team with budgets, idle capacity, "Real users only", drill-down | 1:19 to 1:53 |
| 9 | Platform metrics (chapter 5), with the access denials and denied-then-retried cards | 9:19 to 12:37 |

Shown as they are: this demo Trino runs without access control, so the access-denied cards count the console's own refusals (API 403s and writes outside a team's grants) and 0 denied Trino queries; the capacity-plane cards include seeded (simulated) history and say so. The release scenes in chapter 4 were recorded while release #2 ("Q1 reporting refresh") was due on 20 Dec 06:00 UTC, which is what the captions and the calendar show; it has since been moved to 27 Dec 06:00 UTC.

## Re-record it

```bash
scripts/tc.sh up && scripts/tc.sh seed --demo
python scripts/seed/cleanup_test_data.py --apply      # no acceptance-test users, objects or events on screen
python scripts/scenario/acme_retail.py setup && python scripts/scenario/acme_retail.py run
# Record each chapter with scripts/scenario/record_demo.js <A|B|C|D|E|F|H> inside the mcp/playwright image on the
# trino-console_default network, with the work dir (params.json, raw/) mounted at /work:
#   A healthy (run `acme_retail.py run` just before, so the 10-minute SLA on supplier_scorecard is met),
#   `acme_retail.py break` (put its failed run and failed job run ids in params.json), wait until the
#   supplier_scorecard max-age SLA is breached and the alerts went out (`acme_retail.py status`, about 10 minutes),
#   B, `acme_retail.py fix`, wait until no Acme incident is open, C, E, F, D.
# Chapter E runs an ALTER and a catalog-as-code commit: afterwards drop iceberg.finance_raw.customer_daily.demo_col2
# and point the catalog-git ref back at the baseline. It also marks long waits with a magenta 12x12 square in the
# top-left corner; cut those frames (ffmpeg select) before joining.
# H is chapter E's dataset-heat scene on its own, between two magenta markers, for replacing that scene in an
# existing E without recording the rest again.
# Join A, B, C, E, F, D with the ffmpeg concat filter (libx264, CRF 23, yuv420p, +faststart).
```

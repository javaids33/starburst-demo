# Trino Console demo video

[trino-console-demo.mp4](trino-console-demo.mp4) (4:07, 1280x800). Recorded on 19 Dec 2026 with a headless Chromium (Playwright) against the running stack on the stock `trinodb/trino:484` image. The break and the fix were applied live between chapters with `scripts/scenario/acme_retail.py`.

| Time | Chapter | What it shows |
| --- | --- | --- |
| 0:00 | Healthy pipeline | A query in the editor; the `acme_daily_revenue` DAG (land, staging, 4 MVs, then `exec_kpi` held until all 4 are fresh); a healthy run and its Gantt; the managed MVs; the 06:00 schedule on the calendar; automatic lineage; "last refreshed" on the table page; chargeback by team. |
| 1:21 | Break and debug | `acctbal` is renamed upstream. An incident is routed to data-eng; `supplier_scorecard` fails and `exec_kpi` is held with its reason; Trino's exact error; the failed MV keeps serving its last good version; broken-flows lineage; SLA breach and health score; the finance subscriber's alerts. |
| 2:42 | Recovery | The column is renamed back and **Retry failed** re-runs only the failed and held nodes; `exec_kpi` is fresh again; no Acme incident is left open. |
| 3:14 | Protections | Risky SQL flagged before it runs; write grants per team; PII read tracking; canary catalog rollouts with automatic rollback; Starkey sidecar pods. |

## Re-record it

```bash
scripts/tc.sh up && scripts/tc.sh seed --demo
python scripts/scenario/acme_retail.py setup && python scripts/scenario/acme_retail.py run
# record each chapter with scripts/scenario/record_demo.js (A healthy, then `acme_retail.py break`, B,
# then `acme_retail.py fix`, C, D) inside the mcr/mcp playwright image on the trino-console_default network,
# then join the four .webm files with ffmpeg (concat filter, libx264).
```

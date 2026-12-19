# Trino Console

An open, Starburst-style web console and control plane for the stock `trinodb/trino:484` image: SQL DAGs and managed materialized views, freshness SLAs and failure subscriptions, lineage, cost chargeback, workload intelligence, environment promotion, live catalog rollout and governance tags. No Trino fork and no plugins: it uses Trino's event listener, dynamic catalogs and client API.

**Watch the 4-minute demo:** [trino-console-demo.mp4](https://github.com/javaids33/starburst-demo/raw/main/docs/demo/trino-console-demo.mp4) (opens or downloads the video; chapters in [docs/demo](docs/demo/README.md))

`sidecar/` is **Starkey**, the app sidecar: a local DuckDB on localhost with a read-only or read-write connection to Starburst/Trino ([javaids33/starkey](https://github.com/javaids33/starkey)).

## Run it

```bash
scripts/tc.sh up             # minio, iceberg-rest, trino 484, postgres, api, ui
scripts/tc.sh seed --demo    # warehouse, demo teams, tags, SLAs, jobs, DAG, MVs
```

| Service | URL |
| --- | --- |
| Trino Console | http://localhost:3000 |
| API docs | http://localhost:8700/docs |
| Trino | http://localhost:8080 |

More: [CLAUDE.md](CLAUDE.md) (layout and conventions), [docs/wishlist.md](docs/wishlist.md) (what it set out to build), [docs/PLAN.md](docs/PLAN.md) (tasks and status).

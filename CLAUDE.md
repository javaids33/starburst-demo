# Trino Console

Trino Console is an open, Starburst-style web console and control plane built on **public Trino (trinodb/trino:484)**. It closes the gaps in [docs/wishlist.md](docs/wishlist.md): SQL DAGs, freshness and failure subscriptions, cost chargeback, workload intelligence, environment promotion, live config and governance tags, through a FastAPI control plane (`console_api`) and a React web UI.

**Starkey** is a separate project: the sidecar, a container that runs next to an application and gives it a local DuckDB on localhost plus a read-only or read-write connection to Starburst/Trino. It lives in `sidecar/` and is not part of the UI or the control plane. Trino Console only manages and observes Starkey pods (registry, policy, freshness, audit).

The work plan and task status live in [docs/PLAN.md](docs/PLAN.md). Each feature's spec is at `docs/features/<feature-id>.md`.

## Layout

```
deploy/compose.yaml        core stack: minio, iceberg-rest, trino, postgres, api, ui
deploy/services/*.yaml     optional extra services, one file per feature (never edit another feature's file)
deploy/trino/              Trino config (etc/ = node config, catalog-seed/ = initial catalogs)
api/                       control plane: Python 3.12, FastAPI, package `console_api`
  console_api/core/        shared code: settings, db, migrations, trino client, events bus, feature loader
  console_api/features/<feature_id>/   one directory per feature (see "Feature contract")
ui/                        web UI: React 18 + TypeScript + Vite
  src/shell/               app shell: nav, layout, api client, shared components
  src/features/<feature_id>/           one directory per feature
sidecar/                   Starkey, the sidecar (local DuckDB + read-only/read-write connection to
                           Starburst/Trino; package `starkey`, env `STARKEY_*`). Git subtree of the starkey repo
                           (local ../starkey, origin github.com/javaids33/starkey). Sync with
                           `git subtree pull|push --prefix=sidecar ../starkey main`.
scripts/tc.sh              wrapper: `scripts/tc.sh up|down|logs|ps|test` (adds every deploy/services/*.yaml)
```

## Feature contract (how parallel agents avoid conflicts)

A feature owns **only** its own directories. Do not edit another feature's files. The only shared files are under `api/console_api/core/`, `ui/src/shell/` and `deploy/compose.yaml`, and the foundation owns them. If you need a change there, keep it minimal and additive, and say so in your report.

**API feature** (`api/console_api/features/<feature_id>/`):
- `__init__.py` defines `FEATURE = Feature(id=..., title=..., router=router, migrations_dir=..., workers=[...])` (see `core/feature.py`). The loader discovers it automatically; no registration edits.
- `router.py`: `APIRouter`, mounted at `/api/v1/<feature_id>`.
- `migrations/NNN_name.sql`: Postgres DDL, applied once and in order. Prefix tables with the feature id, for example `dag_runs` for feature `dag`. Read other features' tables only through their documented views or API.
- `worker.py` (optional): `async def run(ctx)` loops for background work such as schedulers and pollers.
- `tests/test_*.py`: pytest. Unit tests mock Trino and the DB. Integration tests are marked `@pytest.mark.integration` and need the stack running.

**UI feature** (`ui/src/features/<feature_id>/`):
- `index.tsx` default-exports `{ id, title, section, path, icon, element }` (`FeatureModule` in `src/shell/types.ts`). The shell discovers it with `import.meta.glob`, so nav entries appear automatically.
- Sections: `Query`, `Data`, `Workflows`, `Observability`, `Insights`, `Governance`, `Admin`.
- Use `src/shell/api.ts` (`api.get/post/...`) for the control plane and `src/shell/trino.ts` to run SQL through the API.

## Conventions

- Talk to Trino from the API through `core/trino.py` only. The UI never calls Trino directly; it calls `/api/v1/query/...`.
- Query telemetry comes from Trino's **HTTP event listener**. Every query-created and query-completed event is posted to `POST /api/v1/events/trino` and stored in `query_events` by the core. Features read it (cost, workload, lineage, usage) instead of polling `system.runtime`.
- Python: type hints, `ruff`-clean, async FastAPI handlers, `psycopg` 3 (async pool in `core/db.py`). No ORMs.
- TypeScript: strict mode, function components, no `any` unless unavoidable. Charts use `recharts`; the SQL editor uses `@monaco-editor/react`.
- Visual style: a dense, professional data-tool UI in the spirit of the Starburst/Trino consoles, not a marketing page. Use the CSS variables in `ui/src/shell/theme.css`.
- Keep secrets out of git. Dev credentials (`admin/password` for MinIO, `console/console` for Postgres) are local-only defaults.
- Commit on your branch with a clear message. Feature and fix agents do not push; the orchestrator or integrator pushes `main` after a green `scripts/verify.sh` (the owner approved pushing after each green wave). Do not edit `docs/PLAN.md` status unless your task says to.

## Ports (host)

| Service | URL |
| --- | --- |
| Trino Console UI | http://localhost:3000 |
| Trino Console API | http://localhost:8700/docs |
| Trino | http://localhost:8080 (web UI at /ui, any username) |
| MinIO console | http://localhost:9001 (admin / password) |
| Iceberg REST | http://localhost:8181 |
| Postgres | localhost:5433 (console / console) |

## Running and testing

```bash
scripts/tc.sh up            # build + start everything
scripts/tc.sh test          # api unit tests + ui typecheck/build
docker compose -f deploy/compose.yaml exec trino trino   # Trino CLI
cd api && python -m pytest -q -m "not integration"
cd ui && npm run build
```

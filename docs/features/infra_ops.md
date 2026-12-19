# infra_ops: Compose hardening, Trino conf.d entrypoint, postgres reader catalog, sk.sh, verify.sh, alert sinks, sidecar sync

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | none |
| Depended on by | ci_github_actions, notify_api, source_dbs, metrics_export, resource_groups, marquez_lineage, prod_env, repl_cdc_infra |
| Sections | platform |

**Wishlist asks fulfilled:** Docker for additional services; Swarm verification after each wave; Sidecar subtree management

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `deploy/compose.yaml`
- `deploy/trino/etc/`
- `deploy/trino/catalog-seed/`
- `deploy/trino/bin/`
- `scripts/sk.sh`
- `scripts/verify.sh`
- `scripts/fix-postgres-catalog.sh`
- `deploy/services/alert-sink.yaml`
- `deploy/alert-sink/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Make the stack resilient and extensible, add always-on alert sinks, and give the orchestrator one verify command.
Sole owner of deploy/compose.yaml and deploy/trino/** (others extend via their own deploy/services/<id>.yaml).
Wave-0 acceptance is static (bash -n, compose config, sink tests); the full verify.sh run happens at the wave-0 gate.

## compose.yaml (minimal, additive)
- trino healthcheck: `trino --server localhost:8080 --user starkey-health --source starkey-healthcheck --execute 'SELECT 1'`
  (today it emits a trino-cli SELECT 1 every 5s into telemetry; api_events drops starkey-healthcheck).
- ui depends_on api service_healthy. Do NOT make trino depend on api (cycle); Trino events are lost while api is down
  (api_events reaper marks orphans UNKNOWN).
- Header comment: memory budget table (below).
- Trino conf.d: mount deploy/trino/etc as /etc/trino/base (ro), `entrypoint: /etc/trino/bin/starkey-entrypoint.sh`.
  The script writes /etc/trino/config.properties = base/config.properties + every /etc/trino/conf.d/*.properties,
  and sets `event-listener.config-files` to base/http-event-listener.properties plus every /etc/trino/listeners/*.properties,
  then execs /usr/lib/trino/bin/run-trino. Optional features add files by mounting into conf.d/ or listeners/ from
  their own service file (distinct target paths merge cleanly). Changes need a Trino restart (integrator).

## Postgres reader catalog
catalog-seed/postgres.properties uses connection-user=trino_reader (role created by api_core).
scripts/fix-postgres-catalog.sh (idempotent): after api is healthy, `DROP CATALOG IF EXISTS postgres` +
`CREATE CATALOG postgres USING postgresql WITH (connection-url 'jdbc:postgresql://postgres:5432/starkey', connection-user 'trino_reader', connection-password ...)`
for existing volumes. Acceptance: `SELECT * FROM postgres.starkey.core_schema_migrations` fails, starkey_public readable.

## deploy/services/alert-sink.yaml (no profile: always on, notify depends on it)
mailpit (axllent/mailpit pinned tag; SMTP 1025, UI 8025). webhook-sink: tiny FastAPI app in deploy/alert-sink/
(POST /hook/{channel} keeps last 500 in memory + jsonl on a volume; GET /messages?channel=; DELETE /messages), port 8099.
All paths in service files are relative to deploy/ (compose resolves -f paths against the first file's dir).

## scripts/sk.sh
Keep existing commands. Add: status (health per service); seed [--demo] (wait for Trino /v1/info AND api health,
run scripts/seed/*.py in order, then POST /api/v1/lineage/rescan when installed; --demo runs scripts/seed/demo_config.py
when present); verify (scripts/verify.sh "$@"); sidecar-sync pull|push (`git subtree pull|push --prefix=sidecar
"${SK_SIDECAR_REMOTE:-../starkey}" main`; push only by the orchestrator, once per wave); trino (CLI); psql;
up --profile X (passes profiles; warn when more than 2 optional profiles are enabled).
Lint (part of verify): reject `../` paths in deploy/services/*.yaml other than ../api and ../ui builds.

## scripts/verify.sh
bash, set -e, MSYS_NO_PATHCONV=1. Steps with PASS/FAIL lines: 1 compose ps core healthy; 2 GET :8700/api/v1/health 200,
/api/v1/features none failed; 3 api: ruff check, pytest -q -m 'not integration'; 4 ui: npm ci (if needed), typecheck,
lint, test, build; 5 trino select 1; 6 contract lint: each api feature dir has __init__.py with FEATURE and tests/,
router.py unless FEATURE.router is None; each ui feature dir has index.tsx; migration tables/views start with the
feature id or live in starkey_public; every registry.register name appears in docs/features/api_core.md 'Registry index';
admin-section features import require_admin; 7 (--integration) python scripts/smoke.py and pytest -m integration.
--json output; exit non-zero on any failure.

## Memory budget (document in compose header and docs/PLAN.md)
core: trino 3G heap (+1G), minio 0.3G, iceberg-rest 0.4G, postgres 0.3G, api 0.3G, ui 0.05G, sinks 0.1G ~= 5.5G.
Profiles: prod +2G, ai (ollama 7B) +6G, sources +0.8G, cdc +1.5G, marquez +1G, obs +0.5G, gateway +0.3G.

## Acceptance
- [ ] bash -n on scripts; `docker compose -f deploy/compose.yaml -f deploy/services/*.yaml config` valid.
- [ ] Trino restarts healthy with the entrypoint; a dummy conf.d file shows up in /etc/trino/config.properties.
- [ ] Healthcheck queries no longer appear as trino-cli in query_events (gate).
- [ ] POST /hook/test visible in /messages; mail to mailpit:1025 visible on :8025.
- [ ] verify.sh exits 0 on a healthy stack and non-zero when a feature lacks tests/ (gate).
- [ ] Sidecar workflow documented in your spec doc.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## Findings / implementation notes (infra_ops)

- The Trino 484 image has no `run-trino`, `grep` or `sed`; the entrypoint is pure sh and execs `/usr/lib/trino/bin/launcher run --etc-dir /etc/trino`. Compose uses `entrypoint: ["sh", "/etc/trino/bin/starkey-entrypoint.sh"]`. `*.sh` is pinned to LF (deploy/trino/bin/.gitattributes).
- Contract lint (verify step 6) is embedded in scripts/verify.sh (no separate file, to stay within owned paths).
- Alert sink unit tests: `cd deploy/alert-sink && python -m pytest -q test_app.py` (needs fastapi, httpx).
- `scripts/sk.sh lint` rejects `../` in deploy/services/*.yaml except `../api` and `../ui`; `up` runs it.

### Sidecar subtree workflow
`sidecar/` is a git subtree of the starkey repo. Agents never push or pull it. The orchestrator syncs once per wave:
`scripts/sk.sh sidecar-sync pull` (merge upstream into sidecar/) and `scripts/sk.sh sidecar-sync push` (publish sidecar/ changes), which run
`git subtree pull|push --prefix=sidecar "${SK_SIDECAR_REMOTE:-../starkey}" main`. Pull before push; resolve conflicts on the orchestrator branch.

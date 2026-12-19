# marquez_lineage: Optional Marquez with Trino OpenLineage listener

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 2 |
| Low-hanging fruit | no |
| Depends on | [lineage](lineage.md), [infra_ops](infra_ops.md), [connector_spikes](connector_spikes.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Visual dependency map

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `deploy/services/marquez.yaml`
- `deploy/trino/listeners-optional/`
- `api/starkey_api/features/marquez/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

Profile 'marquez' (deploy/services/marquez.yaml): marquez-api 5000/5001, marquez-web 3001, marquez-db. Mount
deploy/trino/listeners-optional/openlineage.properties into /etc/trino/listeners/ (infra_ops entrypoint adds it to event-listener.config-files;
keys from docs/spikes/connector_spikes.md). Trino restart required. Feature `marquez`: GET /status (reachability, link); lineage_ui may link out when installed.
## Acceptance
- [ ] Profile on: CTAS creates job + datasets in Marquez and the HTTP listener still delivers; profile off: stack unchanged; findings recorded in your spec doc.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

## Findings (marquez_lineage task)

- Verified on a throwaway project (`mq_task`, removed) with Marquez 0.50.0 + a throwaway Trino 484 using `deploy/trino/listeners-optional/openlineage.properties`: `CREATE TABLE memory.s.dst AS SELECT ... FROM memory.s.src` produced a Marquez job in namespace `starkey` (name = query id, COMPLETED) with input `memory.s.src` and output `memory.s.dst`. Datasets live in the dataset namespace `trino://trino:8080` (not the job namespace `starkey`). Marquez web 200 on :3001, API on :5000, admin :5001.
- The shared Trino was NOT restarted (task rules); the real stack's HTTP listener delivery with both listeners is by construction (entrypoint appends the file to `event-listener.config-files` after the HTTP listener) but not exercised live. Run `docker compose -f compose.yaml -f services/marquez.yaml --profile marquez up -d` then recreate trino to enable.
- Profile off: marquez.yaml is not passed to compose, so the stack is unchanged; `GET /api/v1/marquez/status` returns 200 `{installed:false}` rather than an error.
- Source `starkey-internal` queries are also emitted by Trino to Marquez (no listener-side filter exists); filter in Marquez.
- Env: STARKEY_MARQUEZ_URL, STARKEY_MARQUEZ_WEB_URL, STARKEY_MARQUEZ_NAMESPACE.

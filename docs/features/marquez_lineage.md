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

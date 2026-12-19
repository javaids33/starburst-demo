# connector_spikes: Spikes: ai-functions plugin, Delta/Unity (Databricks) access, OpenLineage keys

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 3 |
| Low-hanging fruit | no |
| Depends on | [trino_verify](trino_verify.md) |
| Depended on by | marquez_lineage |
| Sections | platform |

**Wishlist asks fulfilled:** NL to SQL on Trino; Connector that pushes work to Databricks serverless SQL; Visual dependency map

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `docs/spikes/connector_spikes.md`
- `deploy/trino/catalog-optional/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Report-only spikes that decide later scope. Use throwaway catalogs (CREATE CATALOG ..., DROP afterwards) and a temporary
ollama container if needed (docker run --rm on network trino-console_default). Never enable anything by default.

## 1 ai-functions (plugin present in 484)
Inspect /usr/lib/trino/plugin/ai-functions (docker cp + python zipfile). Find connector name and properties for an
OpenAI-compatible provider; CREATE CATALOG ai USING <name> WITH (...) against Ollama; try ai_analyze_sentiment,
ai_classify, ai_extract, ai_gen. Record runnable SQL, latency, cost risks; add deploy/trino/catalog-optional/ai.properties only if it works.
## 2 Databricks / Unity
delta-lake and lakehouse plugins are present. Determine whether a Unity Catalog REST/Iceberg endpoint or Delta on S3 can be
read (MinIO delta table written by Trino's delta-lake connector as stand-in). Conclude whether 'push work to Databricks
serverless SQL' needs a Java connector (deferred) or can be a repl_jobs source type via databricks-sql-connector.
## 3 OpenLineage
Property keys of the openlineage event listener on 484 (transport type/url, namespace) for marquez_lineage.

## Acceptance
- [ ] docs/spikes/connector_spikes.md has verified SQL or a clear not-working conclusion per item; no catalogs left behind.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

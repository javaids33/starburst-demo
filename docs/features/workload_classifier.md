# workload_classifier: Workload type breakdown: ad hoc / dashboard / workflow / prod app rules engine

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | chargeback_api, workload_impact, gateway_router |
| Sections | Insights |

**Wishlist asks fulfilled:** Workload type breakdown

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/workload_classifier/`
- `ui/src/features/workload_classifier/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
workload_classifier_rules(id, priority int, name, workload_type check in ('adhoc','dashboard','workflow','prod_app','unknown'),
match_field check in ('source','client_tag','client_info','user','user_agent','query_type'), match_op check in
('equals','prefix','regex','contains'), pattern, enabled, criticality default 'normal').
workload_classifier_query_class(query_id pk, workload_type, rule_id, app_name, classified_at).
View workload_classifier_v(query_id, workload_type, app_name, criticality, rule_id).
Seed rules (priority ascending = first match wins):
10 tag 'prod' -> prod_app (critical); 20 source prefix superset|tableau|metabase|grafana|powerbi|looker -> dashboard;
30 source/tag airflow|dbt|dagster -> workflow; 31 source prefix starkey-jobs|starkey-dags|starkey-managed_mv|starkey-quality_checks|starkey-repl -> workflow;
40 tag prefix 'app:' -> prod_app; 50 source trino-cli|starkey-editor|starkey-ui|jupyter|dbeaver -> adhoc; else unknown.
(So superset + app:x -> dashboard; superset + prod -> prod_app.) Internal rows are never classified (watermark excludes).
app_name: tag app:<x>, else clientInfo JSON 'app', else source.

## Worker
Watermark consumer 'workload_classifier' every 10s; first matching enabled rule; clientInfo parsed as JSON when possible.

## API (/api/v1/workload_classifier)
CRUD /rules (admin for writes); POST /rules/test {source, client_tags, user, client_info} -> rule (no writes);
POST /reclassify?days=7 (admin); GET /breakdown?group_by=type|user|app&since&bucket=hour|day -> [{bucket, key, queries, cpu_s, wall_s}];
GET /sources; GET /affected?table=fqn -> dashboard/prod_app apps reading it in 7d.

## UI (section Insights, path 'insights/workload-types')
Stacked bars by type over time; app table; rules drawer with test box; source discovery.

## Acceptance
- [ ] superset -> dashboard, trino-cli -> adhoc, tag airflow -> workflow, starkey-jobs -> workflow, superset+prod -> prod_app.
- [ ] Priority and disabled rules honoured; /test writes nothing; breakdown counts correct; unit tests regex/prefix/JSON/no-match.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

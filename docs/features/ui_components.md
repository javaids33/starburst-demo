# ui_components: UI component library: DataTable, charts, Monaco wrappers, DagView, CronInput, dialogs, formatters

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | none |
| Depended on by | query_editor, catalog_explorer, iceberg_metadata, cluster_overview, query_history, query_detail, jobs_ui, schedules, incidents, freshness, workload_classifier, cost_model, teams, gov_tags, usage, obs_dashboard, managed_mv_ui, notify_ui, chargeback_ui, anomalies, catalogs_admin_ui, environments, code_snippets, lineage_ui, gov_metadata_import, settings, pod_registry, sql_lint, gov_sensitive_reads, connector_health, storage_growth, user_profile, auth, refresh_history, iceberg_maintenance, workflow_templates, calendar, pod_config_builder, explorer_search, resource_groups, subscriptions, cost_alerts, bundle_export, gov_metadata_ui, gov_coverage, workflow_dashboard, storage_bucket_usage, business_logic, import_sql, import_dbt, import_airflow, workflow_ui, mv_groups, workflow_rbac, event_triggers, health_score, profile_to_check, gov_audience_flagging, tuning_advisor_ui, catalog_rollout_ui, bundle_import_ui, repl_ui, nl2sql_ui, nl2sql_eval, pod_fleet_ui, reliability_ui, bundle_tools |
| Sections | ui |

**Wishlist asks fulfilled:** Starburst/Galaxy-style web console; Visual workflow workbench; Visual dependency map

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/src/shell/components/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
Shared, typed, themed components so feature agents (many on haiku) assemble pages instead of building widgets.
Export everything from `ui/src/shell/components/index.ts`. Parallel with ui_shell (use its package.json superset; if it
has not merged, write code against the listed libraries and run tests after the gate merge).

## Components (props are the contract)
- DataTable (react-window): columns [{key, label, type?: 'text'|'number'|'bytes'|'duration'|'time', render?, width?}],
  rows, onRowClick?, height?, sortable (default), column resize, copy cell, CSV export, `serverPaging?: {total, page, pageSize, onPage}`.
- PageHeader {title, subtitle?, actions?}; Tabs {tabs:[{id,label,content}], value?, onChange?} (URL-synced option);
  StatusBadge {state} (query/run/incident states -> theme colors); StatTile {label, value, delta?, href?};
  KeyValueList; EmptyState; Spinner; ErrorState {error}; FilterBar {fields, value, onChange} (URL query-string sync helper `useUrlFilters`).
- Modal; ConfirmDialog {title, body, confirmText, typedName?}; Toast (useToast); Drawer.
- JsonViewer; SqlBlock (read-only Monaco); MonacoSql (editable, onRun Ctrl+Enter, markers prop); SqlDiff (Monaco DiffEditor).
- TimeSeriesChart {series, x, stacked?, kind: line|area|bar}; BarList; Sparkline; Heatmap {matrix 7x24}; Gantt {items:[{id,label,start,end,state}]}.
- DagView {nodes:[{id,label,kind?,state?,badges?}], edges:[{source,target,label?,dashed?}], direction 'LR'|'TB',
  onNodeClick?, editable?, onConnect?, highlight?: Set<string>} (reactflow 11 + dagre layout).
- CronInput {value, onChange, timezone?} with presets (hourly, daily at H, weekly, custom) and the next 5 run times
  computed by GET /api/v1/schedules/... is NOT required; show a human description only.
- FqnPicker {value, onChange, level: 'catalog'|'schema'|'table'|'column'} (lazy via runSql on system.metadata.catalogs / information_schema).
- Formatters (format.ts): fmtDuration(seconds), fmtBytes, fmtNumber, fmtUsd, RelativeTime.

## Acceptance
- [ ] DataTable renders 10k rows with < 200 DOM rows; sort/CSV covered by vitest.
- [ ] DagView lays out a diamond left-to-right (node x order asserted).
- [ ] ConfirmDialog with typedName blocks until the name is typed.
- [ ] All components use theme vars (lint test greps for hex colors).
- [ ] A storybook-like demo page is NOT needed; vitest per component.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

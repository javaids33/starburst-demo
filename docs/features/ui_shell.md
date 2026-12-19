# ui_shell: UI shell: Vite app, feature registry with lazy pages, nav groups, extension slots, API/Trino clients, nginx

| Field | Value |
| --- | --- |
| Wave | 0 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | none |
| Depended on by | query_editor, catalog_explorer, iceberg_metadata, cluster_overview, query_history, query_detail, jobs_ui, schedules, incidents, freshness, workload_classifier, cost_model, teams, gov_tags, usage, obs_dashboard, managed_mv_ui, notify_ui, chargeback_ui, anomalies, catalogs_admin_ui, environments, code_snippets, lineage_ui, gov_metadata_import, settings, pod_registry, sql_lint, gov_sensitive_reads, connector_health, storage_growth, user_profile, auth, refresh_history, iceberg_maintenance, workflow_templates, calendar, pod_config_builder, explorer_search, resource_groups, subscriptions, cost_alerts, bundle_export, gov_metadata_ui, gov_coverage, workflow_dashboard, storage_bucket_usage, business_logic, import_sql, import_dbt, import_airflow, workflow_ui, mv_groups, workflow_rbac, event_triggers, health_score, profile_to_check, gov_audience_flagging, tuning_advisor_ui, catalog_rollout_ui, bundle_import_ui, repl_ui, nl2sql_ui, nl2sql_eval, pod_fleet_ui, reliability_ui, bundle_tools |
| Sections | ui |

**Wishlist asks fulfilled:** Starburst/Galaxy-style web console

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `ui/package.json`
- `ui/package-lock.json`
- `ui/vite.config.ts`
- `ui/tsconfig.json`
- `ui/index.html`
- `ui/Dockerfile`
- `ui/nginx.conf`
- `ui/.eslintrc.cjs`
- `ui/vitest.config.ts`
- `ui/src/main.tsx`
- `ui/src/App.tsx`
- `ui/src/shell/types.ts`
- `ui/src/shell/registry.ts`
- `ui/src/shell/extensions.ts`
- `ui/src/shell/api.ts`
- `ui/src/shell/trino.ts`
- `ui/src/shell/theme.css`
- `ui/src/shell/layout/`
- `ui/src/shell/routes.ts`
- `ui/src/test/`
- `ui/src/features/welcome/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Goal
The shell every UI feature plugs into. Contracts below are FROZEN. Runs parallel with ui_components (which owns
ui/src/shell/components/); the shell must not import from components (keep Layout self-contained).
Service `ui` exists in compose (host 3000 -> container 80).

## Dependencies (SUPERSET; features never edit package.json)
react 18, react-dom, react-router-dom 6, @tanstack/react-query 5, recharts, @monaco-editor/react, monaco-editor,
react-window, reactflow 11, dagre, sql-formatter, js-yaml. Dev: typescript, vite 5, vitest, @testing-library/react,
@testing-library/user-event, jsdom, eslint (+ typescript-eslint, react-hooks), @types/*. Scripts: dev, build
(tsc --noEmit && vite build), typecheck, lint, test, size (fails if the entry chunk > 600KB gzip).

## src/shell/types.ts
FeatureModule {id; title; section: 'Query'|'Data'|'Workflows'|'Observability'|'Insights'|'Governance'|'Admin';
path (no leading slash; may end with '/*'); icon: string|ReactNode; element: ReactElement (use React.lazy pages);
order?; hidden?; parent?: string (id of the nav entry it nests under; shown as a sub-item, not top-level)}.
TableRef {catalog, schema, table}.

## registry.ts / routes.ts / App.tsx
`import.meta.glob('../features/*/index.tsx', {eager: true})`; validate default exports; invalid -> console.warn + skip.
index.tsx files must stay light: register extensions synchronously, pages via `lazy(() => import('./Page'))`.
App builds a route per module inside Suspense + ErrorBoundary; '/' -> /query when present; unknown -> NotFound.
routes.ts exports `findCollisions(modules)`: a static path that is matched by another module's param/wildcard route
(e.g. 'data/iceberg' vs 'data/:catalog') or duplicate paths -> collision. A vitest loads ALL real feature modules and fails on any collision.

## Layout
44px top bar: logo; topbar slot items; env badge (/api/v1/settings/public); theme toggle; 'Trino UI' link to
public_trino_url + '/ui'; user menu (localStorage 'console.user' in header mode; shows 'identity unverified' note;
in session mode shows user + logout). Collapsible sidebar, sections in fixed order, only top-level modules (no parent),
children listed under their parent; a test warns when top-level entries > 25. Ctrl+K command palette over all modules.

## api.ts
api.get<T>(path, params?), post, put, patch, del. Base '/api/v1'; header X-Console-User from localStorage.
Errors throw ApiError {status, message, body}. 401 in session mode -> navigate('/login').
`useFeatureInstalled(id)` (react-query over /api/v1/features, true only for status ok) is THE way to feature-detect.
`isNotInstalled(e)` (404) is only a fallback for missing routes.

## trino.ts
`runSql(sql, {catalog, schema, maxRows, source, clientTags, env, session})` -> {queryId, columns, rows, error, state};
loops POST /query then results?token until maxRows. env defaults to localStorage 'console.env'; session merges every
registered session provider (later explicit opts win). `cancelQuery(id)`, `useSql(sql, opts)`,
`openInEditor(navigate, sql, {catalog, schema})` -> /query?sql=<enc>&catalog=&schema=.

## extensions.ts (additive registration at import time)
- registerTableTab({id, label, order, when(t: TableRef & {connector}), Component}); getTableTabs(t)
- registerTableBadge({id, Component: ({table}) => node}); getTableBadges()
- registerEditorAction({id, label, run(ctx)}) with ctx = {sql, selection, catalog, schema, setMarkers(markers[]), openPanel(title, node), insertText(text)}; getEditorActions()
- registerTopbarItem({id, order, Component}); registerCompletionSource({id, provide(ctx) => Promise<Item[]>})
- registerFeaturePanel(slot, {id, Component}); getFeaturePanels(slot). Canonical SLOTS: 'table.sidebar' (host catalog_explorer),
  'query.detail' (query_detail), 'mv.detail' (managed_mv_ui), 'workflow.history' (workflow_ui), 'dag.run' (workflow_ui).
- registerSessionProvider(id, () => Record<string,string>)
- `<TableExtensionsView table connector />` renders badges + registered tabs; catalog_explorer embeds it and
  tab-registering features test against it (no dependency on catalog_explorer).

## theme.css
Vars --bg, --bg-elev, --bg-sunken, --border, --text, --text-muted, --accent, --success, --warn, --danger, --info,
--font-sans, --font-mono, --row-h: 28px. [data-theme] light/dark; default prefers-color-scheme; choice persisted.
Dense data-tool styling; no hex in components.

## Lint
eslint no-restricted-imports: a feature may not import another feature (`../<other>/*`); cross-feature only via
shell/extensions and HTTP. No `any` (warn).

## Docker / nginx
Multi-stage node:20 -> nginx:1.27. `location /api/` -> http://api:8700, proxy_read_timeout 300s, proxy_buffering off,
client_max_body_size 50m, `proxy_redirect off`; SPA fallback try_files; gzip on.

## Placeholder
features/welcome (section Query, path 'welcome', hidden when another Query module exists).

## Acceptance
- [ ] npm run build, typecheck, lint, test, size pass; docker compose build ui succeeds.
- [ ] localhost:3000 loads; curl localhost:3000/api/v1/health returns API JSON; /api/v1/features/ does not 307 to an internal host.
- [ ] Adding features/foo/index.tsx shows 'foo' in nav (mocked glob); a module with parent nests under it.
- [ ] Collision test fails for {'data/:catalog/*', 'data/iceberg'} and passes for the real modules.
- [ ] Theme persists; unknown deep link -> NotFound; Ctrl+K navigates.
- [ ] Extension registries + session providers + TableExtensionsView covered by vitest; api.get 404 throws ApiError(404).

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

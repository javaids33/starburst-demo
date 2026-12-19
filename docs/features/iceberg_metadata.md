# iceberg_metadata: Iceberg metadata browser (snapshots, files, partitions, history, manifests, refs, properties) with summary

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | haiku |
| Effort / impact | M / 4 |
| Low-hanging fruit | yes |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | none |
| Sections | Data |

**Wishlist asks fulfilled:** Iceberg metadata UI

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/iceberg_metadata/`
- `ui/src/features/iceberg_metadata/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## API (/api/v1/iceberg_metadata)
- GET /{c}/{s}/{t}/{kind}?limit=200(max 1000)&offset= kind allowlist: snapshots, history, files, partitions, manifests, refs,
  properties, metadata_log_entries, entries (core.sqlsafe.meta_table). Order snapshots/history by committed_at/made_current_at desc,
  files by file_size_in_bytes desc. -> {columns, rows}. Non-Iceberg -> 404; bad ident/kind -> 400.
- GET /{c}/{s}/{t}/summary -> {snapshot_count, last_commit_at, last_data_commit_at (operation in append|overwrite|delete),
  total_files, total_bytes, total_records, avg_file_bytes, small_files (<32MB), partitions}.
- GET /{c}/{s}/{t}/snapshots/{id}/diff?against= -> compare summary maps.
Source 'starkey-internal'.

## UI
- registerTableTab({id:'iceberg', label:'Iceberg', order:50, when: connector=='iceberg'}): summary card + sub-tab per kind.
  Snapshots: bar chart of added-records + 'Query as of' (openInEditor SELECT * FROM t FOR VERSION AS OF <id> LIMIT 100).
  Files: size histogram + small-files warning (median < 32MB).
- Page: section Data, path 'data/iceberg', table picker (FqnPicker).

## Acceptance
- [ ] Every kind returns rows for iceberg.demo.t; summary total_bytes == sum(file_size_in_bytes) of t$files.
- [ ] Tab absent for tpch tables (TableExtensionsView test); pytest allowlist/identifier tests with FakeTrino.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

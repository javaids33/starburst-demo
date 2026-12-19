# catalog_as_code: Git for the catalog (deterministic JSON export, commits, diff, drift)

| Field | Value |
| --- | --- |
| Wave | 9 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | [bundle_export](bundle_export.md) (providers and DDL helpers), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Soft deps | managed_mv, schedules, gov_tags (via the gov_tags_export bundle provider) |
| Depended on by | none |
| Sections | Admin |

**Persona need:** the platform engineer who runs one Trino with a shared catalog of 1000+ ETL'd objects wants "git for the
catalog": a reviewable history of what exists and what changed, and a way to notice changes made outside the tool.

**Owns paths:** `api/console_api/features/catalog_as_code/`, `ui/src/features/catalog_as_code/`, `api/tests_acceptance/test_s9_catalog_as_code.py`.
No shared file is edited.

## Export format (one JSON file per object, deterministic)
Written with `core.bundles.dump_json` (sorted keys, indent 2, LF, trailing newline). No timestamps, so an unchanged catalog
produces byte-identical files and an empty diff.

```
catalog_as_code.json                  {format_version, covered:[ "iceberg" | "iceberg.schema" ... ]}
<catalog>/_catalog.json               catalog-level tags/contacts (only when set)
<catalog>/<schema>/_schema.json       schema + governance
<catalog>/<schema>/<name>.table.json  columns[{name,type,nullable,comment}], partition_spec[], sort_order[], properties{}, comment, governance, column_governance
<catalog>/<schema>/<name>.view.json   sql, security, columns, comment, governance
<catalog>/<schema>/<name>.mv.json     managed MV: definition_sql, refresh_mode, incremental_key, owner, team, description, keep_versions, depends_on, schedules[{cron,timezone,enabled}], governance
```
`governance` = `{contacts:{owner,team,oncall,support_channel}, tags:{k:v}}`. Table properties come from `SHOW CREATE TABLE`
via `bundle_export.providers.clean_ddl` (location, secret-looking keys and comment tails removed); `partitioning` and
`sorted_by` are lifted to `partition_spec` / `sort_order`. Managed MV physical tables and view are not exported as tables
or views (same rule as bundle_export); the MV itself is exported from the `managed_mv` bundle provider plus the
`managed_mv` and `schedules` services. Tags and contacts come from the `gov_tags_export` provider. All reads are read-only.

## Git repository (decision: pure Python, no git binary)
The api image is `python:3.12-slim` and has no git, so `gitstore.py` writes git's own on-disk format directly (loose zlib
objects, `HEAD`, `refs/heads/main`). It is a normal bare repository: `git log`, `git diff`, `git clone`, `git fsck --strict`
all work on it (the unit tests run `git fsck` and `git log` against it when git is available). Reads fall back to
`git cat-file` if the volume was `git gc`-ed and objects were packed. Location: env `CONSOLE_CATALOG_GIT_DIR`, default
`/data/catalog-git` (falls back to `<tmp>/catalog-git` if not writable). Mount a volume at `/data` so history survives
container re-creation (shared compose file; integrator request). Commit author = the acting user
(`<user> <user@trino-console.local>`), message = request message or a generated summary, committer time = export time.

Partial exports are additive: exporting `iceberg.finance_raw` replaces only that schema's subtree and keeps the rest of the
tree; `covered` in the manifest tracks what the repo describes (a whole-catalog export collapses schema entries).
An export that changes nothing creates no commit and returns the current HEAD with `committed: false`.

## API (/api/v1/catalog_as_code; require_admin)
| Route | Result |
| --- | --- |
| `POST /export {scope:{catalogs[],schemas[]}, message}` | `{sha, short, committed, stats{added,removed,changed,files}, covered, warnings[]}`; empty scope = catalog `iceberg` |
| `GET /history?limit=` | `{items:[{sha,short,author,time,message,parents,stats}], repo}` newest first |
| `GET /diff?from=<ref>&to=<ref\|live>&diffs=true` | `{from,to,summary,items:[{path,name,kind,change,fields,additions,deletions,diff,old,new}]}`; refs are `HEAD`, a sha or a unique prefix |
| `GET /drift?fresh=false` | live (scope of HEAD) vs HEAD: `{has_baseline,drifted,head,summary,items,warnings}`; live snapshot cached 20 s |
| `GET /files/{ref}`, `GET /file/{ref}?path=` | tree listing and one file |
| `GET /download/{ref}` | deterministic zip of the tree at that commit |

A schema dropped since the last export shows its objects as `removed` in drift/diff; an explicit export of a missing schema is a 422.

## UI (section Admin, path `admin/catalog-code`, title "Catalog as code")
Drift banner (clean / drifted with changed object names and a Review button), Export card (catalog, entire catalog or schema
checklist, commit message), commit history (sha, message, author, age, +/~/- counts, zip download; click compares a commit with its
parent), diff viewer (From/To pickers incl. "live catalog", change filter, object search, unified or side-by-side).

## Acceptance
- [ ] Export the shared catalog: >= 1000 table+view files, >= 10 mv files, covered == ["iceberg"].
- [ ] Re-export unchanged: no new commit.
- [ ] ALTER TABLE outside the tool: drift reports the table as changed (`columns`), a new table as added, a dropped view as removed.
- [ ] diff vs live shows the added column as a `+` line; history lists commits with author and message; zip downloads.
- [ ] `git --git-dir=<repo> fsck` passes (unit test).

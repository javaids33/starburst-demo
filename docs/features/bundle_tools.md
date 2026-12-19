# bundle_tools: Air-gap CLI (verify/inspect/import) and git-friendly unpack/pack/diff

| Field | Value |
| --- | --- |
| Wave | 5 |
| Model | haiku |
| Effort / impact | M / 3 |
| Low-hanging fruit | yes |
| Depends on | [bundle_export](bundle_export.md), [bundle_import_api](bundle_import_api.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Admin |

**Wishlist asks fulfilled:** Environment promotion; Portable business logic

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/bundle_tools/`
- `ui/src/features/bundle_tools/`
- `scripts/skbundle.py`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## CLI scripts/skbundle.py (stdlib only, fully offline)
verify (sha256 + HMAC via STARKEY_BUNDLE_KEY; exit code), inspect, unpack <bundle> <dir> (deterministic tree), pack <dir> <bundle> (recompute manifest),
export --api URL, import --api URL (POST /bundle_import/plans).
## API (/api/v1/bundle_tools)
GET /checklist/{export_id}: item counts + required secrets to carry with the media; POST /diff: two bundles or bundle vs fresh live export ->
per-file added/removed/changed with difflib unified diffs.
## UI ('admin/promotion/diff', parent bundle_export)
File list with change badges + SqlDiff; checklist download.
## Acceptance
- [ ] verify good 0, modified non-zero, network off; unpack -> pack content-identical, double unpack byte-identical; identical bundles zero diff; changed view DDL appears; checklist lists every secret ref.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

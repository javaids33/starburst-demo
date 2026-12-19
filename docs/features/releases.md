# releases: Planned releases of catalog changes (plan, approve, schedule, apply, rollback)

| Field | Value |
| --- | --- |
| Wave | 9 (shared-catalog demo) |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | api_core, api_trino (hard). Optional: [schedules](schedules.md), [calendar](calendar.md), [sql_lint](sql_lint.md), [impact_analysis](impact_analysis.md), [lineage](lineage.md), [gov_tags](gov_tags.md), [notify](notify.md), [catalog_as_code](catalog_as_code.md) |
| Depended on by | [dataset_heat](dataset_heat.md) (`create_planned`) |
| Sections | Workflows (nested under Schedules, path `workflows/releases`) |

**Persona need:** the platform engineer who runs one Trino with a shared catalog of 1000+ objects wants to change tables the way
software is shipped: a named change set, a reviewed plan with impact and risk, an apply window, and a real rollback, not a script
pasted into a terminal.

**Owns paths:** `api/console_api/features/releases/`, `ui/src/features/releases/`, `api/tests_acceptance/test_s9_releases.py`,
`scripts/seed/releases.py`. Minimal additive edits elsewhere: `schedules` (orphan fire reconciliation, already present in the tree),
`ui/src/features/calendar/Page.tsx` + `calendar.css` (`release` in the type filter, release chips link to the release page). The
calendar API itself is generic over `target_type`, so it needed no change.

## Model
`releases_releases` (name, description, target_env, catalog, source_kind `ddl|catalog_json|diff`, source, state, risk, summary,
impact, window_start, schedule_id, approvals, timestamps), `releases_steps` (ordinal, sql, kind, object, status, before/rollback
info, error, query id) and `releases_events` (timeline).

States: `draft -> planned -> approved -> scheduled -> applying -> applied | failed`, and `applied|failed -> rolled_back`.
Editing is allowed in draft/planned/approved (editing resets to draft). `unschedule` returns `scheduled` to `approved`.

## Sources
- **ddl**: `{statements:[...]}` or `{text}`.
- **catalog_json**: `{catalog:{schemas:{...}}}` in the shape of `GET /export`; the planner diffs it against the live catalog and
  emits ordered DDL (create schema/table, add/rename/drop column, replace view, change MV definition, drop).
- **diff**: `{from, to}` each `'live'`, `{version: <sha>}` (catalog_as_code history, used through the registry when installed) or
  `{catalog:{...}}`.

## Plan
`POST /{id}/plan` parses each statement (`ddl.py`), orders them (schemas, tables, columns, views, MVs, drops last), validates with
sql_lint (EXPLAIN only, nothing executes; `validator: skipped` when sql_lint is absent) and builds per-object impact: downstream
objects (impact_analysis / lineage), usage heat 7d and 30d from `query_events`, owners and tags from gov_tags. Risk (`risk.py`)
is low/medium/high/critical: breaking kinds (drop, rename, drop column, type change, replace view) escalate with downstream count
and heat; irreversible drops are flagged. Errors in the plan block approval.

## Apply and rollback
`POST /{id}/apply` (admin; 202, `?wait=true` to block) first records rollback info per step (Iceberg snapshot id of each table
from `"t$snapshots"`, previous view/MV SQL, previous columns), then runs statements one by one through `core.trino` with per-step
status. A failed step stops the run, marks the rest `skipped` and the release `failed`. `POST /{id}/rollback` restores in reverse:
`CALL system.rollback_to_snapshot(...)` for tables, previous `CREATE OR REPLACE VIEW` SQL for views, and drops objects the release
created; irreversible steps (drops, DML on non-Iceberg) are reported as such. State becomes `rolled_back`.

## Scheduling and Calendar
`schedule` registers a one-shot cron for `window_start` through the `schedules` service with `target_type='release'` (the
registry `schedule_target` `release`); the fire applies the release. The worker applies due releases if the schedule did not
(grace 90 s) and fails releases stuck in `applying` after a restart. Scheduled releases appear on the Calendar as `Release #<id> ...`
chips and in the "next" list, filterable with type `release`.

## Notifications
Through the `notify` service (best effort): to the owners of impacted objects when a release is scheduled, and when it applies,
fails or is rolled back.

## API (`/api/v1/releases`)
| Route | Notes |
| --- | --- |
| `GET /meta` | `{user, can_admin, states, source_kinds, ...}` |
| `GET /?state=&limit=&offset=`, `GET /upcoming` | list with state counts; scheduled releases by window |
| `GET /export?catalog=&schemas=` | live catalog JSON (the catalog_json source format) |
| `POST /?plan=true` | create (optionally plan in the same call) |
| `GET/PUT/DELETE /{id}` | release with steps, impact, events |
| `POST /{id}/plan` | any user |
| `POST /{id}/approve`, `/schedule {window_start}`, `/unschedule`, `/apply`, `/rollback` | admin |
| `GET /{id}/diff` | before/after text per object (unified diff) |

Registry services: `releases` (`create_planned(*, title, description, planned_for, items, created_by)` for dataset_heat
schedule_drop; creates a draft release of the DROP statements, never applies) and `schedule_target` `release`.

## UI (Workflows > Schedules > Releases, `/workflows/releases`)
List grouped by state with counts and an Upcoming panel; New release (DDL text, catalog JSON upload or diff of two catalog_as_code
versions or live); release page with the plan table (kind, SQL, status), per-object impact (downstream, heat, owners, risk), diff
view, timeline, and admin buttons Approve, Schedule (date-time), Apply now, Rollback (type the release name to confirm).

## Seed (`scripts/seed/releases.py`, idempotent, matched by name)
1. "Add steward column to marketing status summary": `ALTER TABLE iceberg.marketing_mart.orders_status_summary_apac ADD COLUMN steward`,
   planned, approved, applied.
2. "Q1 reporting refresh": add column on `iceberg.supply_mart.lineitem_shipmode_mix_emea` and replace view
   `iceberg.finance_mart.lineitem_returns_by_flag_weekly`; approved and scheduled for tomorrow 06:00 UTC.

## Acceptance
- [ ] Plan flags a bad statement (error, validator output) and blocks approval; a hot-mart drop plans as high/critical with owners and usage.
- [ ] Apply records snapshot ids first, runs steps, rollback restores the table (`rolled_back`).
- [ ] A failed step stops the run and marks the remaining steps `skipped`.
- [ ] catalog JSON export, edit, release round trip works.
- [ ] Scheduled release is on the Calendar (type `release`) and notifications were sent.
- [ ] Both seeded releases exist (one `applied`, one `scheduled`).

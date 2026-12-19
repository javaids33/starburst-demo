# usage_insights: IntelliSense from other users' usage (RBAC- and k-anonymity-safe)

| Field | Value |
| --- | --- |
| Wave | 9 (persona: shared-catalog platform engineer) |
| Model | sonnet |
| Effort / impact | M / 5 |
| Depends on | [api_events](api_events.md) (query_events + watermark), soft: [teams](teams.md), [workflow_rbac](workflow_rbac.md), [query_editor](query_editor.md), [catalog_explorer](catalog_explorer.md) |
| Sections | Insights (page, nested under Usage), catalog table tab, Query editor suggestions |

**Why:** a client team starting on one of 1000+ shared tables should see how the other people already use it: which table it is joined with and on which keys, which filters and columns are common, which tools hit it. That is the "smart IntelliSense" ask, and it must not leak anything a viewer is not allowed to see.

**Owns paths:** `api/console_api/features/usage_insights/`, `ui/src/features/usage_insights/`, `api/tests_acceptance/test_s9_usage_insights.py`.

## Mining

A worker (`worker.py`, watermark consumer `usage_insights`, 500 rows per batch, 15 s poll, thread-offloaded sqlglot) reads finished, non-internal queries from `query_events` and parses `sql` with sqlglot (Trino dialect, `extract.py`). Per input table it records, per `(pattern, input-table set, user)`:

| kind | `partner` | `pkey` | meaning |
| --- | --- | --- | --- |
| `join` | other table fqn | `lcol = rcol` | `ON` / `USING` / comma-join equality between two real tables, both orientations; aliases and CTEs resolved per SELECT scope |
| `filter` | column | masked predicate, e.g. `status IN (?)`, `orderdate >= CAST(? AS DATE)` | single-table `WHERE` and `ON` conjuncts; qualifiers stripped, literals -> `?`, IN lists collapsed |
| `column` | - | column name | columns referenced (resolved to the table) |
| `shape` | - | fingerprint of the masked statement | `example` = masked SQL (<= 800 chars); `example_raw` = original SQL (<= 1000 chars) |
| `tool` | - | `source` (lowercased) | client/tool; also the record of which tables a user has read. Written for every physical input and every table named in the SQL, so views (absent from `input_tables`) get them too |

Unparseable SQL still yields `tool` facts. Facts and the watermark commit in one transaction (no double counting after a crash). Rows older than 120 days are pruned hourly. ~3 ms of CPU per query (the 90-day, ~30k-event backfill mines in about 2 minutes).

Table `usage_insights_facts` (migration `001_usage_insights.sql`); every row carries `input_tables` (all tables of the query, system catalogs excluded) so RBAC can be applied exactly at read time.

## RBAC rule (the one that is enforced)

A pattern is visible to a viewer only if **every input table of the queries that produced it is readable by the viewer**. A table is readable when any of these holds:

1. the viewer is an admin (`CONSOLE_ADMINS` or the `admin` role): everything;
2. its schema is granted to one of the viewer's teams in `workflow_rbac` (`schema_name='*'` grants the whole catalog; any grant, read or write, counts), or it is the team's own `iceberg.team_<name>` schema;
3. its schema (or catalog) is listed in `CONSOLE_USAGE_INSIGHTS_OPEN_SCHEMAS` (comma list of `catalog.schema` or `catalog.*` entries, e.g. `iceberg.sales_mart,iceberg.finance_mart`), the opt-in for genuinely shared marts;
4. the viewer has themselves read the table successfully (they have a `tool` fact for it): Trino already authorised them.

A viewer asking about a table they cannot read gets `restricted: true` and empty lists; `suggest/joins` returns no items if either table is unreadable. Teams or RBAC missing (soft dependency) simply means rules 2 is empty.

## k-anonymity and privacy

- A pattern is returned only when **>= 3 distinct users** (counted over the rows the viewer is allowed to see) produced it. `CONSOLE_USAGE_INSIGHTS_K` changes the threshold. Admins may pass `min_users=` to look below it (debugging); for everyone else the parameter is ignored.
- Other users' names are never returned, except to admins (all) and to people in the viewer's own teams (teammates) plus the viewer: `team_users` lists those only.
- Original SQL (`example_raw` + `example_user`) is returned only for rows written by the viewer, a teammate, or to an admin. Everyone else gets the masked example. Literals are masked at mining time; masked examples are the only SQL stored for other users.
- `summary` (queries, people) is `null` / `insufficient_data` below the threshold.

## API (`/api/v1/usage_insights`)

- `GET /tables/{fqn}/insights?days=90&limit=10[&min_users=]` -> `{fqn, k, window_days, scope:{admin,teams,rule}, restricted, summary:{queries,users,insufficient_data}, partners:[{partner, queries, users, last_seen, team_users, conditions:[{condition,left_column,right_column,queries,users,last_seen,team_users}]}], joins (flat), filters:[{column,predicate,queries,users,...}], columns:[{column,queries,users}], shapes:[{fingerprint,queries,users,example,example_raw?,example_user?}], tools:[{tool,queries,users}]}`. fqn must be `catalog.schema.table` (else 422).
- `GET /suggest/joins?left=<fqn>&right=<fqn>[&days][&min_users]` -> `{left, right, k, items:[{condition,left_column,right_column,queries,users,last_seen,team_users}], total}`, ranked by people then queries, oriented left -> right.
- `POST /suggest {sql, cursor, catalog, schema}` -> bare list of editor items `{label, insert_text, detail, kind:'column', score}`; empty outside two contexts: after `JOIN <t> [alias] ON` (and `AND`/`OR` inside that condition) it proposes `a.col = b.col` for every earlier table in the statement, with the statement's aliases (already-typed conditions are dropped); after `WHERE`/`AND`/`OR` it proposes the top common filters of each FROM table (qualified when several tables). `detail` reads "used by 14 people - 52 queries". `score = 1000 + people`.

Root routes answer with and without a trailing slash. No settings or core tables are changed; only the usage_insights tables and the `core_watermarks` row `usage_insights`.

## UI

- Catalog table page: tab **How others use this** (`registerTableTab`, order 45): tiles (queries, people, privacy threshold), scope note, "Commonly joined with" (partner, join keys, "used by N people", teammate names when allowed), common filters, popular columns, top tools, typical queries with masked SQL (raw SQL behind a disclosure when the API returned it), restricted / empty states.
- Query editor: `registerCompletionSource('usage_insights')` calls `POST /suggest` only in JOIN..ON / WHERE context (client gate + per-context cache). Items are `kind: 'column'` with a high `score`, so they rank above plain column names.
- Page `insights/usage-insights` (nested under Usage): a join finder (two tables -> the keys people use) and an insights lookup for any table.

**Shared-file change (additive, requested):** the editor slot `registerCompletionSource` existed but dropped any ranking hint, so usage items would have sorted below ordinary columns. `ui/src/shell/extensions.ts` gained `score?: number` on `CompletionItem`; `ui/src/features/query_editor/completion.ts` `extensionSuggest` forwards `score` into the `Suggestion`. Two added lines, no behaviour change for sources that omit it.

## Acceptance (`api/tests_acceptance/test_s9_usage_insights.py`)

- [ ] a seeded hot table has join partners, filters, columns, tools and shapes, every pattern used by >= 3 people;
- [ ] no literal (quote or seeded date) in filters, shapes or joins;
- [ ] `suggest/joins` returns oriented, ranked conditions for a seeded pair, mirrored for the reverse order; bad fqn -> 422;
- [ ] `POST /suggest` after `JOIN .. ON` returns `l.<col> = r.<col>` labelled "used by N people"; `SELECT 1` returns `[]`;
- [ ] a user with no access gets `restricted: true`, cannot lower k; admin can (`min_users=1`);
- [ ] a reader sees insights for a table they read, without other teams' user names;
- [ ] three users running a new join in Trino: hidden from the default view at 2 people (fresh DB), visible at 3, and visible to those users.

## Findings (implementation)

- Per-schema RBAC is deliberately coarse (the same granularity as `workflow_rbac` grants); the "I read it myself" rule keeps the common case useful without a grant matrix. Run with `CONSOLE_USAGE_INSIGHTS_OPEN_SCHEMAS` to open specific shared marts to everyone.
- Backfill window: the 90-day usage seed is mined only if `CONSOLE_EVENT_RETENTION_DAYS` is large enough (the seeder report says 200); the facts themselves keep 120 days.
- sqlglot falls back to `Command` for `SHOW/EXPLAIN/ALTER ... EXECUTE`; those are skipped before parsing and the sqlglot logger is silenced.

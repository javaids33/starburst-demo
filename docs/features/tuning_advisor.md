# tuning_advisor: Config tuning advisor: rule framework, rules R1-R4, findings API

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [catalogs_admin_api](catalogs_admin_api.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | tuning_advisor_rules2, tuning_advisor_ui |
| Sections | Insights |

**Wishlist asks fulfilled:** Config tuning suggestions

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/tuning_advisor/__init__.py`
- `api/console_api/features/tuning_advisor/router.py`
- `api/console_api/features/tuning_advisor/worker.py`
- `api/console_api/features/tuning_advisor/migrations/`
- `api/console_api/features/tuning_advisor/rules/__init__.py`
- `api/console_api/features/tuning_advisor/rules/r1_queueing.py`
- `api/console_api/features/tuning_advisor/rules/r2_spill.py`
- `api/console_api/features/tuning_advisor/rules/r3_limits.py`
- `api/console_api/features/tuning_advisor/rules/r4_planning.py`
- `api/console_api/features/tuning_advisor/tests/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
tuning_advisor_findings(id, rule_id, severity, scope_type ('catalog'|'session'|'cluster'|'table'|'resource_group'), scope_name, title, recommendation,
evidence jsonb (>= 3 sample query ids), suggested_change jsonb {kind: session_property|catalog_property|table_property|resource_group|sql, name, from, to, sql},
status ('open'|'dismissed'|'applied'), first_seen, last_seen, unique(rule_id, scope_name)).
## Rule framework
rules/__init__.py discovers rules/r*_*.py; each exports RULE_ID and `async def evaluate(ctx, window) -> list[Finding]` (pure over aggregates; live SQL allowed).
This task ships R1 queueing (p95 queued > 5s or > 5% queued > 30s -> resource groups via resource_groups feature when installed),
R2 spill (memory session properties), R3 EXCEEDED_LOCAL_MEMORY_LIMIT / EXCEEDED_TIME_LIMIT (query_max_memory_per_node / query_max_run_time),
R4 planning > 20% of wall on Iceberg tables with many manifests ($manifests count; optimize). tuning_advisor_rules2 adds R5-R9.
## API (/api/v1/tuning_advisor)
GET /findings?status; POST /run (idempotent, updates last_seen); POST /findings/{id}/dismiss (reappears only if severity worsens);
POST /findings/{id}/apply (require_admin; allowlist ALTER TABLE EXECUTE optimize / expire_snapshots >= 7d; else 400 with SQL to copy).
## Acceptance
- [ ] Each of R1-R4 has firing and non-firing fixtures; run idempotent; apply outside allowlist 400; dismissed stays dismissed.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

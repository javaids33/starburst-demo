# freshness_sla: Freshness SLAs (daily-by / max-age) with breach incidents

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | yes |
| Depends on | [freshness](freshness.md), [incidents](incidents.md) |
| Depended on by | health_score, seed_demo_config, reliability_ui |
| Sections | Observability |

**Wishlist asks fulfilled:** Freshness SLAs; "Last refreshed" on every MV and table

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/freshness_sla/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
freshness_sla_slas(id, fqn unique, kind ('daily_by'|'max_age'), deadline_time time, tz, max_age_minutes, grace_minutes default 0, owner, enabled).
freshness_sla_status(fqn pk, last_updated_at, state ('ok'|'at_risk'|'breached'|'unknown'), due_at, evaluated_at, breached_since).
freshness_sla_breaches(id, sla_id, fqn, due_at, detected_at, resolved_at). View freshness_sla_status_v (status + sla columns).
bundle_provider 'freshness_sla' (order 66).

## Evaluation (60s)
last_updated from freshness.get(fqn).last_data_change_at (maintenance commits excluded upstream).
max_age: breached when now - last_updated > max_age; at_risk at 80%. daily_by: latest deadline instant in tz (zoneinfo, DST-safe);
breached when now > deadline + grace and last_updated < that deadline's previous occurrence. Transition to breached ->
breaches row + incidents.open(kind='sla_breach', fqn, dedup 'sla:<fqn>'); recovery -> resolved_at + incidents.resolve.

## API (/api/v1/freshness_sla)
CRUD /slas; GET /status; GET /breaches; POST /slas/{id}/evaluate.

## Acceptance
- [ ] 1-minute max_age breaches after 61s, recovers after INSERT; daily_by 06:00 America/New_York at 06:10 with update yesterday 08:00 breached, 05:30 today ok.
- [ ] Exactly one breach + one incident until resolved; fake-clock tests include a DST day.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

# subscriptions: Subscribe to upstream failures following lineage

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | [lineage](lineage.md), [notify_api](notify_api.md), [incidents](incidents.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Observability |

**Wishlist asks fulfilled:** Subscribe to upstream failures; Freshness SLAs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/subscriptions/`
- `ui/src/features/subscriptions/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
subscriptions_subs(id, subject_fqn, subscriber (user or 'team:<name>'), channel_id null (null = inapp), include_upstream bool default true,
kinds text[] (default all), min_severity, created_at, unique(subject_fqn, subscriber, channel_id)); subscriptions_deliveries(sub_id, incident_id, sent_at, unique(sub_id, incident_id)).
## Logic
On incident.opened for X (X = incident fqn; for run_failed incidents the fqn is the run's output, so job/DAG failures follow lineage too):
set = {X} + lineage.downstream(X, depth=10) when include_upstream else {X}; match subject_fqn in set, filter kind/severity;
notify.send(kind, title 'Upstream <X> <kind>', body with the lineage path X -> ... -> subject + detail.error, fqn=subject,
recipients=[subscriber], dedup 'sub:<sub_id>:<incident_id>'). incident.resolved -> resolved note to the same subscribers.
## API (/api/v1/subscriptions)
CRUD /subs; GET /mine; POST /simulate {fqn, kind} (dry run: subscribers + paths). bundle: none (personal).
## UI
Subscribe button via registerTableBadge + registerFeaturePanel('table.sidebar'); page 'observability/subscriptions' (My subscriptions).
## Acceptance
- [ ] U subscribed to view v over t: failed INSERT into t notifies U once with path t -> v; a failed job writing t does too.
- [ ] Unrelated subscribers nothing; deleted sub silent; simulate matches; unit tests stub lineage/notify.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

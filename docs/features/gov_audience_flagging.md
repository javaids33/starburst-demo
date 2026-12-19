# gov_audience_flagging: Flag sensitive data feeding broader-audience dashboards/apps

| Field | Value |
| --- | --- |
| Wave | 3 |
| Model | sonnet |
| Effort / impact | M / 4 |
| Low-hanging fruit | no |
| Depends on | [gov_sensitive_reads](gov_sensitive_reads.md), [impact_analysis](impact_analysis.md), [incidents](incidents.md), [teams](teams.md), [ui_shell](ui_shell.md), [ui_components](ui_components.md) |
| Depended on by | none |
| Sections | Governance |

**Wishlist asks fulfilled:** Track sensitive data after it is read

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/gov_audience_flagging/`
- `ui/src/features/gov_audience_flagging/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data
gov_audience_flagging_policy(sensitivity pk, max_audience_scope) defaults pii team, restricted team, internal org.
gov_audience_flagging_flags(id, consumer_id null, consumer_label, fqn, column_name, sensitivity, reason, first_seen, last_seen, status ('open'|'acknowledged'|'waived'),
waiver_reason, unique(consumer_label, fqn, column_name)).
## Worker
gov_sensitive_reads_v joined to impact_analysis.match_consumer(user, source, tags). team < org < external; flag when consumer scope exceeds policy.
Unregistered consumer that looks like a service account (no teams_members person) -> reason 'unregistered consumer'. Repeats update last_seen;
waived never re-created; new flag -> incidents.open(kind='sensitive_exposure', fqn).
## API / UI
GET/PUT /policy; GET /flags; POST /flags/{id}/ack|waive. UI 'governance/exposure': inbox, policy editor, consumer registry link + last-updated.
## Acceptance
- [ ] org-scope superset consumer reading pii flagged, team-scope not; no duplicates; waiver sticks; one incident per new flag.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

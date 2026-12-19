# gov_tags: Governance tag and contact store with inheritance, history and suggestion queue

| Field | Value |
| --- | --- |
| Wave | 1 |
| Model | sonnet |
| Effort / impact | M / 5 |
| Low-hanging fruit | no |
| Depends on | [ui_shell](ui_shell.md), [ui_components](ui_components.md), [api_core](api_core.md), [api_trino](api_trino.md) |
| Depended on by | notify_api, lineage_ui, gov_inventory, gov_owner_inference, gov_metadata_import, gov_tag_propagation, impact_analysis, gov_sensitive_reads, gov_metadata_ui, gov_ai_fill, gov_coverage, gov_comment_sync, pod_policy_api, seed_demo_config |
| Sections | Governance |

**Wishlist asks fulfilled:** Producer and contact tags on any object, AI fills gaps; Contacts that drive alerts

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/starkey_api/features/gov_tags/`
- `ui/src/features/gov_tags/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract)
FQN = core.sqlsafe.fqn form catalog[.schema[.table[.column]]].
- gov_tags_tags(id, fqn, level, key, value, source check in ('manual','inferred','ai','imported','propagated'), confidence real,
  created_by, updated_at, unique(fqn, key)). Reserved keys: sensitivity (pii|restricted|internal|public), domain, tier, description.
- gov_tags_contacts(fqn pk, owner, team, oncall, support_channel, source, updated_at) (team = teams_teams.name).
- gov_tags_history(id, fqn, key, old_value, new_value, actor, source, ts).
- gov_tags_suggestions(id, fqn, field, value, source ('inferred'|'ai'|'derived-review'), confidence, rationale,
  status ('pending'|'accepted'|'rejected'), created_at, decided_by, decided_at).
- Views gov_tags_sensitive_columns(fqn, catalog, schema_name, table_name, column_name, sensitivity) (sensitivity != 'public';
  table-level tag -> column_name '*'), gov_tags_effective_v.

## Service 'gov_tags'
effective_contacts(fqn) -> {field: {value, inherited_from}} (column > table > schema > catalog > settings default);
get_tags(fqn); set_tag(fqn, key, value, source, actor) (manual never overwritten by non-manual; returns False when skipped);
add_suggestion(fqn, field, value, source, confidence, rationale) (no duplicate pending; not re-suggested within 30 days of reject);
count_team_refs(team). Every change writes history and publishes tag.changed.
`features/gov_tags/contract.py` GOLDEN_INHERITANCE cases imported by dependents' tests.

## API (/api/v1/gov_tags)
GET/PUT/DELETE /objects/{fqn}/tags; GET/PUT /objects/{fqn}/contacts; GET /objects/{fqn}/effective; GET /tags?key&value;
GET /history?fqn; GET /suggestions?status; POST /suggestions/{id}/accept|reject (accept applies value with the suggestion's source).
Actor = current_user. Invalid fqn -> 422.

## UI
registerTableTab 'Tags & contacts' (all connectors): chips, contact fields with inherited-from badge, history.
registerTableBadge owner + sensitivity chips; registerFeaturePanel('table.sidebar') ContactCard.

## Acceptance
- [ ] Contact on iceberg.demo inherited by iceberg.demo.t (inherited_from iceberg.demo); per-field override; history rows.
- [ ] Manual tag not overwritten by ai; invalid fqn 422; GOLDEN cases pass.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

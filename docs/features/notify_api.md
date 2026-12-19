# notify_api: Notification engine: channels, routing to owners/teams, dedupe/throttle, outbox, inbox

| Field | Value |
| --- | --- |
| Wave | 2 |
| Model | sonnet |
| Effort / impact | L / 5 |
| Low-hanging fruit | no |
| Depends on | [gov_tags](gov_tags.md), [teams](teams.md), [infra_ops](infra_ops.md), [api_core](api_core.md), [api_trino](api_trino.md), [api_events](api_events.md) |
| Depended on by | subscriptions, seed_demo_config |
| Sections | Observability, Admin |

**Wishlist asks fulfilled:** Alerting to the owning team; Contacts that drive alerts; Subscribe to upstream failures; Freshness SLAs

**Owns paths** (edit nothing else; you may append findings to this spec file):

- `api/console_api/features/notify/`

Follow the **Common rules** in [docs/PLAN.md](../PLAN.md#common-rules-for-every-task) (ownership, dependency superset, Postgres schemas,
canonical fqn, watermark + `internal` filter, run.finished, admin guard, UI feature detection, tests, worktrees). Shared contracts are frozen in
[api_core.md](api_core.md), [api_trino.md](api_trino.md), [api_events.md](api_events.md), [ui_shell.md](ui_shell.md) and [ui_components.md](ui_components.md).

## Data (producer contract; notify_channels is the ONLY delivery configuration in Trino Console)
notify_channels(id, name unique, team null, type ('webhook'|'slack'|'email'|'inapp'), config jsonb {url_env | url (host must match webhook_allowlist), recipients[]}, enabled, auto bool).
notify_routes(id, priority, match jsonb {kinds[], severity_min, fqn_prefix, tag_key, tag_value, team}, target ('owner'|'oncall'|'support_channel'|'team'|'channel'),
channel_id, throttle_minutes default 30, enabled).
notify_outbox(id, dedup_key, channel_id, recipient, payload jsonb, status ('pending'|'sent'|'failed'|'dead'|'suppressed'), attempts, next_attempt_at, last_error, created_at, sent_at).
notify_inbox(id, user_name, team, title, body, link, severity, created_at, read_at). notify_log(id, ts, kind, fqn, trace jsonb).

## Team channels
On bus team.changed(created) auto-create an inapp channel 'team:<name>' (auto=true; members receive inbox rows). Admins add
slack/webhook/email channels with team=<name>.

## Service 'notify'
send(kind, title, body, severity, fqn=None, link=None, recipients=None, dedup_key=None, team=None) -> [outbox_id]; resolve(fqn, kind, severity) -> trace.
Resolution: first matching route by priority. Target 'team'/'owner': team = route.match.team or gov_tags.effective_contacts(fqn).team ->
enabled channels with that team ordered slack, webhook, email, inapp; 'owner' also writes the owner's inbox. Fallback chain:
oncall, owner, support_channel, then settings default channel. recipients override (users -> inbox; 'team:<name>' -> team channels).
Dedupe: same dedup_key within throttle -> suppressed.
bundle_provider 'notify' (order 80): routes and channels by name; url values exported as {"$secret_ref": "notify.<channel>.url"}.

## Delivery worker
webhook httpx POST {kind, title, body, severity, fqn, link} + HMAC X-Console-Signature (secret_key); slack {text, blocks};
email aiosmtplib to smtp_host:smtp_port (mailpit); inapp inbox rows. Exponential backoff, 5 attempts, then dead. Never raises to callers.
Bus: incident.opened -> send(kind=incident.kind, fqn, dedup 'incident:<id>'); incident.resolved -> resolved notice.

## API (/api/v1/notify; channel/route writes require_admin)
CRUD /channels, POST /channels/{id}/test; CRUD /routes; POST /simulate {fqn, kind, severity} -> trace;
GET /outbox?status; GET /inbox?unread; POST /inbox/{id}/read; GET /inbox/count.

## Acceptance
- [ ] Webhook reaches webhook-sink within 5s; identical dedup_keys deliver once; failing endpoint dead after 5 attempts; email in Mailpit API.
- [ ] Owner route on a table owned by team A delivers to A's channel, not B's; simulate returns an ordered trace; incident.opened delivers.
- [ ] Unit tests mock httpx/smtp and import teams/gov_tags GOLDEN contracts.

## Definition of done

- [ ] Every acceptance item above checked, with evidence (commands/output) in the report.
- [ ] `ruff check` / `npm run typecheck && npm run lint && npm test` clean for owned paths; unit tests added.
- [ ] Report lists contract deviations, shared-file requests and any sidecar files changed.

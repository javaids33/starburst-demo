"""NotifyService (registry service 'notify'): routing, dedupe/throttle, outbox, inbox, channel/route CRUD."""

from __future__ import annotations

import logging
import os
from typing import Any

from psycopg.types.json import Jsonb

from . import routing
from .routing import (
    DEFAULT_THROTTLE_MINUTES,
    NotifyConflict,
    NotifyInvalid,
    NotifyNotFound,
    order_channels,
    route_matches,
)

log = logging.getLogger("console.notify")

SECRET_MASK = "***"
CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")
DEFAULT_CHANNEL_ENV = "CONSOLE_NOTIFY_DEFAULT_CHANNEL"
DEFAULT_CHANNEL_NAME = "default"


def mask_config(cfg: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(cfg or {})
    if out.get("url"):
        out["url"] = SECRET_MASK
    return out


def channel_out(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r)
    out["config"] = mask_config(out.get("config"))
    return out


def team_channel_name(team: str) -> str:
    return f"team:{team}"


class NotifyService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # ------------------------------------------------------------------ channels
    async def list_channels(self, team: str | None = None) -> list[dict[str, Any]]:
        if team:
            return await self.db.fetch("SELECT * FROM notify_channels WHERE team = %s ORDER BY id", team)
        return await self.db.fetch("SELECT * FROM notify_channels ORDER BY id")

    async def get_channel(self, channel_id: int) -> dict[str, Any]:
        row = await self.db.fetchrow("SELECT * FROM notify_channels WHERE id = %s", channel_id)
        if not row:
            raise NotifyNotFound(f"channel {channel_id} not found")
        return row

    async def channel_by_name(self, name: str) -> dict[str, Any] | None:
        return await self.db.fetchrow("SELECT * FROM notify_channels WHERE name = %s", name)

    async def create_channel(
        self,
        name: str,
        type: str,
        config: dict[str, Any] | None = None,
        team: str | None = None,
        enabled: bool = True,
        auto: bool = False,
    ) -> dict[str, Any]:
        name = (name or "").strip()
        if not name:
            raise NotifyInvalid("name is required")
        cfg = routing.validate_channel(type, config, self.ctx.settings.webhook_allowlist_list, enabled)
        if await self.channel_by_name(name):
            raise NotifyConflict(f"channel {name!r} already exists")
        row = await self.db.fetchrow(
            "INSERT INTO notify_channels (name, team, type, config, enabled, auto) "
            "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
            name,
            team or None,
            type,
            Jsonb(cfg),
            enabled,
            auto,
        )
        assert row is not None
        return row

    async def update_channel(self, channel_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        cur = await self.get_channel(channel_id)
        new_type = fields.get("type", cur["type"])
        cfg = fields["config"] if "config" in fields else cur["config"]
        if isinstance(cfg, dict) and cfg.get("url") == SECRET_MASK:  # masked value echoed back: keep the stored url
            cfg = {**cfg, "url": (cur["config"] or {}).get("url")}
            if cfg["url"] is None:
                cfg.pop("url")
        enabled = bool(fields.get("enabled", cur["enabled"]))
        cfg = routing.validate_channel(new_type, cfg, self.ctx.settings.webhook_allowlist_list, enabled)
        name = (fields.get("name", cur["name"]) or "").strip()
        if not name:
            raise NotifyInvalid("name is required")
        if name != cur["name"] and await self.channel_by_name(name):
            raise NotifyConflict(f"channel {name!r} already exists")
        team = fields["team"] if "team" in fields else cur["team"]
        row = await self.db.fetchrow(
            "UPDATE notify_channels SET name=%s, team=%s, type=%s, config=%s, enabled=%s WHERE id=%s RETURNING *",
            name,
            team or None,
            new_type,
            Jsonb(cfg),
            bool(fields.get("enabled", cur["enabled"])),
            channel_id,
        )
        assert row is not None
        return row

    async def delete_channel(self, channel_id: int) -> None:
        await self.get_channel(channel_id)
        await self.db.execute("DELETE FROM notify_channels WHERE id = %s", channel_id)

    async def ensure_team_channel(self, team: str) -> None:
        await self.db.execute(
            "INSERT INTO notify_channels (name, team, type, config, enabled, auto) "
            "VALUES (%s,%s,'inapp','{}'::jsonb,true,true) "
            "ON CONFLICT (name) DO NOTHING",
            team_channel_name(team),
            team,
        )

    async def remove_team_channel(self, team: str) -> None:
        await self.db.execute("DELETE FROM notify_channels WHERE name = %s AND auto", team_channel_name(team))

    # ------------------------------------------------------------------ routes
    async def list_routes(self) -> list[dict[str, Any]]:
        return await self.db.fetch("SELECT * FROM notify_routes ORDER BY priority, id")

    async def get_route(self, route_id: int) -> dict[str, Any]:
        row = await self.db.fetchrow("SELECT * FROM notify_routes WHERE id = %s", route_id)
        if not row:
            raise NotifyNotFound(f"route {route_id} not found")
        return row

    async def _check_route(self, target: str, channel_id: int | None, throttle: int) -> None:
        if target not in routing.TARGETS:
            raise NotifyInvalid(f"target must be one of {list(routing.TARGETS)}")
        if target == "channel":
            if channel_id is None:
                raise NotifyInvalid("target 'channel' needs channel_id")
            await self.get_channel(channel_id)
        if throttle < 0:
            raise NotifyInvalid("throttle_minutes must be >= 0")

    async def create_route(
        self,
        match: dict[str, Any] | None,
        target: str,
        channel_id: int | None = None,
        priority: int = 100,
        throttle_minutes: int = DEFAULT_THROTTLE_MINUTES,
        enabled: bool = True,
    ) -> dict[str, Any]:
        m = routing.validate_match(match)
        await self._check_route(target, channel_id, throttle_minutes)
        row = await self.db.fetchrow(
            "INSERT INTO notify_routes (priority, match, target, channel_id, throttle_minutes, enabled) "
            "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
            priority,
            Jsonb(m),
            target,
            channel_id,
            throttle_minutes,
            enabled,
        )
        assert row is not None
        return row

    async def update_route(self, route_id: int, fields: dict[str, Any]) -> dict[str, Any]:
        cur = await self.get_route(route_id)
        merged = {**cur, **fields}
        m = routing.validate_match(merged["match"])
        await self._check_route(merged["target"], merged["channel_id"], int(merged["throttle_minutes"]))
        row = await self.db.fetchrow(
            "UPDATE notify_routes SET priority=%s, match=%s, target=%s, channel_id=%s, throttle_minutes=%s, enabled=%s "
            "WHERE id=%s RETURNING *",
            merged["priority"],
            Jsonb(m),
            merged["target"],
            merged["channel_id"],
            merged["throttle_minutes"],
            merged["enabled"],
            route_id,
        )
        assert row is not None
        return row

    async def delete_route(self, route_id: int) -> None:
        await self.get_route(route_id)
        await self.db.execute("DELETE FROM notify_routes WHERE id = %s", route_id)

    # ------------------------------------------------------------------ resolution
    async def _contacts(self, fqn: str | None) -> dict[str, str]:
        gt = self.ctx.registry.service("gov_tags")
        if not fqn or gt is None:
            return {}
        try:
            eff = await gt.effective_contacts(fqn)
        except Exception:
            log.exception("notify: gov_tags.effective_contacts(%s) failed", fqn)
            return {}
        return {f: v["value"] for f, v in (eff or {}).items() if isinstance(v, dict) and v.get("value")}

    async def _tags(self, fqn: str | None) -> dict[str, Any]:
        gt = self.ctx.registry.service("gov_tags")
        if not fqn or gt is None:
            return {}
        try:
            fn = getattr(gt, "effective_tags", None)
            if fn is not None:
                return {k: v.get("value") if isinstance(v, dict) else v for k, v in (await fn(fqn)).items()}
            tags = await gt.get_tags(fqn)
            if isinstance(tags, dict):
                return {k: v.get("value") if isinstance(v, dict) else v for k, v in tags.items()}
            return {t["key"]: t["value"] for t in tags or []}
        except Exception:
            log.exception("notify: gov_tags tags lookup for %s failed", fqn)
            return {}

    async def _team_channels(self, team: str) -> list[dict[str, Any]]:
        rows = await self.db.fetch("SELECT * FROM notify_channels WHERE team = %s AND enabled", team)
        return order_channels(rows)

    @staticmethod
    def _delivery(ch: dict[str, Any] | None, via: str, recipient: str | None = None) -> dict[str, Any]:
        return {
            "channel_id": ch["id"] if ch else None,
            "channel": ch["name"] if ch else None,
            "type": ch["type"] if ch else "inapp",
            "recipient": recipient,
            "via": via,
            # Who actually receives it: the named person, else the channel's configured addresses.
            "display_recipient": recipient or _channel_audience(ch),
        }

    async def _person(self, user: str, via: str) -> list[dict[str, Any]]:
        """A named person: their inbox, plus email when the value is an address and an email channel exists."""
        out = [self._delivery(None, via, user)]
        if "@" in user:
            ch = await self.db.fetchrow(
                "SELECT * FROM notify_channels WHERE type = 'email' AND enabled ORDER BY id LIMIT 1"
            )
            if ch:
                out.append(self._delivery(ch, via, user))
        return out

    async def _expand_target(
        self,
        target: str,
        *,
        channel_id: int | None,
        team: str | None,
        contacts: dict[str, str],
        steps: list[dict[str, Any]],
        via: str,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        step: dict[str, Any] = {"step": "target", "target": target, "via": via}
        if target in ("team", "owner"):
            step["team"] = team
            if team:
                out += [self._delivery(c, via) for c in await self._team_channels(team)]
            if target == "owner" and contacts.get("owner"):
                step["owner"] = contacts["owner"]
                out += await self._person(contacts["owner"], via)
        elif target == "escalation":
            # First step that yields a delivery wins: oncall, support_channel, owner (person), team.
            for sub in ("oncall", "support_channel", "owner", "team"):
                out = await self._expand_target(
                    sub,
                    channel_id=None,
                    team=team if sub == "team" else None,
                    contacts=contacts,
                    steps=steps,
                    via=f"{via}:{sub}",
                )
                if out:
                    break
            return out
        elif target == "oncall":
            if contacts.get("oncall"):
                step["oncall"] = contacts["oncall"]
                out += await self._person(contacts["oncall"], via)
        elif target == "support_channel":
            name = contacts.get("support_channel")
            step["support_channel"] = name
            ch = (
                await self.db.fetchrow("SELECT * FROM notify_channels WHERE name = %s AND enabled", name)
                if name
                else None
            )
            if ch:
                out.append(self._delivery(ch, via))
        elif target == "channel" and channel_id is not None:
            ch = await self.db.fetchrow("SELECT * FROM notify_channels WHERE id = %s AND enabled", channel_id)
            if ch:
                out.append(self._delivery(ch, via))
        step["channels"] = [d["channel"] or f"inbox:{d['recipient']}" for d in out]
        steps.append(step)
        return out

    async def _expand_recipients(self, recipients: list[str], steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in recipients:
            if r.startswith("team:"):
                chans = await self._team_channels(r[5:])
                out += [self._delivery(c, "recipient") for c in chans]
                steps.append({"step": "recipient", "recipient": r, "channels": [c["name"] for c in chans]})
            else:
                out += await self._person(r, "recipient")
                steps.append({"step": "recipient", "recipient": r, "channels": [f"inbox:{r}"]})
        return out

    async def _default_channel(self) -> dict[str, Any] | None:
        name = os.environ.get(DEFAULT_CHANNEL_ENV) or DEFAULT_CHANNEL_NAME
        return await self.db.fetchrow("SELECT * FROM notify_channels WHERE name = %s AND enabled", name)

    async def resolve(
        self,
        fqn: str | None,
        kind: str,
        severity: str = "warning",
        *,
        team: str | None = None,
        recipients: list[str] | None = None,
    ) -> dict[str, Any]:
        """Ordered trace: every route considered, the target expansion, the fallback chain and final deliveries."""
        steps: list[dict[str, Any]] = []
        contacts = await self._contacts(fqn)
        trace: dict[str, Any] = {
            "fqn": fqn,
            "kind": kind,
            "severity": severity,
            "contacts": contacts,
            "route_id": None,
            "throttle_minutes": DEFAULT_THROTTLE_MINUTES,
            "steps": steps,
            "warnings": [],
            "deliveries": [],
        }
        deliveries: list[dict[str, Any]] = []
        if recipients:
            deliveries = await self._expand_recipients(list(recipients), steps)
        else:
            routes = [r for r in await self.list_routes() if r["enabled"]]
            tags = await self._tags(fqn) if any((r["match"] or {}).get("tag_key") for r in routes) else {}
            chosen = None
            for r in routes:
                ok, why = route_matches(r["match"] or {}, kind=kind, severity=severity, fqn=fqn, tags=tags)
                steps.append(
                    {
                        "step": "route",
                        "route_id": r["id"],
                        "priority": r["priority"],
                        "target": r["target"],
                        "matched": ok,
                        "reason": why,
                    }
                )
                if ok:
                    chosen = r
                    break
            if chosen is None:
                steps.append({"step": "no_route", "reason": "no enabled route matched"})
            else:
                trace["route_id"] = chosen["id"]
                trace["throttle_minutes"] = int(chosen["throttle_minutes"])
                the_team = (chosen["match"] or {}).get("team") or team or contacts.get("team")
                ignored = [c for c in routing.IGNORED_CONTACTS.get(chosen["target"], ()) if contacts.get(c)]
                if ignored:
                    trace["warnings"].append(
                        f"route {chosen['id']} target '{chosen['target']}' ignores populated contact(s) "
                        + ", ".join(f"{c}={contacts[c]}" for c in ignored)
                        + "; use target 'escalation' (oncall, support_channel, owner, team)"
                    )
                deliveries = await self._expand_target(
                    chosen["target"],
                    channel_id=chosen["channel_id"],
                    team=the_team,
                    contacts=contacts,
                    steps=steps,
                    via=f"route:{chosen['id']}",
                )
            if not deliveries:
                the_team = team or contacts.get("team")
                for t in ("oncall", "owner", "support_channel"):
                    deliveries = await self._expand_target(
                        t,
                        channel_id=None,
                        team=the_team if t == "owner" else None,
                        contacts=contacts,
                        steps=steps,
                        via=f"fallback:{t}",
                    )
                    if deliveries:
                        break
            if not deliveries:
                ch = await self._default_channel()
                steps.append({"step": "default_channel", "channel": ch["name"] if ch else None})
                if ch:
                    deliveries = [self._delivery(ch, "fallback:default")]
        trace["deliveries"] = deliveries
        return trace

    # ------------------------------------------------------------------ sending
    async def send(
        self,
        kind: str,
        title: str,
        body: str = "",
        severity: str = "warning",
        fqn: str | None = None,
        link: str | None = None,
        recipients: list[str] | None = None,
        dedup_key: str | None = None,
        team: str | None = None,
    ) -> list[int]:
        """Resolve and enqueue; returns the outbox ids (suppressed rows included). Never raises."""
        try:
            return await self._send(kind, title, body, severity, fqn, link, recipients, dedup_key, team)
        except Exception:
            log.exception("notify: send(%s) failed", kind)
            return []

    async def _send(
        self,
        kind: str,
        title: str,
        body: str,
        severity: str,
        fqn: str | None,
        link: str | None,
        recipients: list[str] | None,
        dedup_key: str | None,
        team: str | None,
    ) -> list[int]:
        if severity not in routing.SEVERITIES:
            severity = "warning"
        trace = await self.resolve(fqn, kind, severity, team=team, recipients=recipients)
        payload = {"kind": kind, "title": title, "body": body or "", "severity": severity, "fqn": fqn, "link": link}
        throttle = int(trace["throttle_minutes"])
        ids: list[int] = []
        seen: set[tuple[Any, Any]] = set()
        for d in trace["deliveries"]:
            key = (d["channel_id"], d["recipient"])
            if key in seen:
                continue
            seen.add(key)
            row = await self.db.fetchrow(
                "INSERT INTO notify_outbox (dedup_key, channel_id, recipient, payload, status) "
                "SELECT %s::text, %s::integer, %s::text, %s, CASE WHEN %s::text IS NOT NULL AND EXISTS ("
                "  SELECT 1 FROM notify_outbox o WHERE o.dedup_key = %s::text "
                "  AND o.channel_id IS NOT DISTINCT FROM %s::integer "
                "  AND o.recipient IS NOT DISTINCT FROM %s::text AND o.status <> 'suppressed' "
                "  AND o.created_at > now() - make_interval(mins => %s::integer)) "
                "THEN 'suppressed' ELSE 'pending' END RETURNING id, status",
                dedup_key,
                d["channel_id"],
                d["recipient"],
                Jsonb(payload),
                dedup_key,
                dedup_key,
                d["channel_id"],
                d["recipient"],
                throttle,
            )
            if row:
                ids.append(int(row["id"]))
                d["outbox_id"] = int(row["id"])
                d["status"] = row["status"]
        await self.db.execute(
            "INSERT INTO notify_log (kind, fqn, trace) VALUES (%s,%s,%s)", kind, fqn, Jsonb(trace, dumps=_dumps)
        )
        return ids

    # ------------------------------------------------------------------ outbox / inbox reads
    async def list_outbox(self, status: str | None = None, limit: int = 200, offset: int = 0) -> dict[str, Any]:
        where, args = "", []
        if status:
            where, args = "WHERE o.status = %s", [status]
        total = await self.db.fetchval(f"SELECT count(*) FROM notify_outbox o {where}", *args)
        rows = await self.db.fetch(
            "SELECT o.*, c.name AS channel FROM notify_outbox o LEFT JOIN notify_channels c ON c.id = o.channel_id "
            f"{where} ORDER BY o.id DESC LIMIT %s OFFSET %s",
            *args,
            limit,
            offset,
        )
        return {"items": rows, "total": int(total or 0)}

    async def list_inbox(self, user: str, unread: bool = False, limit: int = 200, offset: int = 0) -> dict[str, Any]:
        cond = "user_name = %s" + (" AND read_at IS NULL" if unread else "")
        total = await self.db.fetchval(f"SELECT count(*) FROM notify_inbox WHERE {cond}", user)
        rows = await self.db.fetch(
            f"SELECT * FROM notify_inbox WHERE {cond} ORDER BY id DESC LIMIT %s OFFSET %s", user, limit, offset
        )
        return {"items": rows, "total": int(total or 0)}

    async def inbox_count(self, user: str) -> int:
        n = await self.db.fetchval("SELECT count(*) FROM notify_inbox WHERE user_name = %s AND read_at IS NULL", user)
        return int(n or 0)

    async def mark_read(self, user: str, inbox_id: int) -> bool:
        n = await self.db.execute(
            "UPDATE notify_inbox SET read_at = now() WHERE id = %s AND user_name = %s AND read_at IS NULL",
            inbox_id,
            user,
        )
        return bool(n)

    async def add_inbox(
        self, user: str, title: str, body: str, link: str | None, severity: str, team: str | None
    ) -> None:
        await self.db.execute(
            "INSERT INTO notify_inbox (user_name, team, title, body, link, severity, read_at) "
            "VALUES (%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() END)",
            user,
            team,
            title,
            body,
            link,
            severity,
            title.startswith("Resolved:"),  # recovery notices need no attention: store them as read
        )


def _channel_audience(ch: dict[str, Any] | None) -> str | None:
    """Configured recipients of an email channel, shown where a delivery has no named person."""
    rec = ((ch or {}).get("config") or {}).get("recipients")
    return ", ".join(rec) if isinstance(rec, list) and rec else None


def _dumps(obj: Any) -> str:
    import json

    return json.dumps(obj, default=str)

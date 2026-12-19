"""Bundle provider 'notify' (order 80): channels and routes by NAME; url values exported as $secret_ref."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from console_api.core.bundles import ApplyResult, BundleFile, PlanItem, dump_json, is_secret_ref, secret_ref

from .routing import NotifyError
from .service import NotifyService

CHANNELS_PATH = "notify/channels.json"
ROUTES_PATH = "notify/routes.json"


def _read_list(files: dict[str, bytes], path: str) -> list[dict[str, Any]]:
    raw = files.get(path)
    if raw is None:
        return []
    data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes | bytearray) else raw)
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise ValueError(f"{path} must be a JSON list of objects")
    return data


def channel_doc(row: dict[str, Any]) -> dict[str, Any]:
    cfg = dict(row.get("config") or {})
    if cfg.get("url"):
        cfg["url"] = secret_ref("notify", f"{row['name']}.url")
    return {
        "name": row["name"],
        "type": row["type"],
        "team": row.get("team"),
        "enabled": bool(row["enabled"]),
        "config": cfg,
    }


def route_doc(row: dict[str, Any], channel_names: dict[int, str]) -> dict[str, Any]:
    return {
        "priority": int(row["priority"]),
        "match": row.get("match") or {},
        "target": row["target"],
        "channel": channel_names.get(row["channel_id"]) if row.get("channel_id") is not None else None,
        "throttle_minutes": int(row["throttle_minutes"]),
        "enabled": bool(row["enabled"]),
    }


def route_key(doc: dict[str, Any]) -> str:
    ident = {"match": doc.get("match") or {}, "target": doc["target"], "channel": doc.get("channel")}
    return hashlib.sha1(json.dumps(ident, sort_keys=True).encode()).hexdigest()[:12]


class NotifyBundleProvider:
    id = "notify"
    order = 80

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        svc = NotifyService(ctx)
        channels = [c for c in await svc.list_channels() if not c["auto"]]
        names = {c["id"]: c["name"] for c in await svc.list_channels()}
        routes = [route_doc(r, names) for r in await svc.list_routes()]
        return [
            BundleFile(CHANNELS_PATH, dump_json(sorted((channel_doc(c) for c in channels), key=lambda d: d["name"]))),
            BundleFile(ROUTES_PATH, dump_json(routes)),
        ]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        try:
            want_ch = _read_list(files, CHANNELS_PATH)
            want_rt = _read_list(files, ROUTES_PATH)
        except (ValueError, UnicodeDecodeError) as e:
            return [PlanItem("notify:invalid", "notify", "file", "notify", "blocked", f"invalid bundle file: {e}")]
        svc = NotifyService(ctx)
        live_channels = {c["name"]: c for c in await svc.list_channels()}
        names = {c["id"]: c["name"] for c in live_channels.values()}
        live_routes = {route_key(d): d for d in (route_doc(r, names) for r in await svc.list_routes())}
        items: list[PlanItem] = []
        known = set(live_channels)
        for c in want_ch:
            name = str(c.get("name") or "").strip()
            if not name:
                items.append(PlanItem("channel:?", "notify", "channel", "", "blocked", "channel without a name"))
                continue
            known.add(name)
            cfg = c.get("config") or {}
            needs = [cfg["url"]["$secret_ref"]] if is_secret_ref(cfg.get("url")) else []
            payload = {k: c.get(k) for k in ("name", "type", "team", "enabled", "config")}
            live = live_channels.get(name)
            if live is None:
                action, summary = "create", f"create {c.get('type')} channel {name}"
            elif channel_doc(live) != {**payload, "enabled": bool(c.get("enabled", True))}:
                action, summary = "update", f"update channel {name}"
            else:
                action, summary = "noop", f"channel {name} unchanged"
            items.append(
                PlanItem(
                    f"channel:{name}",
                    "notify",
                    "channel",
                    name,
                    action,
                    summary,
                    payload=payload,
                    needs_secrets=needs if action != "noop" else [],
                )
            )
        for r in want_rt:
            ch = r.get("channel")
            doc = {
                "priority": int(r.get("priority", 100)),
                "match": r.get("match") or {},
                "target": r.get("target"),
                "channel": ch,
                "throttle_minutes": int(r.get("throttle_minutes", 30)),
                "enabled": bool(r.get("enabled", True)),
            }
            key = route_key(doc) if doc["target"] else "?"
            label = f"{doc['target']}:{key}"
            if not doc["target"] or (doc["target"] == "channel" and not ch):
                items.append(
                    PlanItem(
                        f"route:{label}", "notify", "route", label, "blocked", "route needs a target (and channel)"
                    )
                )
            elif ch and ch not in known:
                items.append(
                    PlanItem(f"route:{label}", "notify", "route", label, "blocked", f"channel {ch!r} not found")
                )
            elif key not in live_routes:
                items.append(
                    PlanItem(f"route:{label}", "notify", "route", label, "create", f"create route {label}", payload=doc)
                )
            elif live_routes[key] != doc:
                items.append(
                    PlanItem(f"route:{label}", "notify", "route", label, "update", f"update route {label}", payload=doc)
                )
            else:
                items.append(
                    PlanItem(
                        f"route:{label}", "notify", "route", label, "noop", f"route {label} unchanged", payload=doc
                    )
                )
        return items

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        svc = NotifyService(ctx)
        p = item.payload
        try:
            if item.kind == "channel":
                return await self._apply_channel(svc, p)
            if item.kind == "route":
                return await self._apply_route(svc, p)
        except NotifyError as e:
            return ApplyResult("failed", str(e))
        return ApplyResult("skipped", f"unknown item kind {item.kind!r}")

    async def _apply_channel(self, svc: NotifyService, p: dict[str, Any]) -> ApplyResult:
        cfg = dict(p.get("config") or {})
        enabled = bool(p.get("enabled", True))
        live = await svc.channel_by_name(p["name"])
        msg = ""
        if is_secret_ref(cfg.get("url")):  # secret not supplied by the importer: keep the live url, else stay disabled
            if live and (live["config"] or {}).get("url"):
                cfg["url"] = live["config"]["url"]
            else:
                cfg.pop("url")
                if not cfg.get("url_env"):
                    enabled = False
                    msg = "url secret not provided; channel left disabled"
        if live is None:
            await svc.create_channel(p["name"], p["type"], cfg, team=p.get("team"), enabled=enabled)
        else:
            await svc.update_channel(
                live["id"], {"type": p["type"], "config": cfg, "team": p.get("team"), "enabled": enabled}
            )
        return ApplyResult("ok", msg or f"channel {p['name']} applied")

    async def _apply_route(self, svc: NotifyService, p: dict[str, Any]) -> ApplyResult:
        channel_id = None
        if p.get("channel"):
            ch = await svc.channel_by_name(p["channel"])
            if ch is None:
                return ApplyResult("failed", f"channel {p['channel']!r} not found")
            channel_id = ch["id"]
        names = {c["id"]: c["name"] for c in await svc.list_channels()}
        key = route_key(p)
        existing = next((r for r in await svc.list_routes() if route_key(route_doc(r, names)) == key), None)
        fields = dict(
            match=p.get("match"),
            target=p["target"],
            channel_id=channel_id,
            priority=p["priority"],
            throttle_minutes=p["throttle_minutes"],
            enabled=p["enabled"],
        )
        if existing is None:
            await svc.create_route(**fields)
        else:
            await svc.update_route(existing["id"], fields)
        return ApplyResult("ok", "route applied")

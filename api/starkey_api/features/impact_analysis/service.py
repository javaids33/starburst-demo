"""Registry service 'impact_analysis': impact(fqn, depth), match_consumer(user, source, tags)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from starkey_api.core.sqlsafe import split_fqn

MAX_DEPTH = 10
DEFAULT_DEPTH = 5
KINDS = ("dashboard", "app", "notebook", "job", "service")
SCOPES = ("team", "org", "external")
MATCH_FIELDS = ("match_source", "match_user", "match_client_tag")

_READ_TABLES = "COALESCE(NULLIF(input_tables, '{}'::text[]), tables)"


class UnknownNode(LookupError):
    pass


class DependencyMissing(RuntimeError):
    pass


def canonical(fqn: str) -> str:
    parts = split_fqn((fqn or "").strip())
    if not parts or any(not p for p in parts):
        raise ValueError(f"invalid fqn: {fqn!r}")
    return ".".join(parts)


def clamp_depth(depth: Any, default: int = DEFAULT_DEPTH) -> int:
    try:
        d = int(depth)
    except (TypeError, ValueError):
        d = default
    return max(1, min(MAX_DEPTH, d))


def validate_regex(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        re.compile(value)
    except re.error as e:
        raise ValueError(f"invalid regex {value!r}: {e}") from e
    return value


def _search(pattern: str, text: str) -> bool:
    try:
        return re.search(pattern, text, re.IGNORECASE) is not None
    except re.error:
        return False


def match_fields(consumer: dict[str, Any], user: str | None, source: str | None, tags: list[str] | None) -> list[str]:
    """Names of the matchers that hit; [] unless every configured matcher hits (and at least one is configured)."""
    hits: list[str] = []
    for field, text in (("match_source", source), ("match_user", user)):
        pat = consumer.get(field)
        if pat:
            if text is None or not _search(pat, text):
                return []
            hits.append(field)
    pat = consumer.get("match_client_tag")
    if pat:
        if not any(_search(pat, t) for t in (tags or [])):
            return []
        hits.append("match_client_tag")
    return hits


def _iso(v: Any) -> Any:
    return v.isoformat() if isinstance(v, datetime) else v


class ImpactService:
    def __init__(self, ctx: Any):
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # -- consumers ---------------------------------------------------------------------------------------------
    async def consumers(self) -> list[dict[str, Any]]:
        return await self.db.fetch("SELECT * FROM impact_analysis_consumers_v ORDER BY name")

    async def match_consumers(
        self, user: str | None, source: str | None, tags: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """All registered consumers matching the (user, source, client tags) tuple, most specific first."""
        out = []
        for c in await self.consumers():
            hits = match_fields(c, user, source, list(tags or []))
            if hits:
                out.append((len(hits), c["name"], {**c, "matched_by": hits}))
        out.sort(key=lambda t: (-t[0], t[1]))
        return [c for _, _, c in out]

    async def match_consumer(
        self, user: str | None, source: str | None, tags: list[str] | None = None
    ) -> dict[str, Any] | None:
        """Best matching registered consumer (with `matched_by`), or None."""
        found = await self.match_consumers(user, source, tags)
        return found[0] if found else None

    # -- impact ------------------------------------------------------------------------------------------------
    async def impact(self, fqn: str, depth: int = DEFAULT_DEPTH) -> dict[str, Any]:
        root = canonical(fqn)
        depth = clamp_depth(depth)
        lineage = self.ctx.registry.service("lineage")
        if lineage is None:
            raise DependencyMissing("lineage service is not available")
        known = await self.db.fetchval("SELECT 1 FROM lineage_nodes WHERE id = %s", root)
        if not known:
            raise UnknownNode(root)
        down = await lineage.downstream(root, depth)
        nodes = [{"fqn": d["fqn"], "kind": d.get("kind", "table"), "distance": d["distance"]} for d in down]
        nodes.sort(key=lambda n: (n["distance"], n["fqn"]))
        fqns = [n["fqn"] for n in nodes]

        stats = await self._read_stats(fqns)
        contacts = await self._contacts(fqns)
        owners: list[str] = []
        for n in nodes:
            s = stats.get(n["fqn"], {})
            c = contacts.get(n["fqn"], {})
            n["owner"] = c.get("owner")
            n["team"] = c.get("team")
            n["queries_7d"] = int(s.get("queries_7d") or 0)
            n["last_read"] = _iso(s.get("last_read"))
            if n["owner"] and n["owner"] not in owners:
                owners.append(n["owner"])
        consumers = await self._consumers_for([root, *fqns])
        for c in consumers:
            if c.get("owner") and c["owner"] not in owners:
                owners.append(c["owner"])
        return {"root": root, "downstream": nodes, "consumers": consumers, "owners": owners}

    async def _read_stats(self, fqns: list[str]) -> dict[str, dict[str, Any]]:
        if not fqns:
            return {}
        rows = await self.db.fetch(
            f"SELECT t AS fqn, count(*) FILTER (WHERE end_time >= now() - interval '7 days') AS queries_7d, "
            f"max(end_time) AS last_read FROM query_events, unnest({_READ_TABLES}) AS t "
            "WHERE NOT internal AND end_time >= now() - interval '30 days' AND t = ANY(%s) GROUP BY t",
            fqns,
        )
        return {r["fqn"]: r for r in rows}

    async def _contacts(self, fqns: list[str]) -> dict[str, dict[str, Any]]:
        gov = self.ctx.registry.service("gov_tags")
        out: dict[str, dict[str, Any]] = {}
        if gov is None:
            return out
        for f in fqns:
            try:
                eff = await gov.effective_contacts(f)
            except Exception:
                self.ctx.log.exception("effective_contacts failed for %s", f)
                continue
            out[f] = {k: (v or {}).get("value") for k, v in eff.items()}
        return out

    async def _consumers_for(self, fqns: list[str]) -> list[dict[str, Any]]:
        rows = await self.db.fetch(
            "SELECT user_name, source, client_tags, max(end_time) AS last_seen FROM query_events "
            f"WHERE NOT internal AND end_time >= now() - interval '30 days' AND {_READ_TABLES} && %s "
            "GROUP BY user_name, source, client_tags",
            fqns,
        )
        registered = await self.consumers()
        found: dict[str, dict[str, Any]] = {}
        for r in rows:
            tags = list(r.get("client_tags") or [])
            hit = False
            for c in registered:
                hits = match_fields(c, r.get("user_name"), r.get("source"), tags)
                if not hits:
                    continue
                hit = True
                cur = found.get(c["name"])
                if cur is None:
                    found[c["name"]] = {
                        "name": c["name"], "kind": c["kind"], "owner": c.get("owner"), "url": c.get("url"),
                        "last_seen": r["last_seen"], "matched_by": hits, "discovered": False,
                    }
                else:
                    cur["last_seen"] = max(cur["last_seen"], r["last_seen"])
                    cur["matched_by"] = sorted(set(cur["matched_by"]) | set(hits))
            if not hit and (r.get("source") or tags):
                tag = tags[0] if tags else None
                name = f"{r.get('source') or '-'}/{tag or '-'}"
                cur = found.get(name)
                if cur is None:
                    found[name] = {
                        "name": name, "kind": "app", "owner": None, "url": None, "last_seen": r["last_seen"],
                        "matched_by": [], "discovered": True, "source": r.get("source"), "client_tag": tag,
                    }
                else:
                    cur["last_seen"] = max(cur["last_seen"], r["last_seen"])
        out = sorted(found.values(), key=lambda c: (c["discovered"], c["name"]))
        for c in out:
            c["last_seen"] = _iso(c["last_seen"])
        return out

    # -- report ------------------------------------------------------------------------------------------------
    async def report(self, fqn: str, depth: int = DEFAULT_DEPTH) -> str:
        res = await self.impact(fqn, depth)
        lines = [f"# Impact analysis: `{res['root']}`", ""]
        lines.append(f"{len(res['downstream'])} downstream object(s), {len(res['consumers'])} consumer(s), "
                     f"{len(res['owners'])} owner(s).")
        lines += ["", "## Downstream objects", ""]
        if res["downstream"]:
            lines += ["| Object | Kind | Distance | Owner | Team | Queries (7d) | Last read |",
                      "| --- | --- | --- | --- | --- | --- | --- |"]
            for n in res["downstream"]:
                lines.append(f"| `{n['fqn']}` | {n['kind']} | {n['distance']} | {n['owner'] or '-'} | "
                             f"{n['team'] or '-'} | {n['queries_7d']} | {n['last_read'] or '-'} |")
        else:
            lines.append("None.")
        lines += ["", "## Consumers", ""]
        if res["consumers"]:
            lines += ["| Consumer | Kind | Owner | Last seen | Matched by |", "| --- | --- | --- | --- | --- |"]
            for c in res["consumers"]:
                by = "discovered (unregistered)" if c["discovered"] else ", ".join(c["matched_by"])
                lines.append(f"| {c['name']} | {c['kind']} | {c['owner'] or '-'} | {c['last_seen'] or '-'} | {by} |")
        else:
            lines.append("None.")
        lines += ["", "## Owners to notify", ""]
        lines += [f"- {o}" for o in res["owners"]] or ["None."]
        return "\n".join(lines) + "\n"


async def startup(ctx: Any) -> None:
    ctx.registry.register("service", "impact_analysis", ImpactService(ctx))

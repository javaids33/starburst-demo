"""Incidents at scale: filters, noise hiding, team attribution and grouped counts.

Noise: test and synthetic incidents. An incident is noise when its object, a user/consumer/owner/app of the incident,
its dedup key or its tables contain a name that starts with accept_, scratch_ or test_ (at a word start, so
`iceberg.accept_s1.t` and `user:test_bot` match but `latest_orders` does not). Hidden by default; `show_noise` shows it.

Team: detail.team when present; otherwise the team of the user in the detail (user, consumer, owner or the first
affected user) resolved by the teams service (client tag, mapping, membership); otherwise Unassigned.
"""

from __future__ import annotations

import logging
from typing import Any

from console_api.core.context import Ctx

log = logging.getLogger("console.incidents")

UNASSIGNED = "Unassigned"
NOISE_PREFIXES = ("accept_", "scratch_", "test_")
NOISE_REGEX = r"(^|[^a-z0-9_])(accept_|scratch_|test_)"
GROUP_KEYS = ("kind", "object", "team", "severity", "status")
OBJECT_LEVELS = ("table", "schema", "catalog")

USER_EXPR = (
    "COALESCE(NULLIF(detail->>'user', ''), NULLIF(detail->>'consumer', ''), NULLIF(detail->>'owner', ''), "
    "NULLIF(detail->'affected_users'->>0, ''))"
)
_NOISE_TEXT = (
    "lower(concat_ws(' ', fqn, detail->>'user', detail->>'consumer', detail->>'owner', detail->>'app_name', "
    "detail->>'scope_value', detail->>'target_id', dedup_key, detail->>'tables', detail->>'affected_users'))"
)
NOISE_EXPR = f"({_NOISE_TEXT} ~ '{NOISE_REGEX}')"
TEAM_TEXT_EXPR = "NULLIF(detail->>'team', '')"
OBJECT_EXPRS = {
    "table": "COALESCE(NULLIF(fqn, ''), '(no object)')",
    "schema": "COALESCE(NULLIF(regexp_replace(fqn, '^([^.]+[.][^.]+)[.].*$', '\\1'), ''), '(no object)')",
    "catalog": "COALESCE(NULLIF(regexp_replace(fqn, '[.].*$', ''), ''), '(no object)')",
}


def is_noise_text(*values: str | None) -> bool:
    """Python mirror of NOISE_EXPR for one set of values (used by tests and by callers without SQL)."""
    import re

    text = " ".join(v.lower() for v in values if v)
    return re.search(NOISE_REGEX, text) is not None


async def team_state(ctx: Ctx) -> Any:
    """Teams state for resolve(), or None when the teams feature is not loaded."""
    svc = ctx.registry.get("service", "teams")
    if svc is None:
        return None
    try:
        return await svc.load_state()
    except Exception:
        log.debug("teams state unavailable", exc_info=True)
        return None


def team_of(state: Any, user: str | None, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    if not user or state is None:
        return UNASSIGNED
    from console_api.features.teams.resolution import resolve

    return resolve(state, user=user)


class Filters:
    """WHERE clause (and args) for the incident list and summary endpoints."""

    def __init__(
        self,
        *,
        status: str | None = None,
        kind: str | None = None,
        severity: str | None = None,
        fqn: str | None = None,
        q: str | None = None,
        team_users: tuple[list[str], bool] | None = None,
        team: str | None = None,
        show_noise: bool = False,
    ) -> None:
        where: list[str] = ["TRUE"]
        args: list[Any] = []
        if status:
            if status == "active":
                where.append("status <> 'resolved'")
            else:
                where.append("status = %s")
                args.append(status)
        for col, val in (("kind", kind), ("severity", severity)):
            if val:
                where.append(f"{col} = %s")
                args.append(val)
        if fqn:  # case-insensitive substring, so a schema or catalog prefix works
            where.append("position(lower(%s) in lower(coalesce(fqn, ''))) > 0")
            args.append(fqn)
        if q:
            where.append(
                "(position(lower(%s) in lower(title)) > 0 OR position(lower(%s) in lower(coalesce(fqn, ''))) > 0)"
            )
            args.extend([q, q])
        self.base_where = list(where)
        self.base_args = list(args)
        if team and team_users is not None:
            users, include_unknown = team_users
            clause = f"{TEAM_TEXT_EXPR} = %s OR ({TEAM_TEXT_EXPR} IS NULL AND {USER_EXPR} = ANY(%s))"
            targs: list[Any] = [team, users]
            if include_unknown:
                clause += f" OR ({TEAM_TEXT_EXPR} IS NULL AND {USER_EXPR} IS NULL)"
            where.append(f"({clause})")
            args.extend(targs)
        elif team:
            where.append(f"{TEAM_TEXT_EXPR} = %s")
            args.append(team)
        self.show_noise = show_noise
        self.where_no_noise = list(where)
        if not show_noise:
            where.append(f"NOT {NOISE_EXPR}")
        self.where = " AND ".join(where)
        self.args = args
        self.where_with_noise = " AND ".join(self.where_no_noise)


async def users_of_team(ctx: Ctx, state: Any, team: str) -> tuple[list[str], bool]:
    """(users whose resolved team is `team`, whether incidents without a user belong to it)."""
    rows = await ctx.db.fetch(
        f"SELECT DISTINCT {USER_EXPR} AS u FROM incidents_incidents WHERE {USER_EXPR} IS NOT NULL"
    )
    users = [r["u"] for r in rows if team_of(state, r["u"]) == team]
    return users, team == UNASSIGNED


def _bucket(key: str, label: str, r: dict[str, Any]) -> dict[str, Any]:
    return {
        label: key,
        "incidents": int(r["incidents"]),
        "occurrences": int(r["occurrences"] or 0),
        "open": int(r["open"] or 0),
        "critical": int(r["critical"] or 0),
        "last_seen_at": r["last_seen_at"].isoformat() if r.get("last_seen_at") else None,
    }


_AGG = (
    "count(*) AS incidents, sum(count) AS occurrences, "
    "count(*) FILTER (WHERE status <> 'resolved') AS open, "
    "count(*) FILTER (WHERE severity = 'critical' AND status <> 'resolved') AS critical, "
    "max(last_seen_at) AS last_seen_at"
)


async def summary(ctx: Ctx, f: Filters, object_level: str = "table", limit: int = 20) -> dict[str, Any]:
    """Grouped counts by kind, object, team, severity and status over the filtered incidents."""
    if object_level not in OBJECT_LEVELS:
        raise ValueError(f"object_level must be one of {OBJECT_LEVELS}")
    db = ctx.db
    out: dict[str, Any] = {}
    for key, expr in (
        ("kind", "kind"),
        ("severity", "severity"),
        ("status", "status"),
        ("object", OBJECT_EXPRS[object_level]),
    ):
        rows = await db.fetch(
            f"SELECT {expr} AS k, {_AGG} FROM incidents_incidents WHERE {f.where} GROUP BY 1 "
            "ORDER BY incidents DESC, k LIMIT %s",
            *f.args,
            limit if key == "object" else 100,
        )
        out[key] = [_bucket(str(r["k"]), key if key != "object" else "object", r) for r in rows]
    # team: per (explicit team, user) pair, resolved in Python
    state = await team_state(ctx)
    pairs = await db.fetch(
        f"SELECT {TEAM_TEXT_EXPR} AS team, {USER_EXPR} AS u, {_AGG} FROM incidents_incidents WHERE {f.where} "
        "GROUP BY 1, 2",
        *f.args,
    )
    teams: dict[str, dict[str, Any]] = {}
    for r in pairs:
        t = team_of(state, r["u"], r["team"])
        a = teams.setdefault(
            t, {"team": t, "incidents": 0, "occurrences": 0, "open": 0, "critical": 0, "last_seen_at": None}
        )
        a["incidents"] += int(r["incidents"])
        a["occurrences"] += int(r["occurrences"] or 0)
        a["open"] += int(r["open"] or 0)
        a["critical"] += int(r["critical"] or 0)
        ls = r["last_seen_at"].isoformat() if r.get("last_seen_at") else None
        if ls and (a["last_seen_at"] is None or ls > a["last_seen_at"]):
            a["last_seen_at"] = ls
    out["team"] = sorted(teams.values(), key=lambda d: (-d["incidents"], d["team"]))[:100]
    tot = await db.fetchrow(f"SELECT {_AGG} FROM incidents_incidents WHERE {f.where}", *f.args) or {}
    hidden = 0
    if not f.show_noise:
        hidden = int(
            await db.fetchval(
                f"SELECT count(*) FROM incidents_incidents WHERE {f.where_with_noise} AND {NOISE_EXPR}", *f.args
            )
            or 0
        )
    out["totals"] = {
        "incidents": int(tot.get("incidents") or 0),
        "occurrences": int(tot.get("occurrences") or 0),
        "open": int(tot.get("open") or 0),
        "critical": int(tot.get("critical") or 0),
        "noise_hidden": hidden,
        "show_noise": f.show_noise,
    }
    out["object_level"] = object_level
    return out

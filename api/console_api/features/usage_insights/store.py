"""Read side: viewer scope (RBAC), k-anonymity and privacy rules, queries over usage_insights_facts.

RBAC rule (documented in docs/features/usage_insights.md):
  a pattern is visible to a viewer only when EVERY input table of the queries that produced it is readable by them.
  A table is readable when the viewer is an admin, or its schema is granted to one of the viewer's teams
  (workflow_rbac grants, '*' = whole catalog; the team's own team_<name> schema), or the schema is listed in
  CONSOLE_USAGE_INSIGHTS_OPEN_SCHEMAS, or the viewer has themselves read the table successfully
  (the engine already authorised them).
k-anonymity: a pattern is shown only when >= K distinct users (counted over visible rows) produced it.
Privacy: other users' names and raw SQL are returned only to admins and to members of the viewer's own teams.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

DEFAULT_K = 3
DEFAULT_DAYS = 90
MAX_NAMES = 20


def k_anonymity() -> int:
    try:
        return max(1, int(os.environ.get("CONSOLE_USAGE_INSIGHTS_K", DEFAULT_K)))
    except ValueError:
        return DEFAULT_K


def team_schema(team: str) -> str:
    return "team_" + re.sub(r"[^a-z0-9_]+", "_", team.strip().lower()).strip("_")


def _open_entries() -> tuple[set[str], set[str]]:
    schemas: set[str] = set()
    catalogs: set[str] = set()
    for p in (os.environ.get("CONSOLE_USAGE_INSIGHTS_OPEN_SCHEMAS") or "").split(","):
        p = p.strip().lower()
        if not p:
            continue
        if p.endswith(".*") or p.count(".") == 0:
            catalogs.add(p.removesuffix(".*"))
        else:
            schemas.add(p)
    return schemas, catalogs


@dataclass
class Viewer:
    user: str
    admin: bool = False
    teams: set[str] = field(default_factory=set)
    teammates: set[str] = field(default_factory=set)
    schemas: set[str] = field(default_factory=set)  # 'catalog.schema'
    catalogs: set[str] = field(default_factory=set)  # whole-catalog grants
    own: set[str] = field(default_factory=set)  # tables the viewer has read

    def can_read(self, f: str) -> bool:
        if self.admin:
            return True
        cat, _, rest = f.partition(".")
        return f in self.own or f"{cat}.{rest.partition('.')[0]}" in self.schemas or cat in self.catalogs

    def sees_names(self, name: str) -> bool:
        return self.admin or name.lower() == self.user.lower() or name.lower() in self.teammates


async def _maybe(res: Any) -> Any:
    import inspect

    return await res if inspect.isawaitable(res) else res


async def viewer_scope(ctx: Any, user: str) -> Viewer:
    from console_api.core.deps import is_admin

    v = Viewer(user=str(user), admin=is_admin(user, ctx.settings))
    open_schemas, open_catalogs = _open_entries()
    v.schemas |= open_schemas
    v.catalogs |= open_catalogs
    if v.admin:
        return v
    teams_svc = ctx.registry.service("teams")
    rbac_svc = ctx.registry.service("workflow_rbac")
    if teams_svc is not None:
        try:
            mine = await _maybe(teams_svc.list_members(user=v.user))
            v.teams = {str(r["team"]) for r in mine}
            for t in v.teams:
                for m in await _maybe(teams_svc.list_members(team=t)):
                    v.teammates.add(str(m["user_name"]).lower())
        except Exception:
            ctx.log.exception("usage_insights: team lookup failed")
    for t in v.teams:
        v.schemas.add(f"iceberg.{team_schema(t)}")
        if rbac_svc is not None:
            try:
                for g in await _maybe(rbac_svc.list_grants(t)):
                    cat, sch = str(g["catalog"]).lower(), str(g["schema_name"]).lower()
                    (v.catalogs.add(cat) if sch == "*" else v.schemas.add(f"{cat}.{sch}"))
            except Exception:
                ctx.log.exception("usage_insights: grant lookup failed")
    rows = await ctx.db.fetch(
        "SELECT DISTINCT fqn FROM usage_insights_facts "
        "WHERE kind = 'tool' AND lower(user_name) = lower(%s) LIMIT 50000",
        v.user,
    )
    v.own = {r["fqn"] for r in rows}
    return v


def rbac_clause(v: Viewer) -> tuple[str, list[Any]]:
    """SQL fragment (on alias f) keeping only facts whose every input table the viewer may read."""
    if v.admin:
        return "", []
    sql = (
        " AND NOT EXISTS (SELECT 1 FROM unnest(f.input_tables) AS t(x) WHERE NOT ("
        "t.x = ANY(%s::text[]) OR substring(t.x from '^[^.]+[.][^.]+') = ANY(%s::text[]) "
        "OR split_part(t.x, '.', 1) = ANY(%s::text[])))"
    )
    return sql, [sorted(v.own), sorted(v.schemas), sorted(v.catalogs)]


def _names(v: Viewer, users: list[str] | None) -> list[str]:
    return sorted(u for u in (users or []) if v.sees_names(u))[:MAX_NAMES]


async def _grouped(
    ctx: Any, v: Viewer, kind: str, fqn: str, *, partner: str | None, days: int, k: int, limit: int,
    by_partner: bool = False,
) -> list[dict[str, Any]]:
    clause, cargs = rbac_clause(v)
    group = "partner" if by_partner else "partner, pkey"
    sel = "partner, '' AS pkey" if by_partner else "partner, pkey"
    where = "f.kind = %s AND f.fqn = %s AND f.last_seen >= now() - make_interval(days => %s)"
    args: list[Any] = [kind, fqn, days]
    if partner is not None:
        where += " AND f.partner = %s"
        args.append(partner)
    sql = (
        f"SELECT {sel}, sum(f.queries)::bigint AS queries, count(DISTINCT f.user_name)::int AS users, "
        "max(f.last_seen) AS last_seen, array_agg(DISTINCT f.user_name) AS user_names "
        f"FROM usage_insights_facts f WHERE {where}{clause} GROUP BY {group} "
        "HAVING count(DISTINCT f.user_name) >= %s ORDER BY users DESC, queries DESC LIMIT %s"
    )
    rows = await ctx.db.fetch(sql, *args, *cargs, k, limit)
    out = []
    for r in rows:
        r = dict(r)
        r["team_users"] = _names(v, r.pop("user_names", None))
        out.append(r)
    return out


def _iso(r: dict[str, Any]) -> dict[str, Any]:
    ls = r.get("last_seen")
    if ls is not None and hasattr(ls, "isoformat"):
        r["last_seen"] = ls.isoformat()
    return r


async def join_suggestions(
    ctx: Any, v: Viewer, left: str, right: str, *, days: int = DEFAULT_DAYS, k: int | None = None, limit: int = 10
) -> list[dict[str, Any]]:
    """Join conditions seen between two tables, oriented as 'left_col = right_col'."""
    if not (v.can_read(left) and v.can_read(right)):
        return []
    rows = await _grouped(ctx, v, "join", left, partner=right, days=days, k=k or k_anonymity(), limit=limit)
    out = []
    for r in rows:
        lc, _, rc = str(r["pkey"]).partition(" = ")
        out.append(_iso({"condition": r["pkey"], "left_column": lc, "right_column": rc, "queries": r["queries"],
                         "users": r["users"], "last_seen": r["last_seen"], "team_users": r["team_users"]}))
    return out


async def filter_suggestions(
    ctx: Any, v: Viewer, fqn: str, *, days: int = DEFAULT_DAYS, k: int | None = None, limit: int = 10
) -> list[dict[str, Any]]:
    if not v.can_read(fqn):
        return []
    rows = await _grouped(ctx, v, "filter", fqn, partner=None, days=days, k=k or k_anonymity(), limit=limit)
    return [_iso({"column": r["partner"], "predicate": r["pkey"], "queries": r["queries"], "users": r["users"],
                  "last_seen": r["last_seen"], "team_users": r["team_users"]}) for r in rows]


async def _raw_examples(ctx: Any, v: Viewer, fqn: str, pkeys: list[str]) -> dict[str, dict[str, Any]]:
    """Raw SQL only for rows written by users the viewer may identify (admin: anyone; else self and teammates)."""
    if not pkeys:
        return {}
    clause, cargs = rbac_clause(v)
    who = "" if v.admin else " AND lower(f.user_name) = ANY(%s::text[])"
    wargs: list[Any] = [] if v.admin else [sorted(v.teammates | {v.user.lower()})]
    rows = await ctx.db.fetch(
        "SELECT f.pkey, f.user_name, f.example_raw, f.last_seen FROM usage_insights_facts f "
        "WHERE f.kind = 'shape' AND f.fqn = %s AND f.pkey = ANY(%s::text[]) AND f.example_raw IS NOT NULL"
        f"{who}{clause} ORDER BY f.last_seen",
        fqn, pkeys, *wargs, *cargs,
    )
    return {r["pkey"]: {"example_raw": r["example_raw"], "example_user": r["user_name"]} for r in rows}


async def table_insights(
    ctx: Any, v: Viewer, fqn: str, *, days: int = DEFAULT_DAYS, k: int | None = None, limit: int = 10
) -> dict[str, Any]:
    k = k or k_anonymity()
    base: dict[str, Any] = {
        "fqn": fqn, "k": k, "window_days": days,
        "scope": {"admin": v.admin, "teams": sorted(v.teams),
                  "rule": f"queries whose every input table you may read; patterns used by at least {k} people"},
        "restricted": False, "summary": {"queries": None, "users": None, "insufficient_data": True},
        "joins": [], "partners": [], "filters": [], "columns": [], "shapes": [], "tools": [],
    }
    if not v.can_read(fqn):
        base["restricted"] = True
        return base
    partners = await _grouped(ctx, v, "join", fqn, partner=None, days=days, k=k, limit=limit, by_partner=True)
    joins = await _grouped(ctx, v, "join", fqn, partner=None, days=days, k=k, limit=limit * 4)
    by_p: dict[str, list[dict[str, Any]]] = {}
    for j in joins:
        lc, _, rc = str(j["pkey"]).partition(" = ")
        by_p.setdefault(j["partner"], []).append(_iso({
            "condition": j["pkey"], "left_column": lc, "right_column": rc, "queries": j["queries"],
            "users": j["users"], "last_seen": j["last_seen"], "team_users": j["team_users"]}))
    base["partners"] = [
        _iso({"partner": p["partner"], "queries": p["queries"], "users": p["users"], "last_seen": p["last_seen"],
              "team_users": p["team_users"], "conditions": by_p.get(p["partner"], [])})
        for p in partners
    ]
    base["joins"] = [c for p in base["partners"] for c in ({**c, "partner": p["partner"]} for c in p["conditions"])]
    base["filters"] = await filter_suggestions(ctx, v, fqn, days=days, k=k, limit=limit)
    cols = await _grouped(ctx, v, "column", fqn, partner=None, days=days, k=k, limit=limit * 2)
    base["columns"] = [_iso({"column": r["pkey"], "queries": r["queries"], "users": r["users"],
                              "last_seen": r["last_seen"]}) for r in cols]
    tools = await _grouped(ctx, v, "tool", fqn, partner=None, days=days, k=k, limit=limit)
    base["tools"] = [_iso({"tool": r["pkey"], "queries": r["queries"], "users": r["users"]}) for r in tools]
    shapes = await _grouped(ctx, v, "shape", fqn, partner=None, days=days, k=k, limit=5)
    clause, cargs = rbac_clause(v)
    ex_rows = await ctx.db.fetch(
        "SELECT f.pkey, (array_agg(f.example ORDER BY f.last_seen DESC))[1] AS example FROM usage_insights_facts f "
        f"WHERE f.kind = 'shape' AND f.fqn = %s AND f.pkey = ANY(%s::text[]){clause} GROUP BY f.pkey",
        fqn, [s["pkey"] for s in shapes], *cargs,
    ) if shapes else []
    examples = {r["pkey"]: r["example"] for r in ex_rows}
    raw = await _raw_examples(ctx, v, fqn, [s["pkey"] for s in shapes])
    base["shapes"] = [
        _iso({"fingerprint": s["pkey"], "queries": s["queries"], "users": s["users"], "last_seen": s["last_seen"],
              "example": examples.get(s["pkey"]), **raw.get(s["pkey"], {})})
        for s in shapes
    ]
    # distinct users over visible rows (a dedicated aggregate; per-tool user counts must not be summed)
    clause, cargs = rbac_clause(v)
    row = await ctx.db.fetchrow(
        "SELECT count(DISTINCT f.user_name)::int AS users, coalesce(sum(f.queries), 0)::bigint AS queries "
        "FROM usage_insights_facts f WHERE f.kind = 'tool' AND f.fqn = %s "
        f"AND f.last_seen >= now() - make_interval(days => %s){clause}",
        fqn, days, *cargs,
    )
    if row and int(row["users"] or 0) >= k:
        base["summary"] = {"queries": int(row["queries"]), "users": int(row["users"]), "insufficient_data": False}
    return base

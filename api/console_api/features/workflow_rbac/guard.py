"""Pure logic: role ranking and the soft write guard (sqlglot write targets vs grants)."""

from __future__ import annotations

import re
from typing import Any

import sqlglot
from sqlglot import exp

ROLE_RANK = {"viewer": 1, "editor": 2, "admin": 3}
ACTION_MIN_ROLE = {"view": "viewer", "edit": "editor", "run": "editor", "manage": "admin"}

_ALTER_RE = re.compile(
    r"^\s*(?:alter|drop|truncate)\s+(?:table|view|materialized\s+view)\s+(?:if\s+exists\s+)?([\w$.\"]+)", re.I
)


def role_allows(role: str | None, action: str) -> bool:
    need = ACTION_MIN_ROLE.get(action)
    if need is None or role is None:
        return False
    return ROLE_RANK.get(role, 0) >= ROLE_RANK[need]


def team_schema(team: str) -> str:
    """Default schema name for a team: team_<lowercase alnum/underscore>."""
    s = re.sub(r"[^a-z0-9_]+", "_", team.strip().lower()).strip("_")
    if not s:
        raise ValueError("team name has no usable characters")
    return f"team_{s}"


def _table_target(t: Any) -> tuple[str | None, str | None] | None:
    if isinstance(t, exp.Schema):
        t = t.this
    if isinstance(t, exp.Table) and t.name:
        return (t.catalog.lower() or None, t.db.lower() or None)
    return None


def write_schemas(sql: str) -> list[tuple[str | None, str | None, str]]:
    """(catalog, schema, display) for each write target; catalog/schema None when unqualified."""
    out: list[tuple[str | None, str | None, str]] = []

    def add(t: Any) -> None:
        r = _table_target(t)
        if r is not None:
            tbl = t.this if isinstance(t, exp.Schema) else t
            out.append((r[0], r[1], ".".join(p for p in (r[0], r[1], tbl.name.lower()) if p)))

    try:
        trees = sqlglot.parse(sql, read="trino")
    except Exception:
        trees = []
        m = _ALTER_RE.match(sql)
        if m:
            parts = [p.strip('"').lower() for p in m.group(1).split(".")]
            if len(parts) == 3:
                out.append((parts[0], parts[1], ".".join(parts)))
        return out
    for tree in trees:
        if tree is None:
            continue
        if isinstance(tree, exp.Insert | exp.Merge | exp.Update | exp.Delete):
            add(tree.this)
        elif isinstance(tree, exp.Create):
            kind = str(tree.args.get("kind") or "").upper()
            if kind in ("TABLE", "VIEW"):
                add(tree.this)
            elif kind == "SCHEMA":
                t = tree.this
                if isinstance(t, exp.Table):
                    out.append((t.db.lower() or None, t.name.lower(), f"{t.db}.{t.name}".lower().strip(".")))
        elif isinstance(tree, exp.Drop | exp.Alter | exp.TruncateTable):
            if isinstance(tree, exp.TruncateTable):
                for t in tree.args.get("expressions") or []:
                    add(t)
            elif str(tree.args.get("kind") or "").upper() in ("TABLE", "VIEW", ""):
                for t in [tree.this, *(tree.args.get("tables") or [])]:
                    add(t)
        elif isinstance(tree, exp.Command):
            m = _ALTER_RE.match(sql)
            if m:
                parts = [p.strip('"').lower() for p in m.group(1).split(".")]
                if len(parts) == 3:
                    out.append((parts[0], parts[1], ".".join(parts)))
    return out


def statement_sql(stmt: Any) -> tuple[str, str | None, str | None]:
    if isinstance(stmt, str):
        return stmt, None, None
    if isinstance(stmt, dict):
        return str(stmt.get("sql") or ""), stmt.get("catalog"), stmt.get("schema")
    raise ValueError(f"statement must be a string or an object with 'sql', got {type(stmt).__name__}")


def find_violations(
    team: str, statements: list[Any], grants: list[dict[str, Any]], default_catalog: str | None = None,
    default_schema: str | None = None,
) -> list[dict[str, Any]]:
    """Writes outside the team's write grants. Unresolvable (unqualified, no default) targets are not judged."""
    allowed = {(g["catalog"].lower(), g["schema_name"].lower()) for g in grants if g.get("allow_write")}
    readonly = {(g["catalog"].lower(), g["schema_name"].lower()) for g in grants if not g.get("allow_write")}
    violations: list[dict[str, Any]] = []
    for i, st in enumerate(statements or []):
        sql, cat_d, sch_d = statement_sql(st)
        for cat, sch, shown in write_schemas(sql):
            cat = cat or (cat_d or default_catalog or "").lower() or None
            sch = sch or (sch_d or default_schema or "").lower() or None
            if not cat or not sch:
                continue
            if (cat, sch) in allowed or (cat, "*") in allowed:
                continue
            reason = "read-only grant" if (cat, sch) in readonly else "no write grant"
            violations.append(
                {
                    "statement": i,
                    "target": shown,
                    "catalog": cat,
                    "schema": sch,
                    "message": f"team {team!r} has {reason} on {cat}.{sch}; cannot write to {shown}",
                }
            )
    return violations

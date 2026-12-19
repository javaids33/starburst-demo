"""Pure SQL mining with sqlglot (Trino dialect): join conditions, filter predicates, columns, masked shape.

`mine(sql, catalog, schema)` never raises; unparseable SQL yields an empty result with `ok=False`.
Literals are always masked to `?` (IN lists collapse to `IN (?)`); column qualifiers are stripped from predicates.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

from console_api.core.sqlsafe import fqn as make_fqn

logging.getLogger("sqlglot").setLevel(logging.ERROR)  # SHOW/ALTER ... fall back to Command and warn per query

MAX_SQL = 20000
_QUERYISH = re.compile(r"\s*(?:\(|(?:select|with|insert|create|merge|update|delete)\b)", re.I)
MAX_EXAMPLE = 800


@dataclass
class Mined:
    ok: bool = False
    tables: set[str] = field(default_factory=set)
    # (fqn, partner_fqn, "lcol = rcol")
    joins: set[tuple[str, str, str]] = field(default_factory=set)
    # (fqn, column, masked predicate)
    filters: set[tuple[str, str, str]] = field(default_factory=set)
    columns: set[tuple[str, str]] = field(default_factory=set)
    masked_sql: str = ""
    fingerprint: str = ""


def _mask(node: exp.Expression, strip: bool) -> exp.Expression:
    def lit(n: exp.Expression) -> exp.Expression:
        if isinstance(n, exp.Literal):
            if not n.is_string and n.find_ancestor(exp.Group, exp.Order):
                return n  # GROUP BY 1 / ORDER BY 2 are ordinals, not data
            return exp.Placeholder()
        if strip and isinstance(n, exp.Column) and n.table:
            return exp.column(n.name)
        return n

    def collapse(n: exp.Expression) -> exp.Expression:
        if isinstance(n, exp.In) and n.expressions and all(isinstance(e, exp.Placeholder) for e in n.expressions):
            n.set("expressions", [exp.Placeholder()])
        return n

    return node.copy().transform(lit).transform(collapse)


def mask_sql(node: exp.Expression, strip: bool = True) -> str:
    return _mask(node, strip).sql(dialect="trino")


def _table_fqn(t: exp.Table, catalog: str | None, schema: str | None) -> str | None:
    cat = t.catalog or catalog
    sch = t.db or schema
    if not (cat and sch and t.name):
        return None
    return make_fqn(cat, sch, t.name)


def _conjuncts(e: exp.Expression | None) -> list[exp.Expression]:
    if e is None:
        return []
    if isinstance(e, exp.Where):
        e = e.this
    if isinstance(e, exp.Paren):
        return _conjuncts(e.this)
    if isinstance(e, exp.And):
        return _conjuncts(e.left) + _conjuncts(e.right)
    return [e]


def _scope_tables(sel: exp.Select, ctes: set[str], catalog: str | None, schema: str | None) -> dict[str, str]:
    """alias/name -> fqn for tables that belong directly to this SELECT (not nested subqueries)."""
    out: dict[str, str] = {}
    for t in sel.find_all(exp.Table):
        if t.find_ancestor(exp.Select) is not sel:
            continue
        if not t.db and t.name.lower() in ctes:
            continue
        f = _table_fqn(t, catalog, schema)
        if f:
            out[(t.alias or t.name).lower()] = f
    return out


def _resolve(col: exp.Column, sel: exp.Select, scopes: dict[int, dict[str, str]]) -> str | None:
    cur: exp.Expression | None = sel
    q = col.table.lower() if col.table else ""
    while isinstance(cur, exp.Select):
        sc = scopes.get(id(cur), {})
        if q:
            if q in sc:
                return sc[q]
        elif len(set(sc.values())) == 1 and not _has_derived(cur):
            return next(iter(sc.values()))
        cur = cur.find_ancestor(exp.Select)
    return None


def _has_derived(sel: exp.Select) -> bool:
    for s in sel.find_all(exp.Subquery):
        if s.find_ancestor(exp.Select) is sel and isinstance(s.parent, (exp.From, exp.Join)):
            return True
    return False


def mine(sql: str | None, catalog: str | None = None, schema: str | None = None) -> Mined:
    res = Mined()
    if not sql or len(sql) > MAX_SQL or not _QUERYISH.match(sql):
        return res
    try:
        stmts = sqlglot.parse(sql, read="trino")
    except Exception:
        return res
    tree = next((s for s in stmts if s is not None), None)
    if tree is None:
        return res
    try:
        return _mine_tree(tree, catalog, schema)
    except Exception:
        return res


def _mine_tree(tree: exp.Expression, catalog: str | None, schema: str | None) -> Mined:
    res = Mined(ok=True)
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    selects = list(tree.find_all(exp.Select))
    scopes = {id(s): _scope_tables(s, ctes, catalog, schema) for s in selects}
    for sc in scopes.values():
        res.tables.update(sc.values())

    for sel in selects:
        own = scopes[id(sel)]
        for col in sel.find_all(exp.Column):
            if col.find_ancestor(exp.Select) is not sel:
                continue
            f = _resolve(col, sel, scopes)
            if f and col.name:
                res.columns.add((f, col.name.lower()))
        for eq in sel.find_all(exp.EQ):
            if eq.find_ancestor(exp.Select) is not sel:
                continue
            a, b = eq.left, eq.right
            if isinstance(a, exp.Column) and isinstance(b, exp.Column):
                lf, rf = _resolve(a, sel, scopes), _resolve(b, sel, scopes)
                if lf and rf and lf != rf:
                    res.joins.add((lf, rf, f"{a.name.lower()} = {b.name.lower()}"))
                    res.joins.add((rf, lf, f"{b.name.lower()} = {a.name.lower()}"))
        for join in sel.args.get("joins") or []:
            using = join.args.get("using")
            if using and len(set(own.values())) == 2:
                a, b = sorted(set(own.values()))
                for u in using:
                    n = u.name.lower()
                    res.joins.add((a, b, f"{n} = {n}"))
                    res.joins.add((b, a, f"{n} = {n}"))
        on_conds = [_conjuncts(j.args.get("on")) for j in sel.args.get("joins") or []]
        for c in _conjuncts(sel.args.get("where")) + [x for grp in on_conds for x in grp]:
            cols = [x for x in c.find_all(exp.Column) if x.find_ancestor(exp.Select) is sel]
            fq = {_resolve(x, sel, scopes) for x in cols}
            if len(fq) != 1 or None in fq or not cols:
                continue
            if isinstance(c, exp.EQ) and isinstance(c.left, exp.Column) and isinstance(c.right, exp.Column):
                continue
            res.filters.add((next(iter(fq)), sorted(x.name.lower() for x in cols)[0], mask_sql(c)))

    full = mask_sql(tree, strip=False)
    res.masked_sql = full[:MAX_EXAMPLE]
    res.fingerprint = hashlib.sha1(full.encode()).hexdigest()[:16]
    return res

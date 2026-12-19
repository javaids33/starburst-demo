"""Pure view-definition parser: SQL -> table sources and column edges (sqlglot, trino dialect)."""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import Scope, build_scope

from console_api.core.sqlsafe import fqn

RANK = {"passthrough": 0, "cast": 1, "derived": 2, "aggregate": 3}
NAMES = {v: k for k, v in RANK.items()}
MAX_DEPTH = 40


@dataclass
class ViewLineage:
    tables: list[str] = field(default_factory=list)  # source table fqns
    columns: list[tuple[str, str, str, str]] = field(default_factory=list)  # (src_table, src_col, dst_col, transform)


def _table_fqn(t: exp.Table, catalog: str, schema: str) -> str:
    cat = t.catalog or catalog
    sch = t.db or schema
    return fqn(cat, sch, t.name)


def _classify(e: exp.Expression) -> int:
    inner = e.this if isinstance(e, exp.Alias) else e
    if isinstance(inner, exp.Column):
        return RANK["passthrough"]
    if isinstance(inner, (exp.Cast, exp.TryCast)) and isinstance(inner.this, exp.Column):
        return RANK["cast"]
    if inner.find(exp.AggFunc) is not None:
        return RANK["aggregate"]
    return RANK["derived"]


def _is_union(scope: Scope) -> bool:
    return isinstance(scope.expression, exp.SetOperation)


def _branches(scope: Scope) -> list[Scope]:
    return list(getattr(scope, "set_operation_scopes", None) or getattr(scope, "union_scopes", []))


class _Tracer:
    def __init__(self, catalog: str, schema: str):
        self.catalog = catalog
        self.schema = schema

    def _selects(self, scope: Scope) -> list[exp.Expression]:
        return list(scope.expression.selects)

    def proj_sources(self, scope: Scope, idx: int, depth: int = 0) -> set[tuple[str, str, int]]:
        if depth > MAX_DEPTH:
            return set()
        if _is_union(scope):
            out: set[tuple[str, str, int]] = set()
            for s in _branches(scope):
                out |= self.proj_sources(s, idx, depth + 1)
            return out
        sels = self._selects(scope)
        if idx >= len(sels):
            return set()
        return self.expr_sources(scope, sels[idx], depth + 1)

    def expr_sources(self, scope: Scope, e: exp.Expression, depth: int) -> set[tuple[str, str, int]]:
        rank = _classify(e)
        out: set[tuple[str, str, int]] = set()
        for col in e.find_all(exp.Column):
            if isinstance(col.this, exp.Star):
                continue
            for t, c, r in self.resolve(scope, col.table, col.name.lower(), depth + 1):
                out.add((t, c, max(r, rank)))
        return out

    def resolve(self, scope: Scope, alias: str, name: str, depth: int) -> set[tuple[str, str, int]]:
        if depth > MAX_DEPTH:
            return set()
        if alias:
            src = scope.sources.get(alias)
            srcs = [src] if src is not None else []
        else:
            srcs = list(scope.sources.values())
        if not alias and len(srcs) > 1:
            # unqualified column over several sources: a derived source that exposes the name wins
            owners = [x for x in srcs if isinstance(x, Scope) and self._owns(x, name)]
            if owners:
                srcs = owners
        out: set[tuple[str, str, int]] = set()
        for src in srcs:
            if isinstance(src, exp.Table):
                out.add((_table_fqn(src, self.catalog, self.schema), name, 0))
            elif isinstance(src, Scope):
                idx = self._find(src, name)
                if idx is not None:
                    out |= self.proj_sources(src, idx, depth + 1)
                elif not _is_union(src) and self._has_star(src):
                    out |= self.resolve(src, "", name, depth + 1)
        return out

    def _owns(self, scope: Scope, name: str) -> bool:
        return self._find(scope, name) is not None or (not _is_union(scope) and self._has_star(scope))

    @staticmethod
    def _find(scope: Scope, name: str) -> int | None:
        for i, s in enumerate(scope.expression.selects):
            if s.alias_or_name.lower() == name:
                return i
        return None

    @staticmethod
    def _has_star(scope: Scope) -> bool:
        return any(s.is_star for s in scope.expression.selects)


def parse_view(sql: str, catalog: str, schema: str, view_columns: list[str] | None = None) -> ViewLineage:
    """Parse a view definition. `catalog`/`schema` qualify unqualified references. `view_columns` (the view's
    own column names) lets `SELECT *` projections be expanded to same-named source columns."""
    tree = sqlglot.parse_one(sql, read="trino")
    root = build_scope(tree)
    if root is None:
        raise ValueError("no query scope found in view definition")
    tracer = _Tracer(catalog.lower(), schema.lower())

    tables: dict[str, None] = {}
    for scope in root.traverse():
        for src in scope.sources.values():
            if isinstance(src, exp.Table):
                tables[_table_fqn(src, tracer.catalog, tracer.schema)] = None

    result = ViewLineage(tables=list(tables))
    seen: dict[tuple[str, str, str], int] = {}

    def add(src_t: str, src_c: str, dst_c: str, rank: int) -> None:
        key = (src_t, src_c, dst_c)
        seen[key] = max(seen.get(key, 0), rank)

    top = root
    if _is_union(root):
        first = _branches(root)[0]
        while _is_union(first):
            first = _branches(first)[0]
        names_scope = first
    else:
        names_scope = root
    names = list(names_scope.expression.selects)
    for idx, sel in enumerate(names):
        if sel.is_star or (isinstance(sel, exp.Column) and isinstance(sel.this, exp.Star)):
            qual = sel.table if isinstance(sel, exp.Column) else ""
            for vc in view_columns or []:
                vcl = vc.lower()
                if any(n.alias_or_name.lower() == vcl for n in names if not n.is_star):
                    continue
                for t, c, r in tracer.resolve(names_scope, qual, vcl, 0):
                    add(t, c, vcl, r)
            continue
        dst = sel.alias_or_name.lower()
        if not dst and view_columns and idx < len(view_columns):
            dst = view_columns[idx].lower()
        if not dst:
            continue
        for t, c, r in tracer.proj_sources(top, idx):
            add(t, c, dst, r)
    result.columns = sorted((t, c, d, NAMES[r]) for (t, c, d), r in seen.items())
    return result

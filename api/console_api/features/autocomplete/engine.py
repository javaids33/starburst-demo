"""Suggestion engine: candidates from context, scored by popularity + prefix match."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from console_api.core.sqlsafe import fqn as make_fqn

from . import metadata, popularity
from .tokenizer import Context, TableRef, analyze

KEYWORDS = [
    "SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "JOIN", "LEFT JOIN", "INNER JOIN",
    "RIGHT JOIN", "FULL JOIN", "CROSS JOIN", "ON", "USING", "AS", "AND", "OR", "NOT", "IN", "EXISTS", "BETWEEN",
    "LIKE", "IS NULL", "IS NOT NULL", "CASE", "WHEN", "THEN", "ELSE", "END", "DISTINCT", "UNION", "UNION ALL",
    "INTERSECT", "EXCEPT", "WITH", "OVER", "PARTITION BY", "ASC", "DESC", "INSERT INTO", "CREATE TABLE",
    "CREATE VIEW", "DROP TABLE", "EXPLAIN", "DESCRIBE", "SHOW", "VALUES", "CAST", "OFFSET", "FETCH FIRST",
]

_KIND_BIAS = {"catalog": 3, "schema": 3, "table": 3, "column": 3, "function": 1, "keyword": 0}
_PLAIN_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
MAX_TABLES_FOR_COLUMNS = 8


@dataclass
class Cand:
    kind: str
    label: str
    detail: str = ""
    fqn: str | None = None  # popularity key for tables
    reads: int = 0
    mine: bool = False


def _insert(label: str, kind: str) -> str:
    if kind in ("keyword",):
        return label
    if kind == "function":
        return label + "("
    return label if _PLAIN_IDENT.match(label) else '"' + label.replace('"', '""') + '"'


def _score(c: Cand, prefix: str) -> float:
    s = math.log1p(c.reads) * 10 + _KIND_BIAS.get(c.kind, 0)
    if prefix:
        low, p = c.label.lower(), prefix.lower()
        if low.startswith(p):
            s += 20
            if c.label.startswith(prefix):
                s += 2  # exact-case bonus
        elif p in low:
            s += 5
    if c.mine:
        s += 5
    return s


def _matches(label: str, prefix: str) -> bool:
    return not prefix or prefix.lower() in label.lower()


def _resolve_table(ref: TableRef, catalog: str | None, schema: str | None) -> tuple[str, str, str] | None:
    p = ref.parts
    if len(p) == 3:
        return p[0], p[1], p[2]
    if len(p) == 2 and catalog:
        return catalog, p[0], p[1]
    if len(p) == 1 and catalog and schema:
        return catalog, schema, p[0]
    return None


async def _column_cands(ctx: Any, user: str, triple: tuple[str, str, str]) -> list[Cand]:
    cat, sch, tbl = triple
    cols = await metadata.columns(ctx, cat, sch, tbl)
    key = make_fqn(cat, sch, tbl)
    reads = await popularity.column_reads(ctx, key)
    mine = await popularity.user_columns_7d(ctx, user, key)
    return [Cand("column", n, t, reads=reads.get(n.lower(), 0), mine=n.lower() in mine) for n, t in cols]


async def _table_cands(ctx: Any, user: str, catalog: str, schema: str) -> list[Cand]:
    reads = await popularity.table_reads(ctx)
    mine = await popularity.user_tables_7d(ctx, user)
    out = []
    for name, ttype in await metadata.tables(ctx, catalog, schema):
        key = make_fqn(catalog, schema, name)
        out.append(Cand("table", name, ttype, fqn=key, reads=reads.get(key, 0), mine=key in mine))
    return out


async def _schema_cands(ctx: Any, user: str, catalog: str) -> list[Cand]:
    reads = await popularity.table_reads(ctx)
    mine = await popularity.user_tables_7d(ctx, user)
    out = []
    for name in await metadata.schemas(ctx, catalog):
        pre = make_fqn(catalog, name) + "."
        out.append(Cand("schema", name, catalog,
                        reads=sum(v for k, v in reads.items() if k.startswith(pre)),
                        mine=any(k.startswith(pre) for k in mine)))
    return out


async def _catalog_cands(ctx: Any, user: str) -> list[Cand]:
    reads = await popularity.table_reads(ctx)
    mine = await popularity.user_tables_7d(ctx, user)
    out = []
    for name in await metadata.catalogs(ctx):
        pre = name.lower() + "."
        out.append(Cand("catalog", name, "catalog",
                        reads=sum(v for k, v in reads.items() if k.startswith(pre)),
                        mine=any(k.startswith(pre) for k in mine)))
    return out


async def _qualified(ctx: Any, user: str, c: Context, catalog: str | None, schema: str | None) -> list[Cand]:
    q = c.qualifier
    catalogs = {x.lower() for x in await metadata.catalogs(ctx)}
    if len(q) == 1:
        head = q[0]
        for t in c.tables:  # alias. or table-name.
            tail_matches = t.parts[-1].lower() == head.lower()
            if (t.alias and t.alias.lower() == head.lower()) or (not t.alias and tail_matches):
                triple = _resolve_table(t, catalog, schema)
                if triple:
                    return await _column_cands(ctx, user, triple)
        if head.lower() in catalogs:
            return await _schema_cands(ctx, user, head)
        if catalog:  # schema.table in the default catalog
            if c.table_context:
                return await _table_cands(ctx, user, catalog, head)
            return []
        return []
    if len(q) == 2:
        if q[0].lower() in catalogs:
            return await _table_cands(ctx, user, q[0], q[1])
        if catalog:
            return await _column_cands(ctx, user, (catalog, q[0], q[1]))
        return []
    if len(q) >= 3:
        return await _column_cands(ctx, user, (q[0], q[1], q[2]))
    return []


async def suggest(
    ctx: Any,
    user: str,
    *,
    prefix: str | None = None,
    context_sql: str = "",
    cursor: int | None = None,
    catalog: str | None = None,
    schema: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    c = analyze(context_sql, prefix, cursor)
    cands: list[Cand] = []
    if c.qualifier:
        cands = await _qualified(ctx, user, c, catalog, schema)
    elif c.table_context:
        cands = await _catalog_cands(ctx, user)
        if catalog:
            cands += await _schema_cands(ctx, user, catalog)
            if schema:
                cands += await _table_cands(ctx, user, catalog, schema)
    else:
        seen: set[tuple[str, str, str]] = set()
        for t in c.tables[:MAX_TABLES_FOR_COLUMNS]:
            triple = _resolve_table(t, catalog, schema)
            if triple and tuple(x.lower() for x in triple) not in seen:
                seen.add(tuple(x.lower() for x in triple))
                cands += await _column_cands(ctx, user, triple)
        for name, rtype in await metadata.functions(ctx):
            cands.append(Cand("function", name, rtype))
        cands += [Cand("keyword", k, "keyword") for k in KEYWORDS]
        if not c.tables and c.last:
            cands += await _catalog_cands(ctx, user)
    # dedupe by (kind, label), keep the best-read candidate
    best: dict[tuple[str, str], Cand] = {}
    for x in cands:
        if not _matches(x.label, c.last):
            continue
        k = (x.kind, x.label)
        if k not in best or x.reads > best[k].reads:
            best[k] = x
    scored = sorted(((_score(x, c.last), x) for x in best.values()), key=lambda p: (-p[0], p[1].label.lower()))
    return [
        {
            "kind": x.kind,
            "label": x.label,
            "insert_text": _insert(x.label, x.kind),
            "detail": x.detail,
            "score": round(s, 3),
            "usage_count": x.reads,
        }
        for s, x in scored[: max(1, limit)]
    ]

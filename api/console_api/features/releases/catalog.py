"""Catalog JSON model: normalise, and diff two catalogs into ordered DDL (pure, no I/O).

Format (`trino-console-catalog/1`), as produced by GET /releases/export:

    {"format": "trino-console-catalog/1", "catalog": "iceberg",
     "schemas": {"finance_mart": {
        "tables": {"orders": {"columns": [{"name": "id", "type": "bigint"}]}},
        "views": {"v_orders": {"sql": "SELECT ..."}},
        "materialized_views": {"mv_x": {"sql": "SELECT ..."}}}}}

A flat form is accepted too: {"catalog": "iceberg", "objects": [{"fqn": "iceberg.s.t", "kind": "table",
"columns": [...]}, {"fqn": "iceberg.s.v", "kind": "view", "sql": "..."}]}.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .ddl import qname

FORMAT = "trino-console-catalog/1"


class CatalogError(ValueError):
    pass


@dataclass
class Schema:
    tables: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    views: dict[str, str] = field(default_factory=dict)
    mvs: dict[str, str] = field(default_factory=dict)


@dataclass
class Catalog:
    name: str
    schemas: dict[str, Schema] = field(default_factory=dict)

    def schema(self, name: str) -> Schema:
        return self.schemas.setdefault(name, Schema())


def _cols(raw: Any, where: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for c in raw or []:
        if isinstance(c, dict) and c.get("name") and c.get("type"):
            out.append((str(c["name"]).lower(), str(c["type"]).strip().lower()))
        elif isinstance(c, (list, tuple)) and len(c) == 2:
            out.append((str(c[0]).lower(), str(c[1]).strip().lower()))
        else:
            raise CatalogError(f"{where}: column needs a name and a type")
    return out


def _sql_of(v: Any, where: str) -> str:
    sql = v.get("sql") if isinstance(v, dict) else v
    if not isinstance(sql, str) or not sql.strip():
        raise CatalogError(f"{where}: missing sql")
    return sql.strip().rstrip(";")


def normalize(doc: Any, default_catalog: str | None = None) -> Catalog:
    if not isinstance(doc, dict):
        raise CatalogError("catalog JSON must be an object")
    name = str(doc.get("catalog") or default_catalog or "").lower()
    if not name:
        raise CatalogError("catalog JSON needs a 'catalog' name")
    cat = Catalog(name)
    for sname, s in (doc.get("schemas") or {}).items():
        sch = cat.schema(str(sname).lower())
        s = s or {}
        for t, spec in (s.get("tables") or {}).items():
            sch.tables[str(t).lower()] = _cols((spec or {}).get("columns"), f"{sname}.{t}")
        for v, spec in (s.get("views") or {}).items():
            sch.views[str(v).lower()] = _sql_of(spec, f"view {sname}.{v}")
        for v, spec in (s.get("materialized_views") or {}).items():
            sch.mvs[str(v).lower()] = _sql_of(spec, f"materialized view {sname}.{v}")
    for o in doc.get("objects") or []:
        parts = str(o.get("fqn") or "").lower().split(".")
        if len(parts) != 3:
            raise CatalogError(f"object fqn must be catalog.schema.name: {o.get('fqn')!r}")
        if parts[0] != name:
            raise CatalogError(f"object {o.get('fqn')!r} is not in catalog {name!r}")
        sch, obj, kind = cat.schema(parts[1]), parts[2], str(o.get("kind") or "table").lower()
        if kind == "table":
            sch.tables[obj] = _cols(o.get("columns"), o["fqn"])
        elif kind == "view":
            sch.views[obj] = _sql_of(o, o["fqn"])
        elif kind in ("mv", "materialized_view"):
            sch.mvs[obj] = _sql_of(o, o["fqn"])
        else:
            raise CatalogError(f"{o['fqn']}: unknown kind {kind!r}")
    return cat


def to_json(cat: Catalog) -> dict[str, Any]:
    schemas: dict[str, Any] = {}
    for sname in sorted(cat.schemas):
        s = cat.schemas[sname]
        entry: dict[str, Any] = {"tables": {}, "views": {}, "materialized_views": {}}
        for t in sorted(s.tables):
            entry["tables"][t] = {"columns": [{"name": n, "type": ty} for n, ty in s.tables[t]]}
        for v in sorted(s.views):
            entry["views"][v] = {"sql": s.views[v]}
        for v in sorted(s.mvs):
            entry["materialized_views"][v] = {"sql": s.mvs[v]}
        schemas[sname] = entry
    return {"format": FORMAT, "catalog": cat.name, "schemas": schemas}


def norm_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", sql.strip().rstrip(";")).casefold()


def _order_views(items: dict[str, str]) -> list[str]:
    """Views whose SQL mentions another view of the set come after it (stable; cycles keep input order)."""
    names = sorted(items)
    done: list[str] = []
    pending = list(names)
    while pending:
        progressed = False
        for n in list(pending):
            deps = [o for o in pending if o != n and re.search(rf"(?<![\w$]){re.escape(o)}(?![\w$])", items[n], re.I)]
            if not deps:
                done.append(n)
                pending.remove(n)
                progressed = True
        if not progressed:
            done.extend(pending)
            break
    return done


def diff(cur: Catalog, tgt: Catalog, allow_drops: bool = False) -> list[str]:
    """DDL that turns `cur` into `tgt`, restricted to the schemas `tgt` mentions. Ordered: schemas, tables,
    column changes, views, materialized views, then (only with allow_drops) drops of what `tgt` omits."""
    if cur.name != tgt.name:
        raise CatalogError(f"catalogs differ: {cur.name!r} vs {tgt.name!r}")
    cn = tgt.name
    out_schema: list[str] = []
    out_tables: list[str] = []
    out_cols: list[str] = []
    out_views: list[str] = []
    out_mvs: list[str] = []
    out_drops_views: list[str] = []
    out_drops_tables: list[str] = []
    out_drops_cols: list[str] = []
    out_drops_schema: list[str] = []
    for sname in sorted(tgt.schemas):
        t = tgt.schemas[sname]
        have = cur.schemas.get(sname)
        if have is None:
            out_schema.append(f"CREATE SCHEMA {qname(f'{cn}.{sname}')}")
            have = Schema()
        for tname in sorted(t.tables):
            fq = qname(f"{cn}.{sname}.{tname}")
            want = t.tables[tname]
            if tname not in have.tables:
                body = ",\n".join(f'   "{n}" {ty}' for n, ty in want)
                out_tables.append(f"CREATE TABLE {fq} (\n{body}\n)")
                continue
            have_cols = dict(have.tables[tname])
            want_cols = dict(want)
            for n, ty in want:
                if n not in have_cols:
                    out_cols.append(f'ALTER TABLE {fq} ADD COLUMN "{n}" {ty}')
                elif have_cols[n] != ty:
                    out_cols.append(f'ALTER TABLE {fq} ALTER COLUMN "{n}" SET DATA TYPE {ty}')
            if allow_drops:
                for n in have_cols:
                    if n not in want_cols:
                        out_drops_cols.append(f'ALTER TABLE {fq} DROP COLUMN "{n}"')
        for vname in _order_views(t.views):
            fq = qname(f"{cn}.{sname}.{vname}")
            if vname not in have.views:
                out_views.append(f"CREATE VIEW {fq} AS\n{t.views[vname]}")
            elif norm_sql(have.views[vname]) != norm_sql(t.views[vname]):
                out_views.append(f"CREATE OR REPLACE VIEW {fq} AS\n{t.views[vname]}")
        for mname in sorted(t.mvs):
            fq = qname(f"{cn}.{sname}.{mname}")
            if mname not in have.mvs:
                out_mvs.append(f"CREATE MATERIALIZED VIEW {fq} AS\n{t.mvs[mname]}")
            elif norm_sql(have.mvs[mname]) != norm_sql(t.mvs[mname]):
                out_mvs.append(f"CREATE OR REPLACE MATERIALIZED VIEW {fq} AS\n{t.mvs[mname]}")
        if allow_drops:
            for vname in sorted(set(have.views) - set(t.views)):
                out_drops_views.append(f"DROP VIEW {qname(f'{cn}.{sname}.{vname}')}")
            for mname in sorted(set(have.mvs) - set(t.mvs)):
                out_drops_views.append(f"DROP MATERIALIZED VIEW {qname(f'{cn}.{sname}.{mname}')}")
            for tname in sorted(set(have.tables) - set(t.tables)):
                out_drops_tables.append(f"DROP TABLE {qname(f'{cn}.{sname}.{tname}')}")
    return (
        out_schema + out_tables + out_cols + out_views + out_mvs
        + out_drops_views + out_drops_cols + out_drops_tables + out_drops_schema
    )

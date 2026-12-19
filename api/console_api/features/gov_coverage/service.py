"""gov_coverage: pure coverage evaluation plus the three reads it needs (inventory, contacts, tags).

Reads only: gov_inventory_objects (tables and views, not dropped; MV backing tables __vN and sample
catalogs excluded), gov_tags_contacts and gov_tags_tags (keys
sensitivity and description). Inheritance is applied in Python with the same rule as gov_tags: the closest
ancestor (table, schema, catalog) with a non-empty value wins.
"""

from __future__ import annotations

from typing import Any

from console_api.core.sqlsafe import split_fqn

FIELDS = ("owner", "team", "oncall", "support_channel", "description", "sensitivity")
CONTACT_FIELDS = ("owner", "team", "oncall", "support_channel")
TAG_KEYS = ("sensitivity", "description")


def _filled(value: Any) -> bool:
    return value is not None and str(value).strip() != ""


def closest_value(fqn: str, values_by_fqn: dict[str, dict[str, Any]], field: str) -> Any | None:
    """Closest ancestor-or-self of fqn with a non-empty `field`; None when no ancestor sets it."""
    parts = split_fqn(fqn)
    for i in range(len(parts), 0, -1):
        value = (values_by_fqn.get(".".join(parts[:i])) or {}).get(field)
        if _filled(value):
            return value
    return None


def evaluate(
    objects: list[dict[str, Any]],
    contacts: list[dict[str, Any]],
    tags: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Pure: one row per table with its effective value for every coverage field (None when missing)."""
    contacts_by = {c["fqn"]: c for c in contacts}
    tags_by: dict[str, dict[str, Any]] = {}
    for t in tags:
        tags_by.setdefault(t["fqn"], {})[t["key"]] = t["value"]

    rows: list[dict[str, Any]] = []
    for obj in objects:
        fqn = obj["fqn"]
        values: dict[str, Any] = {}
        for f in CONTACT_FIELDS:
            v = closest_value(fqn, contacts_by, f)
            values[f] = v if _filled(v) else None
        description = closest_value(fqn, tags_by, "description")
        if not _filled(description):
            description = obj.get("trino_comment")
        values["description"] = description if _filled(description) else None
        sensitivity = closest_value(fqn, tags_by, "sensitivity")
        values["sensitivity"] = sensitivity if _filled(sensitivity) else None
        rows.append({
            "fqn": fqn,
            "catalog": obj.get("catalog"),
            "schema_name": obj.get("schema_name"),
            "table_name": obj.get("table_name"),
            **values,
        })
    return rows


def _pct(n: int, total: int) -> float:
    return round(100.0 * n / total, 1) if total else 0.0


def _aggregate(rows: list[dict[str, Any]], **identity: Any) -> dict[str, Any]:
    tables = len(rows)
    covered = {f: sum(1 for r in rows if r[f] is not None) for f in FIELDS}
    cells = tables * len(FIELDS)
    return {
        **identity,
        "tables": tables,
        "covered": covered,
        "pct": {f: _pct(covered[f], tables) for f in FIELDS},
        "overall_pct": _pct(sum(covered.values()), cells),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pure: totals, per catalog and per schema (catalog.schema) coverage percentages."""
    by_catalog: dict[str, list[dict[str, Any]]] = {}
    by_schema: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        by_catalog.setdefault(r["catalog"], []).append(r)
        by_schema.setdefault((r["catalog"], r["schema_name"] or ""), []).append(r)
    return {
        "fields": list(FIELDS),
        "total": _aggregate(rows),
        "catalogs": [_aggregate(by_catalog[c], catalog=c) for c in sorted(by_catalog)],
        "items": [
            _aggregate(by_schema[(c, s)], catalog=c, schema=s, schema_fqn=f"{c}.{s}")
            for c, s in sorted(by_schema)
        ],
    }


def gaps(
    rows: list[dict[str, Any]],
    missing: str,
    *,
    catalog: str | None = None,
    schema: str | None = None,
) -> list[dict[str, Any]]:
    """Pure: tables with no value for `missing`. schema is 'catalog.schema' or a bare schema name."""
    out = []
    for r in rows:
        if r[missing] is not None:
            continue
        if catalog and r["catalog"] != catalog:
            continue
        if schema:
            if "." in schema:
                if f"{r['catalog']}.{r['schema_name']}" != schema:
                    continue
            elif r["schema_name"] != schema:
                continue
        out.append({
            "fqn": r["fqn"],
            "catalog": r["catalog"],
            "schema_name": r["schema_name"],
            "table_name": r["table_name"],
            "missing": missing,
            "values": {f: r[f] for f in FIELDS},
        })
    return sorted(out, key=lambda g: g["fqn"])


# Sample/scratch catalogs are out of scope unless asked for with an explicit catalog filter.
EXCLUDED_CATALOGS = ("tpch", "tpcds", "memory", "system", "jmx")
# Managed-MV physical backing tables (<mv>__v<N>) are implementation detail; the logical MV is the view.
BACKING_TABLE_RE = r"__v[0-9]+$"

OBJECTS_SQL = (
    "SELECT fqn, catalog, schema_name, table_name, trino_comment FROM gov_inventory_objects "
    "WHERE level IN ('table', 'view') AND NOT dropped "
    "AND coalesce(table_name, '') !~ %s "
    "AND ((%s::text IS NULL AND NOT (catalog = ANY(%s))) OR catalog = %s) ORDER BY fqn"
)
CONTACTS_SQL = "SELECT fqn, owner, team, oncall, support_channel FROM gov_tags_contacts"
TAGS_SQL = "SELECT fqn, key, value FROM gov_tags_tags WHERE key = ANY(%s)"


async def load_rows(ctx: Any, catalog: str | None = None) -> list[dict[str, Any]]:
    """Read the three source relations and evaluate every table in scope."""
    cat = catalog.lower() if catalog else None
    objects = await ctx.db.fetch(OBJECTS_SQL, BACKING_TABLE_RE, cat, list(EXCLUDED_CATALOGS), cat)
    contacts = await ctx.db.fetch(CONTACTS_SQL)
    tags = await ctx.db.fetch(TAGS_SQL, list(TAG_KEYS))
    return evaluate(objects, contacts, tags)

"""Small Trino metadata helpers shared by the built-in bundle providers (read-only, source starkey-bundle_export)."""

from __future__ import annotations

from typing import Any

from starkey_api.core.sqlsafe import fqn, quote_ident, sql_literal, validate_ident

SOURCE = "starkey-bundle_export"
HIDDEN_SCHEMAS = {"information_schema"}


async def q(ctx: Any, sql: str) -> list[list[Any]]:
    res = await ctx.trino.execute_checked(sql, source=SOURCE)
    return res.rows


async def list_schemas(ctx: Any, catalog: str) -> list[str]:
    rows = await q(ctx, f"SHOW SCHEMAS FROM {quote_ident(catalog)}")
    return sorted(str(r[0]).lower() for r in rows if str(r[0]).lower() not in HIDDEN_SCHEMAS)


async def list_catalogs(ctx: Any) -> list[str]:
    rows = await q(ctx, "SHOW CATALOGS")
    return sorted(str(r[0]).lower() for r in rows)


async def managed_set(ctx: Any) -> set[str]:
    """Canonical fqns owned by managed_mv (view and physical tables); regenerated on import, never exported."""
    svc = ctx.registry.service("managed_mv")
    if svc is None:
        return set()
    try:
        return {str(x).lower() for x in await svc.managed_fqns()}
    except Exception:  # noqa: BLE001 - a broken MV registry must not break the export, but is logged
        ctx.log.warning("bundle_export: managed_mv.managed_fqns() failed; managed objects not excluded", exc_info=True)
        return set()


async def list_objects(ctx: Any, catalog: str, schema: str) -> list[tuple[str, str]]:
    """[(name, 'table'|'view')] sorted, excluding managed_mv objects and $-suffixed metadata names."""
    rows = await q(
        ctx,
        f"SELECT table_name, table_type FROM {quote_ident(catalog)}.information_schema.tables "
        f"WHERE table_schema = {sql_literal(schema)} ORDER BY table_name",
    )
    managed = await managed_set(ctx)
    out: list[tuple[str, str]] = []
    for name, ttype in rows:
        name = str(name)
        if "$" in name or fqn(catalog, schema, name) in managed:
            continue
        out.append((name, "view" if "VIEW" in str(ttype).upper() else "table"))
    return sorted(out)


def check_schema_ref(ref: str) -> tuple[str, str]:
    parts = ref.split(".")
    if len(parts) != 2:
        raise ValueError(f"schema must be '<catalog>.<schema>': {ref!r}")
    return validate_ident(parts[0]).lower(), validate_ident(parts[1]).lower()

"""Catalog inventory through Trino information_schema (source console-internal, never user workload)."""

from __future__ import annotations

import logging
import re
from typing import Any

from console_api.core.tags import console_tags

log = logging.getLogger("console.dataset_heat")
INTERNAL_SOURCE = "console-internal"
PHYSICAL_RE = re.compile(r"^(?P<view>.+)__v\d+$")


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


async def _rows(trino: Any, sql: str) -> list[list[Any]]:
    res = await trino.execute(sql, source=INTERNAL_SOURCE, client_tags=console_tags("dataset_heat", kind="inventory"),
                              timeout_s=120.0)
    if res.error is not None:
        raise RuntimeError(res.error.message)
    return [list(r) for r in res.rows]


async def refresh(ctx: Any, cfg: dict[str, Any], mv_fqns: set[str]) -> dict[str, Any]:
    """List every object of every non-excluded catalog and upsert dataset_heat_objects. Returns counts."""
    if ctx.trino is None:
        return {"error": "trino client is not available", "objects": 0}
    skip = set(cfg["exclude_catalogs"])
    try:
        catalogs = [(str(c), str(k)) for c, k in await _rows(
            ctx.trino, "SELECT catalog_name, connector_name FROM system.metadata.catalogs ORDER BY 1")]
    except Exception as e:
        log.warning("dataset_heat inventory: listing catalogs failed: %s", e)
        return {"error": str(e), "objects": 0}
    total, failed = 0, []
    for catalog, connector in catalogs:
        if catalog in skip:
            continue
        try:
            rows = await _rows(
                ctx.trino,
                "SELECT table_schema, table_name, table_type "
                f"FROM {_q(catalog)}.information_schema.tables WHERE table_schema <> 'information_schema'",
            )
        except Exception as e:
            log.warning("dataset_heat inventory: %s failed: %s", catalog, e)
            failed.append(catalog)
            continue
        objs = []
        for schema, name, ttype in rows:
            f = f"{catalog}.{schema}.{name}".lower()
            m = PHYSICAL_RE.match(f)
            if m and m.group("view") in mv_fqns:
                continue  # a managed MV's physical version is part of the MV
            kind = "view" if str(ttype).upper() == "VIEW" else "table"
            objs.append((f, catalog.lower(), str(schema).lower(), str(name).lower(), kind, connector))
        if objs:
            await ctx.db.executemany(
                "INSERT INTO dataset_heat_objects (fqn, catalog, schema_name, name, kind, connector, present, "
                "first_seen, last_seen) VALUES (%s, %s, %s, %s, %s, %s, true, now(), now()) "
                "ON CONFLICT (fqn) DO UPDATE SET kind = EXCLUDED.kind, connector = EXCLUDED.connector, "
                "present = true, last_seen = now()",
                objs,
            )
        await ctx.db.execute(
            "UPDATE dataset_heat_objects SET present = false WHERE catalog = %s AND present AND NOT (fqn = ANY(%s))",
            catalog.lower(), [o[0] for o in objs],
        )
        total += len(objs)
    # Objects of catalogs that were dropped, or are now excluded, are gone from the inventory too: otherwise a
    # deleted catalog's tables stay "dormant, safe to delete" cleanup candidates forever.
    kept = [c.lower() for c, _ in catalogs if c not in skip]
    await ctx.db.execute(
        "UPDATE dataset_heat_objects SET present = false WHERE present AND NOT (catalog = ANY(%s))", kept,
    )
    return {"objects": total, "failed_catalogs": failed}

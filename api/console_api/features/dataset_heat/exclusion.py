"""System and metadata objects never belong in the heat inventory, ratings or cleanup candidates.

Excluded: the `system` and `jmx` catalogs, any schema named `system` or `information_schema` in any catalog, the
console's own internal schemas (`console_meta` is the Iceberg workflow-state mirror, `console`/`console_public` the
control-plane Postgres schemas), and Iceberg metadata tables (`t$snapshots`, `t$files`, ...)."""

from __future__ import annotations

import os
from typing import Any

SYSTEM_CATALOGS = frozenset({"system", "jmx"})
SYSTEM_SCHEMAS = frozenset({
    "system", "information_schema", "console_meta", "console", "console_public",
    os.environ.get("CONSOLE_WORKFLOW_STATE_SCHEMA", "console_meta").lower(),
})


def is_excluded_parts(catalog: str, schema: str, name: str | None = None) -> bool:
    if catalog.lower() in SYSTEM_CATALOGS or schema.lower() in SYSTEM_SCHEMAS:
        return True
    return name is not None and "$" in name


def is_excluded(fqn: str) -> bool:
    parts = fqn.lower().split(".", 2)
    if len(parts) < 2:
        return True
    return is_excluded_parts(parts[0], parts[1], parts[2] if len(parts) == 3 else None)


async def purge(db: Any) -> dict[str, int]:
    """Recompute path for rows stored before the exclusion existed: drop their rollups, hide their inventory rows."""
    cats, schemas = sorted(SYSTEM_CATALOGS), sorted(SYSTEM_SCHEMAS)
    pred = ("(split_part(fqn, '.', 1) = ANY(%s) OR split_part(fqn, '.', 2) = ANY(%s) "
            "OR split_part(fqn, '.', 3) LIKE '%%$%%')")
    n_daily = await db.execute(f"DELETE FROM dataset_heat_daily WHERE {pred}", cats, schemas)
    n_objs = await db.execute(f"DELETE FROM dataset_heat_objects WHERE {pred}", cats, schemas)
    return {"daily_rows_removed": int(n_daily or 0), "objects_removed": int(n_objs or 0)}

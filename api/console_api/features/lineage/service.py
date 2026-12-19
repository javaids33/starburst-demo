"""Registry service 'lineage' (frozen signature in api_core.md)."""

from __future__ import annotations

from typing import Any

from console_api.core.sqlsafe import split_fqn

from . import graph as g


class LineageService:
    def __init__(self, ctx: Any):
        self.ctx = ctx

    async def upstream(self, fqn: str, depth: int = 5) -> list[dict[str, Any]]:
        return await g.reachable(self.ctx.db, fqn.lower(), "up", depth)

    async def downstream(self, fqn: str, depth: int = 5) -> list[dict[str, Any]]:
        return await g.reachable(self.ctx.db, fqn.lower(), "down", depth)

    async def graph(self, root: str, direction: str = "both", depth: int = 3, columns: bool = False) -> dict[str, Any]:
        return await g.graph(self.ctx.db, root.lower(), direction, depth, columns)

    async def column_upstream(self, fqn_col: str, depth: int = 5) -> list[dict[str, Any]]:
        table, col = split_column(fqn_col)
        return await g.column_walk(self.ctx.db, table, col, "up", depth)

    async def column_downstream(self, fqn_col: str, depth: int = 5) -> list[dict[str, Any]]:
        table, col = split_column(fqn_col)
        return await g.column_walk(self.ctx.db, table, col, "down", depth)


def split_column(fqn_col: str) -> tuple[str, str]:
    parts = split_fqn(fqn_col)
    if len(parts) != 4:
        raise ValueError(f"expected catalog.schema.table.column: {fqn_col!r}")
    return ".".join(parts[:3]), parts[3]


async def startup(ctx: Any) -> None:
    ctx.registry.register("service", "lineage", LineageService(ctx))

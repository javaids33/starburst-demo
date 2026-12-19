"""/api/v1/lineage_ui"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import get_ctx
from console_api.core.sqlsafe import split_fqn

from .decorate import decorate

router = APIRouter()


async def _decorated(
    root: str,
    direction: Literal["up", "down", "both"] = "both",
    depth: int = Query(3, ge=1, le=10),
    columns: bool = False,
    versions: bool = False,
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        root = ".".join(split_fqn(root))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    lin = ctx.registry.service("lineage")
    if lin is None:
        raise HTTPException(503, "lineage service unavailable")
    graph = await lin.graph(root, direction, depth, columns)
    return await decorate(ctx, graph, versions)


router.add_api_route("/decorated", _decorated, methods=["GET"])
router.add_api_route("/decorated/", _decorated, methods=["GET"], include_in_schema=False)

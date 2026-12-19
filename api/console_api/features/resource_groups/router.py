"""HTTP API: /api/v1/resource_groups (groups tree, selectors CRUD + test, live status). Writes are admin only."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx, require_admin

from .model import (
    GroupIn,
    SelectorIn,
    SelectorPatch,
    SelectorTest,
    build_tree,
    dump_tags,
    group_paths,
    pick_selector,
    rollup_status,
    selector_row,
    validate_tree,
)

router = APIRouter()

T = "trino_rg"
GROUP_COLS = (
    "resource_group_id, name, soft_memory_limit, max_queued, soft_concurrency_limit, hard_concurrency_limit, "
    "scheduling_policy, scheduling_weight, jmx_export, soft_cpu_limit, hard_cpu_limit, parent"
)
STATUS_SQL = (
    "SELECT array_join(resource_group_id, '.') AS grp, "
    "count_if(state IN ('RUNNING', 'PLANNING', 'STARTING', 'FINISHING')) AS running, "
    "count_if(state IN ('QUEUED', 'WAITING_FOR_RESOURCES')) AS queued, "
    "count_if(\"end\" > current_timestamp - INTERVAL '15' MINUTE) AS recent "
    "FROM system.runtime.queries WHERE resource_group_id IS NOT NULL GROUP BY 1"
)


class GroupsBody(BaseModel):
    groups: list[GroupIn]


async def _group_rows(db: Any) -> list[dict[str, Any]]:
    return await db.fetch(f"SELECT {GROUP_COLS} FROM {T}.resource_groups ORDER BY resource_group_id")


async def _selector_rows(db: Any) -> list[dict[str, Any]]:
    return await db.fetch(
        f"SELECT id, resource_group_id, priority, user_regex, source_regex, query_type, client_tags "
        f"FROM {T}.selectors ORDER BY priority DESC, id"
    )


async def _audit(ctx: Ctx, actor: str, action: str, detail: dict[str, Any]) -> None:
    from console_api.core.db import Jsonb

    try:
        await ctx.db.execute(
            "INSERT INTO resource_groups_audit (actor, action, detail) VALUES (%s, %s, %s)",
            actor, action, Jsonb(detail),
        )
    except Exception:  # audit is best effort
        ctx.log.warning("resource_groups audit write failed", exc_info=True)


def _leaf_ids(rows: list[dict[str, Any]]) -> set[int]:
    parents = {r["parent"] for r in rows if r.get("parent") is not None}
    return {r["resource_group_id"] for r in rows if r["resource_group_id"] not in parents}


# ------------------------------------------------------------------ groups


@router.get("/groups")
@router.get("/groups/")
async def get_groups(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await _group_rows(ctx.db)
    return {"items": build_tree(rows), "total": len(rows)}


@router.put("/groups", dependencies=[Depends(require_admin)])
@router.put("/groups/", dependencies=[Depends(require_admin)], include_in_schema=False)
async def put_groups(
    body: GroupsBody,
    force: bool = Query(False, description="allow deleting groups that still have selectors"),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    errors = validate_tree(body.groups)
    if errors:
        raise HTTPException(422, "; ".join(errors))
    keep: set[int] = set()
    created = updated = 0
    async with ctx.db.transaction() as tx:
        cur_rows = await tx.fetch(f"SELECT resource_group_id FROM {T}.resource_groups")
        existing = {r["resource_group_id"] for r in cur_rows}

        async def save(n: GroupIn, parent: int | None) -> None:
            nonlocal created, updated
            vals = (
                n.name, n.soft_memory_limit, n.max_queued, n.soft_concurrency_limit, n.hard_concurrency_limit,
                n.scheduling_policy, n.scheduling_weight, n.jmx_export, n.soft_cpu_limit, n.hard_cpu_limit, parent,
            )  # fmt: skip
            if n.id is not None and n.id in existing:
                await tx.execute(
                    f"UPDATE {T}.resource_groups SET name=%s, soft_memory_limit=%s, max_queued=%s, "
                    "soft_concurrency_limit=%s, hard_concurrency_limit=%s, scheduling_policy=%s, scheduling_weight=%s, "
                    "jmx_export=%s, soft_cpu_limit=%s, hard_cpu_limit=%s, parent=%s WHERE resource_group_id=%s",
                    *vals, n.id,
                )  # fmt: skip
                gid = n.id
                updated += 1
            else:
                gid = await tx.fetchval(
                    f"INSERT INTO {T}.resource_groups (name, soft_memory_limit, max_queued, soft_concurrency_limit, "
                    "hard_concurrency_limit, scheduling_policy, scheduling_weight, jmx_export, soft_cpu_limit, "
                    "hard_cpu_limit, parent) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING resource_group_id",
                    *vals,
                )
                created += 1
            keep.add(int(gid))
            for c in n.children:
                await save(c, int(gid))

        for root in body.groups:
            await save(root, None)
        gone = sorted(existing - keep)
        if gone:
            used = await tx.fetch(
                f"SELECT DISTINCT resource_group_id FROM {T}.selectors WHERE resource_group_id = ANY(%s)", gone
            )
            if used and not force:
                raise HTTPException(
                    409, f"groups {[u['resource_group_id'] for u in used]} still have selectors; pass force=true"
                )
            await tx.execute(f"DELETE FROM {T}.resource_groups WHERE resource_group_id = ANY(%s)", gone)
        rows = await tx.fetch(f"SELECT {GROUP_COLS} FROM {T}.resource_groups ORDER BY resource_group_id")
        # selectors may only target leaf groups (Trino rejects the whole config otherwise)
        leaves = _leaf_ids(rows)
        bad = await tx.fetch(f"SELECT DISTINCT resource_group_id FROM {T}.selectors")
        non_leaf = [b["resource_group_id"] for b in bad if b["resource_group_id"] not in leaves]
        if non_leaf:
            raise HTTPException(409, f"selectors point at non-leaf groups {non_leaf}; move or delete them first")
    await _audit(ctx, str(user), "groups.put", {"created": created, "updated": updated, "deleted": len(gone)})
    return {"items": build_tree(rows), "total": len(rows), "created": created, "updated": updated, "deleted": len(gone)}


# ------------------------------------------------------------------ selectors


async def _validate_target(db: Any, group_id: int) -> None:
    rows = await _group_rows(db)
    if group_id not in {r["resource_group_id"] for r in rows}:
        raise HTTPException(422, f"unknown group_id {group_id}")
    if group_id not in _leaf_ids(rows):
        raise HTTPException(422, "selectors must target a leaf group")


@router.get("/selectors")
@router.get("/selectors/")
async def list_selectors(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    paths = group_paths(await _group_rows(ctx.db))
    items = [selector_row(r, paths) for r in await _selector_rows(ctx.db)]
    return {"items": items, "total": len(items)}


@router.post("/selectors", dependencies=[Depends(require_admin)], status_code=201)
@router.post("/selectors/", dependencies=[Depends(require_admin)], status_code=201, include_in_schema=False)
async def create_selector(
    body: SelectorIn, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    await _validate_target(ctx.db, body.group_id)
    row = await ctx.db.fetchrow(
        f"INSERT INTO {T}.selectors (resource_group_id, priority, user_regex, source_regex, client_tags, query_type) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id, resource_group_id, priority, user_regex, source_regex, "
        "query_type, client_tags",
        body.group_id, body.priority, body.user_regex, body.source_regex, dump_tags(body.client_tags), body.query_type,
    )  # fmt: skip
    await _audit(ctx, str(user), "selector.create", {"group_id": body.group_id, "priority": body.priority})
    return selector_row(row or {}, None)


@router.patch("/selectors/{selector_id}", dependencies=[Depends(require_admin)])
async def patch_selector(
    selector_id: int, body: SelectorPatch, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    cur = await ctx.db.fetchrow(
        f"SELECT id, resource_group_id, priority, user_regex, source_regex, query_type, client_tags "
        f"FROM {T}.selectors WHERE id = %s",
        selector_id,
    )
    if cur is None:
        raise HTTPException(404, "selector not found")
    merged = selector_row(cur)
    data = body.model_dump(exclude_unset=True)
    merged.update({k: v for k, v in data.items() if k != "group_id"})
    if data.get("group_id") is not None:
        merged["group_id"] = data["group_id"]
    try:
        checked = SelectorIn(
            group_id=merged["group_id"], priority=merged["priority"], user_regex=merged["user_regex"] or None,
            source_regex=merged["source_regex"] or None, client_tags=merged["client_tags"] or [],
            query_type=merged["query_type"] or None,
        )  # fmt: skip
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    await _validate_target(ctx.db, checked.group_id)
    row = await ctx.db.fetchrow(
        f"UPDATE {T}.selectors SET resource_group_id=%s, priority=%s, user_regex=%s, source_regex=%s, "
        "client_tags=%s, query_type=%s WHERE id=%s RETURNING id, resource_group_id, priority, user_regex, "
        "source_regex, query_type, client_tags",
        checked.group_id, checked.priority, checked.user_regex, checked.source_regex,
        dump_tags(checked.client_tags), checked.query_type, selector_id,
    )  # fmt: skip
    await _audit(ctx, str(user), "selector.update", {"id": selector_id})
    return selector_row(row or {}, None)


@router.delete("/selectors/{selector_id}", dependencies=[Depends(require_admin)])
async def delete_selector(
    selector_id: int, ctx: Ctx = Depends(get_ctx), user: str = Depends(current_user)
) -> dict[str, Any]:
    n = await ctx.db.execute(f"DELETE FROM {T}.selectors WHERE id = %s", selector_id)
    if not n:
        raise HTTPException(404, "selector not found")
    await _audit(ctx, str(user), "selector.delete", {"id": selector_id})
    return {"deleted": selector_id}


@router.post("/selectors/test")
async def test_selectors(body: SelectorTest, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Which selector (and group) would a query with this user/source/tags/type land in. Writes nothing."""
    groups = await _group_rows(ctx.db)
    paths = group_paths(groups)
    sels = [selector_row(r, paths) for r in await _selector_rows(ctx.db)]
    hit = pick_selector(sels, body)
    return {
        "matched": hit is not None,
        "selector": hit,
        "group_id": hit["group_id"] if hit else None,
        "group_path": hit["group_path"] if hit else None,
    }


# ------------------------------------------------------------------ status


@router.get("/status")
@router.get("/status/")
async def status(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    """Live running/queued per group from system.runtime.queries (counts roll up to ancestors)."""
    paths = group_paths(await _group_rows(ctx.db))
    if ctx.trino is None:
        raise HTTPException(503, "trino client unavailable")
    res = await ctx.trino.execute(STATUS_SQL, user="console", source="console-internal", timeout_s=20)
    if res.error:
        raise HTTPException(502, f"trino: {res.error.message}")
    items = rollup_status(res.rows, paths)
    roots = {p.split(".")[0] for p in paths.values()}
    # The DB manager is live when queries report a group under one of our root groups.
    active = any(str(r[0] or "").split(".")[0] in roots for r in res.rows)
    return {"items": items, "total": len(items), "active": active}

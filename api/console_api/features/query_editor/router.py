"""query_editor HTTP API (mounted at /api/v1/query_editor).

Saved queries: a row is visible to its owner and, when `shared`, to every user. Only the owner may update or
delete. Private rows of other users answer 404 (existence is not revealed); shared rows answer 403 for writes.
History reads `query_events` rows written by the editor (source 'console-editor') for the calling user.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from console_api.core.context import Ctx
from console_api.core.deps import User, current_user, get_ctx, is_admin

router = APIRouter()

EDITOR_SOURCE = "console-editor"
MAX_SQL_CHARS = 200_000
MAX_TAGS = 50

_COLS = "id, owner, title, sql, catalog, schema_name, description, tags, shared, starred_by, updated_at"
_UPDATABLE = ("title", "sql", "catalog", "schema_name", "description", "tags", "shared")
_NOT_NULL = ("title", "sql", "tags", "shared")


class SavedIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    sql: str = Field(min_length=1, max_length=MAX_SQL_CHARS)
    catalog: str | None = Field(default=None, max_length=200)
    schema_name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    tags: list[str] = Field(default_factory=list, max_length=MAX_TAGS)
    shared: bool = False


class SavedPatch(BaseModel):
    """PUT body: only the fields present in the request are changed."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    sql: str | None = Field(default=None, min_length=1, max_length=MAX_SQL_CHARS)
    catalog: str | None = Field(default=None, max_length=200)
    schema_name: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = Field(default=None, max_length=MAX_TAGS)
    shared: bool | None = None


def normalize_tags(tags: list[str]) -> list[str]:
    """Strip whitespace, drop empties and duplicates, keep first-seen order."""
    out: list[str] = []
    for tag in tags:
        t = tag.strip()
        if t and t not in out:
            out.append(t)
    return out


def like_pattern(term: str) -> str:
    """Substring ILIKE pattern with %, _ and \\ in the term escaped."""
    esc = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{esc}%"


def _view(row: dict[str, Any], user: str) -> dict[str, Any]:
    return {
        "id": str(row["id"]),
        "owner": row["owner"],
        "title": row["title"],
        "sql": row["sql"],
        "catalog": row["catalog"],
        "schema_name": row["schema_name"],
        "description": row["description"],
        "tags": list(row["tags"] or []),
        "shared": bool(row["shared"]),
        "starred": user in (row["starred_by"] or []),
        "updated_at": row["updated_at"].isoformat() if isinstance(row["updated_at"], datetime) else row["updated_at"],
    }


def _history_view(row: dict[str, Any]) -> dict[str, Any]:
    end = row["end_time"]
    return {
        "query_id": row["query_id"],
        "state": row["state"],
        "sql": row["sql"],
        "end_time": end.isoformat() if isinstance(end, datetime) else end,
        "wall_s": row["wall_s"],
        "output_rows": row["output_rows"],
        "error_code": row["error_code"],
    }


def _as_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise HTTPException(404, "saved query not found") from None


async def _visible(ctx: Ctx, user: User, saved_id: str) -> dict[str, Any]:
    """The row when the caller may see it (own, or shared); otherwise 404."""
    row = await ctx.db.fetchrow(f"SELECT {_COLS} FROM query_editor_saved WHERE id = %s", _as_id(saved_id))
    if row is None or (row["owner"] != str(user) and not row["shared"]):
        raise HTTPException(404, "saved query not found")
    return row


def _owner_only(row: dict[str, Any], user: User) -> None:
    if row["owner"] != str(user):
        raise HTTPException(403, "only the owner can change this saved query")


@router.get("/saved")
async def list_saved(
    q: str | None = None,
    tag: str | None = None,
    mine: bool = False,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Saved queries the caller can see (own and shared); `mine=true` restricts to own rows."""
    me = str(user)
    where = ["owner = %s"] if mine else ["(owner = %s OR shared)"]
    args: list[Any] = [me]
    if q:
        where.append("(title ILIKE %s OR coalesce(description, '') ILIKE %s OR sql ILIKE %s)")
        pat = like_pattern(q)
        args.extend([pat, pat, pat])
    if tag:
        where.append("%s = ANY(tags)")
        args.append(tag)
    clause = " AND ".join(where)
    total = await ctx.db.fetchval(f"SELECT count(*) FROM query_editor_saved WHERE {clause}", *args)
    rows = await ctx.db.fetch(
        f"SELECT {_COLS} FROM query_editor_saved WHERE {clause} ORDER BY updated_at DESC, id LIMIT %s OFFSET %s",
        *args,
        limit,
        offset,
    )
    return {"items": [_view(r, me) for r in rows], "total": int(total or 0)}


@router.post("/saved")
async def create_saved(
    body: SavedIn,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "INSERT INTO query_editor_saved (owner, title, sql, catalog, schema_name, description, tags, shared) "
        f"VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {_COLS}",
        str(user),
        body.title,
        body.sql,
        body.catalog,
        body.schema_name,
        body.description,
        normalize_tags(body.tags),
        body.shared,
    )
    return _view(row, str(user))


@router.get("/saved/{saved_id}")
async def get_saved(
    saved_id: str,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    return _view(await _visible(ctx, user, saved_id), str(user))


@router.put("/saved/{saved_id}")
async def update_saved(
    saved_id: str,
    body: SavedPatch,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    row = await _visible(ctx, user, saved_id)
    _owner_only(row, user)
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if k in _UPDATABLE}
    for key in _NOT_NULL:
        if key in changes and changes[key] is None:
            raise HTTPException(422, f"{key} cannot be null")
    if not changes:
        return _view(row, str(user))
    if "tags" in changes:
        changes["tags"] = normalize_tags(changes["tags"])
    # Column names come from the fixed _UPDATABLE whitelist; values are bound parameters.
    sets = ", ".join(f"{k} = %s" for k in changes)
    updated = await ctx.db.fetchrow(
        f"UPDATE query_editor_saved SET {sets}, updated_at = now() WHERE id = %s RETURNING {_COLS}",
        *changes.values(),
        str(row["id"]),
    )
    return _view(updated, str(user))


@router.delete("/saved/{saved_id}")
async def delete_saved(
    saved_id: str,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    row = await _visible(ctx, user, saved_id)
    _owner_only(row, user)
    await ctx.db.execute("DELETE FROM query_editor_saved WHERE id = %s", str(row["id"]))
    return {"id": str(row["id"]), "deleted": True}


@router.post("/saved/{saved_id}/duplicate")
async def duplicate_saved(
    saved_id: str,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Copy a visible saved query into the caller's own private rows."""
    src = await _visible(ctx, user, saved_id)
    row = await ctx.db.fetchrow(
        "INSERT INTO query_editor_saved (owner, title, sql, catalog, schema_name, description, tags, shared) "
        f"VALUES (%s, %s, %s, %s, %s, %s, %s, false) RETURNING {_COLS}",
        str(user),
        f"{src['title']} (copy)"[:200],
        src["sql"],
        src["catalog"],
        src["schema_name"],
        src["description"],
        list(src["tags"] or []),
    )
    return _view(row, str(user))


@router.post("/saved/{saved_id}/star")
async def toggle_star(
    saved_id: str,
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Toggle the caller's star on a visible saved query (atomic; does not touch updated_at)."""
    row = await _visible(ctx, user, saved_id)
    me = str(user)
    updated = await ctx.db.fetchrow(
        "UPDATE query_editor_saved SET starred_by = CASE WHEN %s = ANY(starred_by) "
        "THEN array_remove(starred_by, %s) ELSE array_append(starred_by, %s) END "
        f"WHERE id = %s RETURNING {_COLS}",
        me,
        me,
        me,
        str(row["id"]),
    )
    if updated is None:  # deleted between the read and the write
        raise HTTPException(404, "saved query not found")
    return _view(updated, me)


@router.get("/history")
async def history(
    q: str | None = None,
    mine: bool = True,
    limit: int = Query(50, ge=1, le=500),
    ctx: Ctx = Depends(get_ctx),
    user: User = Depends(current_user),
) -> list[dict[str, Any]]:
    """Editor runs (source 'console-editor') for the caller, newest first.

    Only admins may pass mine=false to read every user's editor history.
    """
    if not mine and not is_admin(user, ctx.settings):
        raise HTTPException(403, "admin only")
    where = [f"source = '{EDITOR_SOURCE}'"]
    args: list[Any] = []
    if mine:
        where.append("user_name = %s")
        args.append(str(user))
    if q:
        where.append("sql ILIKE %s")
        args.append(like_pattern(q))
    rows = await ctx.db.fetch(
        "SELECT query_id, state, sql, end_time, wall_s, output_rows, error_code FROM query_events "
        f"WHERE {' AND '.join(where)} ORDER BY coalesce(create_time, received_at) DESC NULLS LAST, query_id LIMIT %s",
        *args,
        limit,
    )
    return [_history_view(r) for r in rows]

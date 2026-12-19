"""Import (Iceberg -> local), restore (version -> new local version), history and maintenance."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from ...core.timeparse import parse_since
from . import definitions as D
from . import store, sync


class WsiError(ValueError):
    """Bad request (HTTP 422)."""


class NotFound(KeyError):
    pass


class Ambiguous(Exception):
    pass


def parse_as_of(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return parse_since(value)
    except ValueError as e:
        raise WsiError(str(e)) from e


def _by_version(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Last mirrored row per version (a version can carry several hashes when non-versioned fields changed)."""
    latest: dict[int, dict[str, Any]] = {}
    for r in rows:  # rows arrive ordered by version, created_at
        latest[int(r["version"])] = r
    return [latest[v] for v in sorted(latest)]


async def resolve_workflow_id(ctx: Any, workflow_id: str, workflow_type: str | None = None) -> str:
    """The mirror keys workflows by name; accept a job/DAG uuid (what the UI routes carry) and map it to its name."""
    try:
        uuid.UUID(workflow_id)
    except ValueError:
        return workflow_id
    for wtype, table in ((D.DAG, "dags_dags"), (D.JOB, "jobs_jobs")):
        if workflow_type and workflow_type != wtype:
            continue
        try:
            row = await ctx.db.fetchrow(f"SELECT name FROM {table} WHERE id = %s::uuid", workflow_id)  # noqa: S608
        except Exception:  # owning feature disabled / table missing
            continue
        if row and row.get("name"):
            return str(row["name"])
    return workflow_id


async def history(ctx: Any, workflow_id: str, workflow_type: str | None = None, as_of: str | None = None,
                  cluster_id: str | None = None) -> dict[str, Any]:
    when = parse_as_of(as_of)
    workflow_id = await resolve_workflow_id(ctx, workflow_id, workflow_type)
    rows = await store.read_definitions(ctx, cluster_id or sync.cluster_id(ctx), workflow_id, workflow_type, when)
    items = [{**r, "as_of": when.isoformat() if when else None} for r in rows]
    return {"workflow_id": workflow_id, "as_of": when.astimezone(UTC).isoformat() if when else None,
            "items": items, "total": len(items)}


async def import_definitions(ctx: Any, cluster_id: str | None = None, user: str | None = None) -> dict[str, Any]:
    cid = cluster_id or sync.cluster_id(ctx)
    rows = await store.read_definitions(ctx, cid)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((r["workflow_type"], r["workflow_id"]), []).append(r)
    order = {t: i for i, t in enumerate(D.TYPES)}
    result: dict[str, Any] = {"cluster_id": cid, "created": [], "updated": [], "skipped": [], "conflicts": [],
                              "errors": []}
    for (wtype, wid) in sorted(groups, key=lambda k: (order.get(k[0], 99), k[1])):
        versions = _by_version(groups[(wtype, wid)])
        hashes = [D.content_hash(v["definition"]) for v in versions]
        ref = {"workflow_type": wtype, "workflow_id": wid}
        try:
            local = await D.local_definition(ctx, wtype, wid)
            if local is None:
                todo, exists = versions, False
            else:
                lh = D.content_hash(local)
                if lh == hashes[-1]:
                    result["skipped"].append({**ref, "content_hash": lh})
                    continue
                if lh in hashes[:-1]:
                    todo, exists = versions[hashes.index(lh) + 1:], True
                else:
                    result["conflicts"].append({**ref, "local_hash": lh, "imported_hash": hashes[-1],
                                                "reason": "local definition differs from the mirrored one"})
                    continue
            for v in todo:
                await D.apply_definition(ctx, wtype, v["definition"], v.get("author") or user, exists)
                exists = True
            result["updated" if local is not None else "created"].append(
                {**ref, "versions": len(todo), "content_hash": hashes[-1]})
        except Exception as e:
            result["errors"].append({**ref, "error": str(e) or type(e).__name__})
    return result


async def restore(ctx: Any, workflow_id: str, version: int, workflow_type: str | None = None,
                  user: str | None = None) -> dict[str, Any]:
    workflow_id = await resolve_workflow_id(ctx, workflow_id, workflow_type)
    rows = await store.read_definitions(ctx, sync.cluster_id(ctx), workflow_id, workflow_type)
    types = {r["workflow_type"] for r in rows}
    if not rows:
        raise NotFound(f"no mirrored workflow {workflow_id!r}")
    if len(types) > 1:
        raise Ambiguous(f"{workflow_id!r} exists as several workflow types {sorted(types)}; pass workflow_type")
    wtype = next(iter(types))
    match = [r for r in _by_version(rows) if int(r["version"]) == int(version)]
    if not match:
        raise NotFound(f"version {version} of {workflow_id!r}")
    definition = match[0]["definition"]
    exists = await D.local_definition(ctx, wtype, workflow_id) is not None
    applied = await D.apply_definition(ctx, wtype, definition, user, exists)
    try:  # mirror the new local version right away (the 30s worker would do it anyway)
        await sync.sync_once(ctx)
    except Exception:
        ctx.log.debug("post-restore sync deferred", exc_info=True)
    return {"workflow_id": workflow_id, "workflow_type": wtype, "restored_version": int(version),
            "new_version": applied["version"], "action": applied["action"],
            "content_hash": D.content_hash(definition)}


async def maintain(ctx: Any) -> dict[str, Any]:
    items = await store.maintain(ctx)
    return {"items": items, "total": len(items)}

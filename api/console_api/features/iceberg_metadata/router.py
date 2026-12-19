"""Read-only Iceberg metadata API, mounted at /api/v1/iceberg_metadata.

Every query runs through core Trino client as the current user with source `console-internal`
(metadata browsing is not user workload, so it stays out of workload statistics).

- GET /{c}/{s}/{t}/summary                    -> aggregate counts and sizes of the current snapshot
- GET /{c}/{s}/{t}/snapshots/{id}/diff        -> summary-map comparison (`against` defaults to the parent)
- GET /{c}/{s}/{t}/schema_history             -> column-level schema changes read from the metadata.json files
- GET /{c}/{s}/{t}/{kind}                     -> {columns: [{name, type}], rows} from t$<kind>
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query

from console_api.core.context import Ctx
from console_api.core.deps import current_user, get_ctx
from console_api.core.sqlsafe import sql_literal, validate_ident

router = APIRouter(tags=["iceberg_metadata"])

SOURCE = "console-internal"
KINDS: tuple[str, ...] = (
    "snapshots",
    "history",
    "files",
    "partitions",
    "manifests",
    "refs",
    "properties",
    "metadata_log_entries",
    "entries",
)
ORDER_BY: dict[str, str] = {
    "snapshots": "committed_at DESC",
    "history": "made_current_at DESC",
    "files": "file_size_in_bytes DESC",
}
SMALL_FILE_BYTES = 32 * 1024 * 1024
DATA_OPERATIONS = ("append", "overwrite", "delete")
MISSING_ERRORS = {"TABLE_NOT_FOUND", "SCHEMA_NOT_FOUND", "CATALOG_NOT_FOUND", "COLUMN_NOT_FOUND"}


def _ident(value: str) -> str:
    """Lowercase canonical identifier; rejects anything validate_ident rejects, and `$` (no nested metadata)."""
    try:
        name = validate_ident(value.lower())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if "$" in name:
        raise HTTPException(400, f"invalid identifier: {value!r}")
    return name


def _meta(c: str, s: str, t: str, kind: str) -> str:
    """Quoted reference to t$<kind>; idents are already validated by _ident()."""
    return f'"{c}"."{s}"."{t}${kind}"'


async def _run(ctx: Ctx, user: str, sql: str) -> Any:
    if ctx.trino is None:
        raise HTTPException(503, "trino is unavailable")
    res = await ctx.trino.execute(sql, user=user, source=SOURCE)
    if res.error:
        name = res.error.error_name or ""
        status = 404 if name in MISSING_ERRORS else 400
        raise HTTPException(status, res.error.message)
    return res


async def _require_iceberg(ctx: Ctx, user: str, catalog: str) -> None:
    sql = f"SELECT connector_name FROM system.metadata.catalogs WHERE catalog_name = {sql_literal(catalog)}"
    res = await _run(ctx, user, sql)
    if not res.rows or str(res.rows[0][0]).lower() != "iceberg":
        raise HTTPException(404, f"catalog {catalog!r} is not an Iceberg catalog")


NOT_ICEBERG = "Not an Iceberg table"
_BACKING_RE = re.compile(r'(?:"[^"]+"\.|[\w$]+\.)*"?(?P<name>[\w$]+__v\d+)"?\s*$', re.IGNORECASE)


async def _backing_table(ctx: Ctx, user: str, c: str, s: str, t: str) -> str | None | bool:
    """For a view: the live `<name>__vN` table of a managed MV, else None. False when `t` is not a view at all."""
    res = await _run(
        ctx,
        user,
        f'SELECT table_type FROM "{c}".information_schema.tables '
        f"WHERE table_schema = {sql_literal(s)} AND table_name = {sql_literal(t)}",
    )
    if not res.rows or str(res.rows[0][0]).upper() != "VIEW":
        return False
    vres = await _run(
        ctx,
        user,
        f'SELECT view_definition FROM "{c}".information_schema.views '
        f"WHERE table_schema = {sql_literal(s)} AND table_name = {sql_literal(t)}",
    )
    definition = str(vres.rows[0][0]) if vres.rows else ""
    m = re.search(r"select\s+\*\s+from\s+(?P<ref>\S+)\s*$", definition.strip().rstrip(";"), re.IGNORECASE)
    if m:
        bm = _BACKING_RE.match(m.group("ref"))
        if bm and bm.group("name").lower().startswith(t + "__v"):
            return bm.group("name").lower()
    return None


async def _on_table(
    ctx: Ctx, user: str, c: str, s: str, t: str, fn: Callable[[str], Awaitable[Any]]
) -> tuple[Any, str | None]:
    """Run `fn(table)`; if the metadata table is missing because `t` is a view, retry on the MV's live backing table.

    Returns (result, backing_table_or_None). A plain view raises 404 "Not an Iceberg table"; a missing table re-raises
    the original error."""
    try:
        return await fn(t), None
    except HTTPException as e:
        if e.status_code != 404:
            raise
        backing = await _backing_table(ctx, user, c, s, t)
        if backing is False:
            raise
        if backing is None:
            raise HTTPException(404, f"{NOT_ICEBERG}: {c}.{s}.{t} is a view") from e
        return await fn(str(backing)), str(backing)


JS_MAX_SAFE = 2**53 - 1


def _js_safe(v: Any) -> Any:
    """Snapshot ids are 64-bit; JSON numbers above 2^53 lose precision in browsers, so send them as strings."""
    if isinstance(v, int) and not isinstance(v, bool) and abs(v) > JS_MAX_SAFE:
        return str(v)
    return v


def _dicts(res: Any) -> list[dict[str, Any]]:
    names = [c.name for c in res.columns]
    return [dict(zip(names, row, strict=False)) for row in res.rows]


def _snapshot_row(res: Any, snapshot_id: int) -> dict[str, Any]:
    found = [r for r in _dicts(res) if r.get("snapshot_id") == snapshot_id]
    if not found:
        raise HTTPException(404, f"snapshot {snapshot_id} not found")
    return found[0]


@router.get("/{catalog}/{schema}/{table}/summary")
async def table_summary(
    catalog: str,
    schema: str,
    table: str,
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    c, s, t = _ident(catalog), _ident(schema), _ident(table)
    await _require_iceberg(ctx, user, c)
    try:
        out, backing = await _on_table(ctx, user, c, s, t, lambda name: _summary(ctx, user, c, s, name))
    except HTTPException as e:
        if e.status_code == 404 and str(e.detail).startswith(NOT_ICEBERG):
            return {"iceberg": False, "reason": str(e.detail)}
        raise
    return {"iceberg": True, "backing_table": backing, **out}


async def _summary(ctx: Ctx, user: str, c: str, s: str, t: str) -> dict[str, Any]:
    snaps = _meta(c, s, t, "snapshots")
    files = _meta(c, s, t, "files")
    snap_res = await _run(
        ctx,
        user,
        "SELECT count(*) AS snapshot_count, max(committed_at) AS last_commit_at, "
        "max(CASE WHEN operation IN ('append', 'overwrite', 'delete') THEN committed_at END) "
        f"AS last_data_commit_at FROM {snaps}",
    )
    snap = _dicts(snap_res)[0]

    file_res = await _run(
        ctx,
        user,
        "SELECT count(*) AS total_files, coalesce(sum(file_size_in_bytes), 0) AS total_bytes, "
        "coalesce(sum(record_count), 0) AS total_records, "
        f"count_if(file_size_in_bytes < {SMALL_FILE_BYTES}) AS small_files FROM {files}",
    )
    fl = _dicts(file_res)[0]
    total_files = int(fl["total_files"] or 0)
    total_bytes = int(fl["total_bytes"] or 0)

    # $partitions reports one row for an unpartitioned table, so this is the row count as Trino returns it.
    part_res = await _run(ctx, user, f"SELECT count(*) AS partitions FROM {_meta(c, s, t, 'partitions')}")
    partitions = int(_dicts(part_res)[0]["partitions"] or 0)

    return {
        "snapshot_count": int(snap["snapshot_count"] or 0),
        "last_commit_at": snap["last_commit_at"],
        "last_data_commit_at": snap["last_data_commit_at"],
        "total_files": total_files,
        "total_bytes": total_bytes,
        "total_records": int(fl["total_records"] or 0),
        "avg_file_bytes": (total_bytes // total_files) if total_files else 0,
        "small_files": int(fl["small_files"] or 0),
        "partitions": partitions,
    }


@router.get("/{catalog}/{schema}/{table}/snapshots/{snapshot_id}/diff")
async def snapshot_diff(
    catalog: str,
    schema: str,
    table: str,
    snapshot_id: int,
    against: int | None = Query(default=None, description="snapshot to compare with; default: its parent"),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    """Compare the summary maps of two snapshots. `from` is the `against` snapshot, `to` is the requested one."""
    c, s, t = _ident(catalog), _ident(schema), _ident(table)
    await _require_iceberg(ctx, user, c)
    cols = "snapshot_id, parent_id, operation, committed_at, summary"

    async def load(name: str) -> tuple[dict[str, Any], dict[str, Any] | None, int | None]:
        snaps = _meta(c, s, name, "snapshots")
        res = await _run(ctx, user, f"SELECT {cols} FROM {snaps} WHERE snapshot_id = {int(snapshot_id)}")
        head = _snapshot_row(res, snapshot_id)
        other_id = against if against is not None else head.get("parent_id")
        other: dict[str, Any] | None = None
        if other_id is not None:
            res2 = await _run(ctx, user, f"SELECT {cols} FROM {snaps} WHERE snapshot_id = {int(other_id)}")
            other = _snapshot_row(res2, int(other_id))
        return head, other, other_id

    (head, other, other_id), backing = await _on_table(ctx, user, c, s, t, load)

    to_map: dict[str, str] = dict(head.get("summary") or {})
    from_map: dict[str, str] = dict((other or {}).get("summary") or {})
    added = {k: to_map[k] for k in to_map if k not in from_map}
    removed = {k: from_map[k] for k in from_map if k not in to_map}
    changed = {k: {"from": from_map[k], "to": to_map[k]} for k in to_map if k in from_map and from_map[k] != to_map[k]}
    return {
        "backing_table": backing,
        "snapshot_id": _js_safe(snapshot_id),
        "against": _js_safe(other_id),
        "from": from_map,
        "to": to_map,
        "added": added,
        "removed": removed,
        "changed": changed,
    }


SCHEMA_HISTORY_FILES = 30


def _s3_client(ctx: Ctx) -> Any:
    import boto3
    from botocore.config import Config

    return boto3.client(
        "s3",
        endpoint_url=ctx.settings.s3_endpoint,
        region_name=os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )


def _read_metadata_json(client: Any, uri: str) -> dict[str, Any]:
    u = urlparse(uri)
    body = client.get_object(Bucket=u.netloc, Key=u.path.lstrip("/"))["Body"].read()
    return json.loads(body)


def _schema_fields(meta: dict[str, Any], schema_id: Any = None) -> tuple[Any, dict[int, tuple[str, str]]]:
    """(schema id, {field id: (name, type)}) of the metadata file's current schema (or the given id)."""
    want = meta.get("current-schema-id", schema_id)
    schema = (
        next((x for x in meta.get("schemas") or [] if x.get("schema-id") == want), None) or meta.get("schema") or {}
    )
    out: dict[int, tuple[str, str]] = {}
    for f in schema.get("fields") or []:
        typ = f.get("type")
        out[int(f["id"])] = (str(f["name"]), typ if isinstance(typ, str) else json.dumps(typ, sort_keys=True))
    return schema.get("schema-id", want), out


def diff_schemas(old: dict[int, tuple[str, str]], new: dict[int, tuple[str, str]]) -> list[dict[str, Any]]:
    """Column changes by Iceberg field id: renamed, type_changed, added, dropped."""
    changes: list[dict[str, Any]] = []
    for fid, (name, typ) in new.items():
        if fid not in old:
            changes.append({"change": "added", "column": name, "from": None, "to": typ})
            continue
        oname, otyp = old[fid]
        if oname != name:
            changes.append({"change": "renamed", "column": name, "from": oname, "to": name})
        if otyp != typ:
            changes.append({"change": "type_changed", "column": name, "from": otyp, "to": typ})
    for fid, (name, typ) in old.items():
        if fid not in new:
            changes.append({"change": "dropped", "column": name, "from": typ, "to": None})
    return changes


def build_schema_events(versions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """versions: oldest first, each {at, file, schema_id, fields}. Returns one event per version with a schema change
    (the first version is the baseline and is reported with an empty change list)."""
    events: list[dict[str, Any]] = []
    prev: dict[int, tuple[str, str]] | None = None
    for v in versions:
        if prev is None:
            events.append({"at": v["at"], "file": v["file"], "schema_id": v["schema_id"], "changes": []})
        else:
            ch = diff_schemas(prev, v["fields"])
            if ch:
                events.append({"at": v["at"], "file": v["file"], "schema_id": v["schema_id"], "changes": ch})
        prev = v["fields"]
    return events


@router.get("/{catalog}/{schema}/{table}/schema_history")
async def schema_history(
    catalog: str,
    schema: str,
    table: str,
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    """Diff the schema of consecutive metadata.json files (a rename keeps the Iceberg schema id's field ids)."""
    c, s, t = _ident(catalog), _ident(schema), _ident(table)
    await _require_iceberg(ctx, user, c)
    res, backing = await _on_table(
        ctx,
        user,
        c,
        s,
        t,
        lambda name: _run(
            ctx,
            user,
            f"SELECT timestamp, file, latest_schema_id FROM {_meta(c, s, name, 'metadata_log_entries')} "
            f"ORDER BY timestamp DESC LIMIT {SCHEMA_HISTORY_FILES}",
        ),
    )
    rows = list(reversed(_dicts(res)))
    client = _s3_client(ctx)
    versions: list[dict[str, Any]] = []
    try:
        for r in rows:
            meta = await asyncio.to_thread(_read_metadata_json, client, str(r["file"]))
            sid, fields = _schema_fields(meta, r.get("latest_schema_id"))
            versions.append({"at": r["timestamp"], "file": r["file"], "schema_id": sid, "fields": fields})
    except Exception as e:
        raise HTTPException(502, f"could not read Iceberg metadata files: {e}") from e
    events = build_schema_events(versions)
    changed = [e for e in events if e["changes"]]
    return {
        "backing_table": backing,
        "files_scanned": len(versions),
        "current_schema_id": versions[-1]["schema_id"] if versions else None,
        "last_schema_change_at": changed[-1]["at"] if changed else None,
        "events": list(reversed(events)),
    }


@router.get("/{catalog}/{schema}/{table}/{kind}")
async def metadata_rows(
    catalog: str,
    schema: str,
    table: str,
    kind: str,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    ctx: Ctx = Depends(get_ctx),
    user: str = Depends(current_user),
) -> dict[str, Any]:
    c, s, t = _ident(catalog), _ident(schema), _ident(table)
    if kind not in KINDS:
        raise HTTPException(400, f"invalid metadata kind: {kind!r}")
    await _require_iceberg(ctx, user, c)
    order = f" ORDER BY {ORDER_BY[kind]}" if kind in ORDER_BY else ""
    res, backing = await _on_table(
        ctx,
        user,
        c,
        s,
        t,
        lambda name: _run(ctx, user, f"SELECT * FROM {_meta(c, s, name, kind)}{order} OFFSET {offset} LIMIT {limit}"),
    )
    return {
        "backing_table": backing,
        "columns": [{"name": col.name, "type": col.type} for col in res.columns],
        "rows": [[_js_safe(v) for v in row] for row in res.rows],
    }

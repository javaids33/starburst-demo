"""Read-only Iceberg metadata API, mounted at /api/v1/iceberg_metadata.

Every query runs through core Trino client as the current user with source `starkey-internal`
(metadata browsing is not user workload, so it stays out of workload statistics).

- GET /{c}/{s}/{t}/summary                    -> aggregate counts and sizes of the current snapshot
- GET /{c}/{s}/{t}/snapshots/{id}/diff        -> summary-map comparison (`against` defaults to the parent)
- GET /{c}/{s}/{t}/{kind}                     -> {columns: [{name, type}], rows} from t$<kind>
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from starkey_api.core.context import Ctx
from starkey_api.core.deps import current_user, get_ctx
from starkey_api.core.sqlsafe import sql_literal, validate_ident

router = APIRouter(tags=["iceberg_metadata"])

SOURCE = "starkey-internal"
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
    snaps = _meta(c, s, t, "snapshots")
    cols = "snapshot_id, parent_id, operation, committed_at, summary"
    res = await _run(ctx, user, f"SELECT {cols} FROM {snaps} WHERE snapshot_id = {int(snapshot_id)}")
    head = _snapshot_row(res, snapshot_id)

    other_id = against if against is not None else head.get("parent_id")
    other: dict[str, Any] | None = None
    if other_id is not None:
        res2 = await _run(ctx, user, f"SELECT {cols} FROM {snaps} WHERE snapshot_id = {int(other_id)}")
        other = _snapshot_row(res2, int(other_id))

    to_map: dict[str, str] = dict(head.get("summary") or {})
    from_map: dict[str, str] = dict((other or {}).get("summary") or {})
    added = {k: to_map[k] for k in to_map if k not in from_map}
    removed = {k: from_map[k] for k in from_map if k not in to_map}
    changed = {k: {"from": from_map[k], "to": to_map[k]} for k in to_map if k in from_map and from_map[k] != to_map[k]}
    return {
        "snapshot_id": _js_safe(snapshot_id),
        "against": _js_safe(other_id),
        "from": from_map,
        "to": to_map,
        "added": added,
        "removed": removed,
        "changed": changed,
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
    sql = f"SELECT * FROM {_meta(c, s, t, kind)}{order} OFFSET {offset} LIMIT {limit}"
    res = await _run(ctx, user, sql)
    return {
        "columns": [{"name": col.name, "type": col.type} for col in res.columns],
        "rows": [[_js_safe(v) for v in row] for row in res.rows],
    }

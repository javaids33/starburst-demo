"""repl_jobs persistence: job CRUD, validation, state."""

from __future__ import annotations

from typing import Any

from psycopg.errors import UniqueViolation

from ...core.sqlsafe import validate_ident

FIELDS = ("name", "source_catalog", "src_schema", "src_table", "target_catalog", "target_schema", "target_table",
          "mode", "pk_columns", "cursor_column", "lookback_seconds", "enabled")
MODES = ("full", "incremental")


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class SpecError(ValueError):
    pass


def normalize(spec: dict[str, Any], cur: dict[str, Any] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {k: (cur or {}).get(k) for k in FIELDS}
    d.update({k: spec[k] for k in FIELDS if k in spec})
    d["target_catalog"] = d.get("target_catalog") or "iceberg"
    d["mode"] = d.get("mode") or "incremental"
    d["lookback_seconds"] = int(d.get("lookback_seconds") or 0)
    d["enabled"] = True if d.get("enabled") is None else bool(d["enabled"])
    pks = d.get("pk_columns") or []
    if isinstance(pks, str):
        pks = [p.strip() for p in pks.split(",") if p.strip()]
    d["pk_columns"] = [str(p) for p in pks]
    if not d.get("name") or not str(d["name"]).strip():
        raise SpecError("name is required")
    d["name"] = str(d["name"]).strip()
    if d["mode"] not in MODES:
        raise SpecError(f"mode must be one of {list(MODES)}")
    if d["lookback_seconds"] < 0:
        raise SpecError("lookback_seconds must be >= 0")
    for f in ("source_catalog", "src_schema", "src_table", "target_catalog", "target_schema", "target_table"):
        if not d.get(f):
            raise SpecError(f"{f} is required")
        try:
            validate_ident(d[f])
        except ValueError as e:
            raise SpecError(str(e)) from e
    for c in d["pk_columns"] + ([d["cursor_column"]] if d.get("cursor_column") else []):
        try:
            validate_ident(c)
        except ValueError as e:
            raise SpecError(str(e)) from e
    if d["mode"] == "incremental":
        if not d.get("cursor_column"):
            raise SpecError("incremental mode requires cursor_column")
        if not d["pk_columns"]:
            raise SpecError("incremental mode requires pk_columns")
    else:
        d["cursor_column"] = d.get("cursor_column") or None
    return d


async def get(ctx: Any, job_id: Any) -> dict[str, Any] | None:
    try:
        jid = int(job_id)
    except (TypeError, ValueError):
        return None
    return await ctx.db.fetchrow(
        "SELECT j.*, s.watermark, s.last_success_at FROM repl_jobs_jobs j "
        "LEFT JOIN repl_jobs_state s ON s.job_id = j.id WHERE j.id = %s", jid)


async def get_by_name(ctx: Any, name: str) -> dict[str, Any] | None:
    return await ctx.db.fetchrow("SELECT id FROM repl_jobs_jobs WHERE name = %s", name)


async def list_jobs(ctx: Any, limit: int = 200, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    rows = await ctx.db.fetch(
        "SELECT j.*, s.watermark, s.last_success_at, l.status AS last_status, l.started_at AS last_run_at "
        "FROM repl_jobs_jobs j LEFT JOIN repl_jobs_state s ON s.job_id = j.id "
        "LEFT JOIN LATERAL (SELECT status, started_at FROM repl_jobs_runs r WHERE r.job_id = j.id "
        "ORDER BY r.started_at DESC LIMIT 1) l ON true ORDER BY j.name LIMIT %s OFFSET %s", limit, offset)
    total = await ctx.db.fetchval("SELECT count(*) FROM repl_jobs_jobs")
    return rows, int(total or 0)


async def create(ctx: Any, spec: dict[str, Any], created_by: str | None = None) -> dict[str, Any]:
    d = normalize(spec)
    try:
        row = await ctx.db.fetchrow(
            "INSERT INTO repl_jobs_jobs (name, source_catalog, src_schema, src_table, target_catalog, "
            "target_schema, target_table, mode, pk_columns, cursor_column, lookback_seconds, enabled, created_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            d["name"], d["source_catalog"], d["src_schema"], d["src_table"], d["target_catalog"],
            d["target_schema"], d["target_table"], d["mode"], d["pk_columns"], d["cursor_column"],
            d["lookback_seconds"], d["enabled"], created_by or spec.get("created_by"))
    except UniqueViolation as e:
        raise Conflict(f"job {d['name']!r} already exists") from e
    assert row is not None
    await ctx.db.execute("INSERT INTO repl_jobs_state (job_id) VALUES (%s) ON CONFLICT DO NOTHING", row["id"])
    job = await get(ctx, row["id"])
    assert job is not None
    return job


async def update(ctx: Any, job_id: Any, patch: dict[str, Any]) -> dict[str, Any]:
    cur = await get(ctx, job_id)
    if cur is None:
        raise NotFound(str(job_id))
    d = normalize(patch, cur)
    try:
        await ctx.db.execute(
            "UPDATE repl_jobs_jobs SET name=%s, source_catalog=%s, src_schema=%s, src_table=%s, target_catalog=%s, "
            "target_schema=%s, target_table=%s, mode=%s, pk_columns=%s, cursor_column=%s, lookback_seconds=%s, "
            "enabled=%s WHERE id=%s",
            d["name"], d["source_catalog"], d["src_schema"], d["src_table"], d["target_catalog"],
            d["target_schema"], d["target_table"], d["mode"], d["pk_columns"], d["cursor_column"],
            d["lookback_seconds"], d["enabled"], cur["id"])
    except UniqueViolation as e:
        raise Conflict(f"job {d['name']!r} already exists") from e
    job = await get(ctx, cur["id"])
    assert job is not None
    return job


async def delete(ctx: Any, job_id: Any) -> bool:
    return (await ctx.db.execute("DELETE FROM repl_jobs_jobs WHERE id = %s", int(job_id))) > 0


async def set_paused(ctx: Any, job_id: Any, reason: str | None) -> dict[str, Any]:
    job = await get(ctx, job_id)
    if job is None:
        raise NotFound(str(job_id))
    await ctx.db.execute("UPDATE repl_jobs_jobs SET paused_reason = %s WHERE id = %s", reason, job["id"])
    out = await get(ctx, job["id"])
    assert out is not None
    return out


async def reset_watermark(ctx: Any, job_id: Any, value: str | None = None) -> dict[str, Any]:
    job = await get(ctx, job_id)
    if job is None:
        raise NotFound(str(job_id))
    await ctx.db.execute(
        "INSERT INTO repl_jobs_state (job_id, watermark) VALUES (%s, %s) "
        "ON CONFLICT (job_id) DO UPDATE SET watermark = EXCLUDED.watermark", job["id"], value)
    out = await get(ctx, job["id"])
    assert out is not None
    return out


async def list_runs(ctx: Any, job_id: Any, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    rows = await ctx.db.fetch(
        "SELECT * FROM repl_jobs_runs_v WHERE job_id = %s ORDER BY started_at DESC LIMIT %s OFFSET %s",
        int(job_id), limit, offset)
    total = await ctx.db.fetchval("SELECT count(*) FROM repl_jobs_runs WHERE job_id = %s", int(job_id))
    return rows, int(total or 0)

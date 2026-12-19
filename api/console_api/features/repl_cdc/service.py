"""repl_cdc persistence: job CRUD, validation, offsets, runs."""

from __future__ import annotations

from typing import Any

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from ...core.sqlsafe import fqn, split_fqn, validate_ident
from .connect import SECRET_KEY_RE
from .sqlgen import TOPIC_RE

FIELDS = ("name", "source_table", "topic", "target_fqn", "pk_columns", "enabled", "register_connector",
          "connector_config")
# changing any of these makes the stored offsets meaningless for the target: they are reset (full replay)
RESET_ON_CHANGE = ("topic", "target_fqn", "pk_columns")
DEFAULT_TOPIC_PREFIX = "console"


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class SpecError(ValueError):
    pass


def _canonical_table(value: Any, field: str) -> str:
    try:
        parts = split_fqn(str(value).strip())
        for p in parts:
            validate_ident(p)
    except ValueError as e:
        raise SpecError(f"{field}: {e}") from e
    if len(parts) != 3:
        raise SpecError(f"{field} must be catalog.schema.table")
    return fqn(*parts)


def normalize(spec: dict[str, Any], cur: dict[str, Any] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {k: (cur or {}).get(k) for k in FIELDS}
    d.update({k: spec[k] for k in FIELDS if k in spec})
    if not d.get("name") or not str(d["name"]).strip():
        raise SpecError("name is required")
    d["name"] = str(d["name"]).strip()
    d["source_table"] = _canonical_table(d["source_table"], "source_table") if d.get("source_table") else None
    if not d.get("target_fqn"):
        raise SpecError("target_fqn is required")
    d["target_fqn"] = _canonical_table(d["target_fqn"], "target_fqn")
    if not d.get("topic"):
        if not d["source_table"]:
            raise SpecError("topic is required (or source_table, to derive it)")
        _, schema, table = split_fqn(d["source_table"])
        d["topic"] = f"{DEFAULT_TOPIC_PREFIX}.{schema}.{table}"
    d["topic"] = str(d["topic"]).strip()
    if not TOPIC_RE.match(d["topic"]):
        raise SpecError("topic must be lowercase [a-z0-9._-] (Trino lowercases table names)")
    pks = d.get("pk_columns") or []
    if isinstance(pks, str):
        pks = [p.strip() for p in pks.split(",") if p.strip()]
    d["pk_columns"] = [str(p).strip().lower() for p in pks]
    if not d["pk_columns"]:
        raise SpecError("pk_columns is required")
    for p in d["pk_columns"]:
        try:
            validate_ident(p)
        except ValueError as e:
            raise SpecError(str(e)) from e
    d["enabled"] = True if d.get("enabled") is None else bool(d["enabled"])
    d["register_connector"] = True if d.get("register_connector") is None else bool(d["register_connector"])
    if d["register_connector"] and not d["source_table"]:
        raise SpecError("source_table is required when register_connector is true")
    conf = d.get("connector_config") or {}
    if not isinstance(conf, dict):
        raise SpecError("connector_config must be an object")
    for k in conf:
        if SECRET_KEY_RE.search(str(k)):
            raise SpecError(f"connector_config may not carry secrets ({k!r}); set CONSOLE_CDC_SOURCE_PASSWORD")
    d["connector_config"] = {str(k): str(v) for k, v in conf.items()}
    return d


async def get(ctx: Any, job_id: Any) -> dict[str, Any] | None:
    try:
        jid = int(job_id)
    except (TypeError, ValueError):
        return None
    return await ctx.db.fetchrow("SELECT * FROM repl_cdc_jobs WHERE id = %s", jid)


async def get_offsets(ctx: Any, job_id: int) -> dict[int, int]:
    rows = await ctx.db.fetch(
        'SELECT partition, "offset" FROM repl_cdc_offsets WHERE job_id = %s ORDER BY partition', int(job_id))
    return {int(r["partition"]): int(r["offset"]) for r in rows}


async def with_offsets(ctx: Any, job: dict[str, Any]) -> dict[str, Any]:
    offs = await get_offsets(ctx, job["id"])
    return {**job, "offsets": {str(p): o for p, o in offs.items()}}


async def list_jobs(ctx: Any, limit: int = 200, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    rows = await ctx.db.fetch("SELECT * FROM repl_cdc_jobs ORDER BY name LIMIT %s OFFSET %s", limit, offset)
    total = await ctx.db.fetchval("SELECT count(*) FROM repl_cdc_jobs")
    return rows, int(total or 0)


async def enabled_jobs(ctx: Any) -> list[dict[str, Any]]:
    return await ctx.db.fetch("SELECT * FROM repl_cdc_jobs WHERE enabled ORDER BY id")


async def all_topics(ctx: Any) -> list[str]:
    rows = await ctx.db.fetch("SELECT DISTINCT topic FROM repl_cdc_jobs ORDER BY topic")
    return [r["topic"] for r in rows]


async def create(ctx: Any, spec: dict[str, Any], created_by: str | None = None) -> dict[str, Any]:
    d = normalize(spec)
    try:
        row = await ctx.db.fetchrow(
            "INSERT INTO repl_cdc_jobs (name, source_table, topic, target_fqn, pk_columns, enabled, "
            "register_connector, connector_config, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            d["name"], d["source_table"], d["topic"], d["target_fqn"], d["pk_columns"], d["enabled"],
            d["register_connector"], Jsonb(d["connector_config"]), created_by)
    except UniqueViolation as e:
        raise Conflict(f"job name already exists: {d['name']}") from e
    assert row is not None
    return await with_offsets(ctx, row)


async def update(ctx: Any, job_id: int, spec: dict[str, Any]) -> dict[str, Any]:
    cur = await get(ctx, job_id)
    if cur is None:
        raise NotFound(str(job_id))
    d = normalize(spec, cur)
    reset = any(d[k] != cur.get(k) for k in RESET_ON_CHANGE)
    try:
        async with ctx.db.transaction() as tx:
            row = await tx.fetchrow(
                "UPDATE repl_cdc_jobs SET name=%s, source_table=%s, topic=%s, target_fqn=%s, pk_columns=%s, "
                "enabled=%s, register_connector=%s, connector_config=%s, last_error=NULL, last_error_at=NULL, "
                "connector_name = CASE WHEN %s THEN NULL ELSE connector_name END WHERE id=%s RETURNING *",
                d["name"], d["source_table"], d["topic"], d["target_fqn"], d["pk_columns"], d["enabled"],
                d["register_connector"], Jsonb(d["connector_config"]), d["topic"] != cur.get("topic"), cur["id"])
            if reset:
                await tx.execute("DELETE FROM repl_cdc_offsets WHERE job_id = %s", cur["id"])
    except UniqueViolation as e:
        raise Conflict(f"job name already exists: {d['name']}") from e
    assert row is not None
    return await with_offsets(ctx, row)


async def delete(ctx: Any, job_id: int) -> dict[str, Any] | None:
    return await ctx.db.fetchrow("DELETE FROM repl_cdc_jobs WHERE id = %s RETURNING *", int(job_id))


async def reset_offsets(ctx: Any, job_id: int) -> dict[str, Any]:
    job = await get(ctx, job_id)
    if job is None:
        raise NotFound(str(job_id))
    await ctx.db.execute("DELETE FROM repl_cdc_offsets WHERE job_id = %s", job["id"])
    return await with_offsets(ctx, job)


async def set_error(ctx: Any, job_id: int, error: str | None) -> None:
    if error is None:
        await ctx.db.execute(
            "UPDATE repl_cdc_jobs SET last_error = NULL, last_error_at = NULL WHERE id = %s AND last_error IS NOT NULL",
            job_id)
    else:
        await ctx.db.execute("UPDATE repl_cdc_jobs SET last_error = %s, last_error_at = now() WHERE id = %s",
                             error[:2000], job_id)


async def set_connector(ctx: Any, job_id: int, name: str) -> None:
    await ctx.db.execute(
        "UPDATE repl_cdc_jobs SET connector_name = %s WHERE id = %s AND connector_name IS DISTINCT FROM %s",
        name, job_id, name)


async def list_runs(ctx: Any, job_id: int, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    rows = await ctx.db.fetch(
        "SELECT * FROM repl_cdc_runs WHERE job_id = %s ORDER BY started_at DESC LIMIT %s OFFSET %s",
        job_id, limit, offset)
    total = await ctx.db.fetchval("SELECT count(*) FROM repl_cdc_runs WHERE job_id = %s", job_id)
    return rows, int(total or 0)

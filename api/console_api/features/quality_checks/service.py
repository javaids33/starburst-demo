"""Check CRUD, run history and summary queries."""

from __future__ import annotations

from typing import Any

from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from . import templates
from .templates import CheckSpecError


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    pass


_FIELDS = ("fqn", "name", "kind", "params", "sql", "trigger_on_write", "severity", "owner", "enabled")


def normalize(spec: dict[str, Any], base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge `spec` over `base` (an existing row), validate and compile. Returns column values."""
    d: dict[str, Any] = {k: base[k] for k in _FIELDS if base and k in base}
    for k in _FIELDS:
        if k in spec and (spec[k] is not None or k == "owner"):
            d[k] = spec[k]
    for req in ("fqn", "name", "kind"):
        if not d.get(req):
            raise CheckSpecError(f"{req} is required")
    d["fqn"] = templates.canonical_fqn(d["fqn"])
    d["name"] = str(d["name"]).strip()
    if not d["name"] or len(d["name"]) > 200:
        raise CheckSpecError("name must be 1-200 characters")
    params = d.get("params") or {}
    if not isinstance(params, dict):
        raise CheckSpecError("params must be an object")
    d["params"] = params
    d["severity"] = d.get("severity") or "warning"
    if d["severity"] not in templates.SEVERITIES:
        raise CheckSpecError(f"severity must be one of {list(templates.SEVERITIES)}")
    d["trigger_on_write"] = bool(d.get("trigger_on_write", False))
    d["enabled"] = bool(d.get("enabled", True))
    raw = d.get("sql") if d["kind"] in templates.RAW_SQL_KINDS else None
    d["sql"] = templates.compile_check(d["kind"], d["fqn"], params, raw)
    d["source_fingerprint"] = spec.get("source_fingerprint") or templates.fingerprint(
        d["fqn"], d["kind"], params, d["sql"])
    return d


async def get(ctx: Any, check_id: int) -> dict[str, Any] | None:
    return await ctx.db.fetchrow("SELECT * FROM quality_checks_checks WHERE id = %s", check_id)


async def find(ctx: Any, fqn: str, name: str) -> dict[str, Any] | None:
    return await ctx.db.fetchrow("SELECT * FROM quality_checks_checks WHERE fqn = %s AND name = %s", fqn, name)


async def list_checks(ctx: Any, fqn: str | None = None, enabled: bool | None = None, limit: int = 200,
                      offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    where: list[str] = ["true"]
    args: list[Any] = []
    if fqn:
        where.append("c.fqn = %s")
        args.append(fqn.lower())
    if enabled is not None:
        where.append("c.enabled = %s")
        args.append(enabled)
    w = " AND ".join(where)
    rows = await ctx.db.fetch(
        "SELECT c.*, l.status AS last_status, l.started_at AS last_run_at, l.observed_value AS last_observed_value, "
        "l.message AS last_message FROM quality_checks_checks c "
        "LEFT JOIN LATERAL (SELECT status, started_at, observed_value, message FROM quality_checks_runs r "
        "WHERE r.check_id = c.id ORDER BY r.started_at DESC, r.id DESC LIMIT 1) l ON true "
        f"WHERE {w} ORDER BY c.fqn, c.name LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    total = await ctx.db.fetchval(f"SELECT count(*) FROM quality_checks_checks c WHERE {w}", *args)
    return rows, int(total or 0)


async def create(ctx: Any, spec: dict[str, Any], created_by: str | None = None) -> dict[str, Any]:
    d = normalize(spec)
    try:
        row = await ctx.db.fetchrow(
            "INSERT INTO quality_checks_checks (fqn, name, kind, params, sql, trigger_on_write, severity, owner, "
            "enabled, source_fingerprint, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
            d["fqn"], d["name"], d["kind"], Jsonb(d["params"]), d["sql"], d["trigger_on_write"], d["severity"],
            d.get("owner"), d["enabled"], d["source_fingerprint"], created_by or spec.get("created_by"),
        )
    except UniqueViolation as e:
        raise Conflict(f"check {d['name']!r} already exists on {d['fqn']}") from e
    assert row is not None
    return row


async def update(ctx: Any, check_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    cur = await get(ctx, check_id)
    if cur is None:
        raise NotFound(str(check_id))
    d = normalize(patch, cur)
    try:
        row = await ctx.db.fetchrow(
            "UPDATE quality_checks_checks SET fqn=%s, name=%s, kind=%s, params=%s, sql=%s, trigger_on_write=%s, "
            "severity=%s, owner=%s, enabled=%s, source_fingerprint=%s WHERE id=%s RETURNING *",
            d["fqn"], d["name"], d["kind"], Jsonb(d["params"]), d["sql"], d["trigger_on_write"], d["severity"],
            d.get("owner"), d["enabled"], d["source_fingerprint"], check_id,
        )
    except UniqueViolation as e:
        raise Conflict(f"check {d['name']!r} already exists on {d['fqn']}") from e
    assert row is not None
    return row


async def delete(ctx: Any, check_id: int) -> bool:
    return (await ctx.db.execute("DELETE FROM quality_checks_checks WHERE id = %s", check_id)) > 0


async def list_runs(ctx: Any, check_id: int, limit: int = 50, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    rows = await ctx.db.fetch(
        "SELECT * FROM quality_checks_runs WHERE check_id = %s ORDER BY started_at DESC, id DESC LIMIT %s OFFSET %s",
        check_id, limit, offset,
    )
    total = await ctx.db.fetchval("SELECT count(*) FROM quality_checks_runs WHERE check_id = %s", check_id)
    return rows, int(total or 0)


async def summary(ctx: Any, fqn: str | None = None) -> list[dict[str, Any]]:
    if fqn:
        return await ctx.db.fetch("SELECT * FROM quality_checks_summary WHERE fqn = %s", fqn.lower())
    return await ctx.db.fetch("SELECT * FROM quality_checks_summary ORDER BY fqn")

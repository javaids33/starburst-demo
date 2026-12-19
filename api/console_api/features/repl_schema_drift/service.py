"""repl_schema_drift engine: detect source/target column drift, evolve the Iceberg target or pause the job."""

from __future__ import annotations

import inspect
import json
from typing import Any

from psycopg.types.json import Jsonb

from ...core.sqlsafe import qualified, quote_ident, validate_ident
from ...core.tags import console_tags, source_for
from ..repl_jobs import sqlgen
from . import drift

FEATURE_ID = "repl_schema_drift"
SOURCE = source_for(FEATURE_ID)
ON_ADD = ("auto", "pause")
ON_DROP = ("keep", "pause")
ON_TYPE = ("widen", "pause")
DEFAULT_POLICY = {"on_add": "auto", "on_drop": "keep", "on_type_change": "pause"}


class NotFound(Exception):
    pass


class SpecError(ValueError):
    pass


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


async def get_policy(ctx: Any, job_id: int) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "SELECT job_id, on_add, on_drop, on_type_change FROM repl_schema_drift_policies WHERE job_id = %s", job_id)
    return dict(row) if row else {"job_id": job_id, **DEFAULT_POLICY}


def validate_policy(patch: dict[str, Any], cur: dict[str, Any]) -> dict[str, str]:
    out = {k: str(patch.get(k, cur[k])) for k in DEFAULT_POLICY}
    for key, allowed in (("on_add", ON_ADD), ("on_drop", ON_DROP), ("on_type_change", ON_TYPE)):
        if out[key] not in allowed:
            raise SpecError(f"{key} must be one of {list(allowed)}")
    return out


async def put_policy(ctx: Any, job_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    if await _job(ctx, job_id) is None:
        raise NotFound(str(job_id))
    p = validate_policy(patch, await get_policy(ctx, job_id))
    await ctx.db.execute(
        "INSERT INTO repl_schema_drift_policies (job_id, on_add, on_drop, on_type_change) VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (job_id) DO UPDATE SET on_add = EXCLUDED.on_add, on_drop = EXCLUDED.on_drop, "
        "on_type_change = EXCLUDED.on_type_change", job_id, p["on_add"], p["on_drop"], p["on_type_change"])
    return await get_policy(ctx, job_id)


async def list_events(ctx: Any, job_id: int | None, limit: int, offset: int) -> tuple[list[dict[str, Any]], int]:
    where, args = ("WHERE job_id = %s", [job_id]) if job_id is not None else ("", [])
    rows = await ctx.db.fetch(
        f"SELECT id, job_id, detected_at, change, action_taken FROM repl_schema_drift_events {where} "
        f"ORDER BY detected_at DESC, id DESC LIMIT %s OFFSET %s", *args, limit, offset)
    total = await ctx.db.fetchval(f"SELECT count(*) FROM repl_schema_drift_events {where}", *args)
    return rows, int(total or 0)


async def _job(ctx: Any, job_id: int) -> dict[str, Any] | None:
    svc = ctx.registry.service("repl_jobs")
    if svc is not None:
        return await _maybe(svc.get(job_id))
    return await ctx.db.fetchrow("SELECT * FROM repl_jobs_jobs WHERE id = %s", job_id)


async def _columns(ctx: Any, catalog: str, schema: str, table: str, job_id: int) -> list[tuple[str, str]]:
    res = await ctx.trino.execute(sqlgen.columns_sql(catalog, schema, table), source=SOURCE, max_rows=10000,
                                  client_tags=console_tags(FEATURE_ID, job=job_id))
    if res.error:
        raise RuntimeError(res.error.message)
    return [(str(r[0]), str(r[1])) for r in res.rows]


def add_column_sql(target: str, column: str, dtype: str) -> str:
    return f"ALTER TABLE {target} ADD COLUMN {quote_ident(column)} {dtype}"


def widen_column_sql(target: str, column: str, dtype: str) -> str:
    return f"ALTER TABLE {target} ALTER COLUMN {quote_ident(column)} SET DATA TYPE {dtype}"


def _safe_type(t: str) -> str:
    if not all(c.isalnum() or c in " (),_" for c in t):
        raise ValueError(f"unsafe type text: {t!r}")
    return t


async def _alter(ctx: Any, sql: str, job_id: int) -> str | None:
    """Run DDL; return an error message or None."""
    try:
        res = await ctx.trino.execute(sql, source=SOURCE, client_tags=console_tags(FEATURE_ID, job=job_id))
    except Exception as e:  # noqa: BLE001
        return str(e)
    return res.error.message if res.error else None


async def _pause(ctx: Any, job_id: int, reason: str) -> None:
    svc = ctx.registry.service("repl_jobs")
    if svc is not None:
        await _maybe(svc.pause(job_id, reason))
    else:
        await ctx.db.execute("UPDATE repl_jobs_jobs SET paused_reason = %s WHERE id = %s", reason, job_id)


async def check(ctx: Any, job_id: int) -> dict[str, Any]:
    """Compare source and target columns and apply the job's policy. Returns {status, changes}."""
    job = await _job(ctx, int(job_id))
    if job is None:
        raise NotFound(str(job_id))
    jid = int(job["id"])
    source = await _columns(ctx, job["source_catalog"], job["src_schema"], job["src_table"], jid)
    target = await _columns(ctx, job["target_catalog"], job["target_schema"], job["target_table"], jid)
    if not source or not target:  # nothing to compare yet (first run creates the target)
        return {"status": "ok", "changes": []}
    d = drift.diff(source, target)
    if not any(d.values()):
        return {"status": "ok", "changes": []}

    policy = await get_policy(ctx, jid)
    tref = qualified(job["target_catalog"], job["target_schema"], job["target_table"])
    actions: list[dict[str, Any]] = []
    pause_reasons: list[str] = []

    for c in d["added"]:
        if policy["on_add"] == "auto":
            try:
                err = await _alter(ctx, add_column_sql(tref, validate_ident(c["column"]), _safe_type(c["type"])), jid)
            except ValueError as e:
                err = str(e)
            if err:
                actions.append({"change": "added", "column": c["column"], "action": "failed", "error": err})
                pause_reasons.append(f"add column {c['column']} failed: {err}")
            else:
                actions.append({"change": "added", "column": c["column"], "action": "added"})
        else:
            actions.append({"change": "added", "column": c["column"], "action": "paused"})
            pause_reasons.append(f"new source column {c['column']}")
    for c in d["dropped"]:
        if policy["on_drop"] == "pause":
            actions.append({"change": "dropped", "column": c["column"], "action": "paused"})
            pause_reasons.append(f"source column {c['column']} dropped")
        else:
            actions.append({"change": "dropped", "column": c["column"], "action": "kept"})
    for c in d["type_changed"]:
        if policy["on_type_change"] == "widen" and c["widenable"]:
            try:
                err = await _alter(ctx, widen_column_sql(tref, validate_ident(c["column"]), _safe_type(c["to"])), jid)
            except ValueError as e:
                err = str(e)
            if err:
                actions.append({"change": "type_changed", "column": c["column"], "action": "failed", "error": err})
                pause_reasons.append(f"widen {c['column']} {c['from']}->{c['to']} failed: {err}")
            else:
                actions.append({"change": "type_changed", "column": c["column"], "action": "widened"})
        else:
            actions.append({"change": "type_changed", "column": c["column"], "action": "paused"})
            pause_reasons.append(f"incompatible type change {c['column']} {c['from']}->{c['to']}")

    kinds = {a["action"] for a in actions}
    if pause_reasons:
        status, action_taken = "paused", "paused"
    elif kinds & {"added", "widened"}:
        status, action_taken = "evolved", "evolved"
    else:
        status, action_taken = "ok", "kept"

    change = {"before": [{"column": n, "type": t} for n, t in target],
              "after": [{"column": n, "type": t} for n, t in source],
              "diff": {**d, "actions": actions}}
    if not (status == "ok" and await _same_as_last(ctx, jid, change["diff"])):
        await ctx.db.execute(
            "INSERT INTO repl_schema_drift_events (job_id, change, action_taken) VALUES (%s, %s, %s)",
            jid, Jsonb(change), action_taken)
    if status == "paused":
        await _pause(ctx, jid, "schema drift: " + "; ".join(pause_reasons))
    return {"status": status, "changes": actions}


async def _same_as_last(ctx: Any, job_id: int, diff: dict[str, Any]) -> bool:
    """Suppress duplicate 'kept' events (a dropped column stays dropped on every run)."""
    last = await ctx.db.fetchval(
        "SELECT change FROM repl_schema_drift_events WHERE job_id = %s ORDER BY detected_at DESC, id DESC LIMIT 1",
        job_id)
    if isinstance(last, str):
        last = json.loads(last)
    return bool(last) and last.get("diff") == json.loads(json.dumps(diff))

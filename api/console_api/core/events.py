"""Event ingest: Trino HTTP event listener -> query_events, plus read endpoints and workers.

Mount with `mount(app)` (api_core) or include `router` at /api/v1/events and
`query_events_router` at /api/v1/query_events. `WORKERS` are `async fn(ctx)` loops.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from psycopg.types.json import Jsonb

from console_api.core.event_mapping import MappedEvent, map_event

log = logging.getLogger("console.events")

router = APIRouter(tags=["events"])
query_events_router = APIRouter(tags=["query_events"])

# Platform and acceptance traffic: console-* sources, the console/seed users, accept_* test users.
PLATFORM_EXCLUDE_SQL = (
    "(COALESCE(source, '') NOT LIKE 'console-%%' AND COALESCE(user_name, '') NOT IN ('console', 'seed') "
    r"AND COALESCE(user_name, '') NOT LIKE 'accept\_%%')"
)

LOCK_SQL = "SELECT pg_advisory_xact_lock(hashtext('console_completed_seq'))"
SEQ_SQL = "nextval('query_events_completed_seq')"
REAP_AFTER = timedelta(hours=6)
RETENTION_BATCH = 5000

_TEXT_ARRAYS = {"groups", "client_tags", "tables", "meta_tables", "catalogs", "input_tables"}
_JSONB = {"io_inputs", "io_output", "column_lineage"}
_PLAN_FIELDS = ("io_inputs", "io_output", "column_lineage")


def _params(row: dict[str, Any], cols: list[str]) -> list[Any]:
    out = []
    for c in cols:
        v = row[c]
        out.append(Jsonb(v) if c in _JSONB and v is not None else v)
    return out


def _placeholders(cols: list[str]) -> str:
    return ", ".join("%s::text[]" if c in _TEXT_ARRAYS else "%s::jsonb" if c in _JSONB else "%s" for c in cols)


async def _write_plan(conn: Any, query_id: str, plan: dict[str, Any]) -> None:
    await conn.execute(
        "INSERT INTO query_event_plans (query_id, plan, json_plan, operator_summaries) "
        "VALUES (%s, %s, %s::jsonb, %s::jsonb) ON CONFLICT (query_id) DO UPDATE SET "
        "plan = EXCLUDED.plan, json_plan = EXCLUDED.json_plan, operator_summaries = EXCLUDED.operator_summaries",
        query_id,
        plan.get("plan"),
        Jsonb(plan["json_plan"]) if plan.get("json_plan") is not None else None,
        Jsonb(plan["operator_summaries"]) if plan.get("operator_summaries") is not None else None,
    )


async def write_event(db: Any, ev: MappedEvent) -> dict[str, Any] | None:
    """Persist one mapped event. Returns the row to publish, or None when nothing changed
    (replayed created event / replayed completed event)."""
    row = ev.row
    cols = list(row)
    names = ", ".join(cols)
    marks = _placeholders(cols)
    args = _params(row, cols)
    if ev.kind == "created":
        sql = f"INSERT INTO query_events ({names}) VALUES ({marks}) ON CONFLICT (query_id) DO NOTHING RETURNING id"
        async with db.transaction() as conn:
            got = await conn.fetchrow(sql, *args)
        return {**row, "id": got["id"], "completed_seq": None} if got else None

    # completed: the advisory lock makes completed_seq order equal commit order
    updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "query_id")
    sql = (
        f"INSERT INTO query_events ({names}, completed_seq) VALUES ({marks}, {SEQ_SQL}) "
        f"ON CONFLICT (query_id) DO UPDATE SET {updates}, "
        f"completed_seq = COALESCE(query_events.completed_seq, {SEQ_SQL}) "
        "WHERE query_events.completed_seq IS NULL OR query_events.state = 'UNKNOWN' "
        "RETURNING id, completed_seq"
    )
    async with db.transaction() as conn:
        await conn.execute(LOCK_SQL)
        got = await conn.fetchrow(sql, *args)
        if got is None:
            return None
        if ev.plan:
            await _write_plan(conn, row["query_id"], ev.plan)
    return {**row, "id": got["id"], "completed_seq": got["completed_seq"]}


def _publish(ctx: Any, ev: MappedEvent, stored: dict[str, Any]) -> None:
    payload = {k: v for k, v in stored.items() if k not in _PLAN_FIELDS}
    try:
        ctx.bus.publish("query.created" if ev.kind == "created" else "query.completed", payload)
    except Exception:  # pragma: no cover
        log.exception("bus publish failed")


class Ingestor:
    """Bounded queue + single writer coroutine."""

    def __init__(self, maxsize: int = 10000) -> None:
        self.queue: asyncio.Queue[tuple[dict[str, Any], str | None]] = asyncio.Queue(maxsize=maxsize)

    def enqueue(self, body: dict[str, Any], env_header: str | None = None) -> bool:
        try:
            self.queue.put_nowait((body, env_header))
            return True
        except asyncio.QueueFull:
            return False

    async def process(self, ctx: Any, body: dict[str, Any], env_header: str | None = None) -> bool:
        ev = await asyncio.to_thread(map_event, body, ctx.settings, env_header)
        if ev is None:
            return False
        stored = await write_event(ctx.db, ev)
        if stored is not None:
            _publish(ctx, ev, stored)
        return stored is not None

    async def run(self, ctx: Any) -> None:
        while True:
            body, env_header = await self.queue.get()
            try:
                await self.process(ctx, body, env_header)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("event ingest failed")
            finally:
                self.queue.task_done()


_ingestor: Ingestor | None = None


def get_ingestor() -> Ingestor:
    global _ingestor
    if _ingestor is None:
        _ingestor = Ingestor()
    return _ingestor


def reset_ingestor() -> Ingestor:
    global _ingestor
    _ingestor = Ingestor()
    return _ingestor


def _ctx(request: Request) -> Any:
    try:
        from console_api.core.deps import get_ctx

        return get_ctx(request)
    except ImportError:  # api_core not merged yet
        return request.app.state.ctx


@router.post("/trino", status_code=202)
async def ingest(request: Request) -> dict[str, bool]:
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(400, "invalid JSON") from None
    if not isinstance(body, dict):
        raise HTTPException(400, "expected an object")
    if not get_ingestor().enqueue(body, request.headers.get("x-console-env")):
        raise HTTPException(503, "ingest queue full")
    return {"accepted": True}


# ---- read endpoints -------------------------------------------------------------------------

_REL = re.compile(r"^(\d+)\s*([smhdw])$")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_when(value: str | None) -> datetime | None:
    if not value:
        return None
    m = _REL.match(value.strip())
    if m:
        return datetime.now(UTC) - timedelta(seconds=int(m.group(1)) * _UNITS[m.group(2)])
    try:
        d = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(400, f"bad time: {value}") from None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


_LIST_COLS = (
    "id, query_id, env, internal, state, query_type, user_name, principal, groups, source, client_tags, "
    "client_info, user_agent, remote_client_address, resource_group, server_version, catalog, schema_name, "
    "sql, fingerprint, plan_hash, tables, meta_tables, catalogs, input_tables, output_table, "
    "output_table_source, create_time, execution_start_time, end_time, queued_s, analysis_s, planning_s, "
    "execution_s, cpu_s, wall_s, scheduled_s, physical_input_bytes, physical_input_rows, "
    "processed_input_bytes, processed_input_rows, output_bytes, output_rows, written_bytes, written_rows, "
    "peak_user_memory_bytes, peak_total_memory_bytes, cumulative_memory, spilled_bytes, completed_splits, "
    "error_code, error_type, failure_message, completed_seq, received_at"
)


@query_events_router.get("")
@query_events_router.get("/")
async def list_events(
    request: Request,
    user: str | None = None,
    source: str | None = None,
    state: str | None = None,
    query_type: str | None = None,
    tag: str | None = None,
    table: str | None = None,
    since: str | None = None,
    until: str | None = None,
    q: str | None = None,
    env: str | None = None,
    internal: str = "false",
    exclude_platform: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    ctx = _ctx(request)
    where: list[str] = []
    args: list[Any] = []

    def add(clause: str, *a: Any) -> None:
        where.append(clause)
        args.extend(a)

    if user:
        add("user_name = %s", user)
    if source:
        add("source = %s", source)
    if state:
        add("state = %s", state.upper())
    if query_type:
        add("query_type = %s", query_type.upper())
    if tag:
        add("client_tags @> ARRAY[%s]::text[]", tag)
    if table:
        add("tables @> ARRAY[%s]::text[]", table.lower())
    if (d := parse_when(since)) is not None:
        add("COALESCE(end_time, create_time, received_at) >= %s", d)
    if (d := parse_when(until)) is not None:
        add("COALESCE(end_time, create_time, received_at) <= %s", d)
    if q:
        add("sql ILIKE %s", "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    if env:
        add("env = %s", env)
    if internal.lower() in ("false", "0", "no"):
        add("NOT internal")
    elif internal.lower() in ("true", "1", "yes"):
        add("internal")
    if exclude_platform:
        add(PLATFORM_EXCLUDE_SQL)
    limit = max(1, min(limit, 500))
    offset = max(0, offset)
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    total = await ctx.db.fetchval(f"SELECT count(*) FROM query_events{cond}", *args)
    items = await ctx.db.fetch(
        f"SELECT {_LIST_COLS} FROM query_events{cond} "
        "ORDER BY end_time DESC, create_time DESC, id DESC LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    return {"items": items, "total": int(total or 0)}


@query_events_router.get("/stats")
async def stats(request: Request, since: str = "24h", bucket: str = "hour") -> list[dict[str, Any]]:
    if bucket not in ("hour", "day"):
        raise HTTPException(400, "bucket must be hour or day")
    ctx = _ctx(request)
    start = parse_when(since)
    return await ctx.db.fetch(
        f"SELECT date_trunc('{bucket}', end_time) AS bucket, count(*) AS total, "
        "count(*) FILTER (WHERE state = 'FAILED') AS failed, "
        "percentile_cont(0.5) WITHIN GROUP (ORDER BY wall_s) AS p50_wall_s, "
        "percentile_cont(0.95) WITHIN GROUP (ORDER BY wall_s) AS p95_wall_s, "
        "COALESCE(sum(cpu_s), 0) AS cpu_s FROM query_events "
        "WHERE end_time >= %s AND state <> 'UNKNOWN' AND NOT internal GROUP BY 1 ORDER BY 1",
        start,
    )


@query_events_router.get("/{query_id}")
async def get_event(request: Request, query_id: str) -> dict[str, Any]:
    ctx = _ctx(request)
    row = await ctx.db.fetchrow("SELECT * FROM query_events WHERE query_id = %s", query_id)
    if row is None:
        raise HTTPException(404, "query not found")
    plan = await ctx.db.fetchrow(
        "SELECT plan, json_plan, operator_summaries FROM query_event_plans WHERE query_id = %s", query_id
    )
    return {**row, "plans": plan}


def mount(app: Any) -> None:
    app.include_router(router, prefix="/api/v1/events")
    app.include_router(query_events_router, prefix="/api/v1/query_events")


# ---- workers --------------------------------------------------------------------------------

async def purge_once(ctx: Any) -> int:
    """Delete rows older than event_retention_days in batches; returns rows deleted."""
    days = int(getattr(ctx.settings, "event_retention_days", 30))
    cutoff = datetime.now(UTC) - timedelta(days=days)
    total = 0
    while True:
        n = await ctx.db.execute(
            "DELETE FROM query_events WHERE id IN (SELECT id FROM query_events "
            "WHERE COALESCE(end_time, create_time, received_at) < %s ORDER BY id LIMIT %s)",
            cutoff, RETENTION_BATCH,
        )
        total += n
        if n < RETENTION_BATCH:
            return total


async def reap_once(ctx: Any, older_than: timedelta = REAP_AFTER) -> int:
    """Non-terminal rows older than 6h -> UNKNOWN with a completed_seq so watermark consumers see them."""
    cutoff = datetime.now(UTC) - older_than
    async with ctx.db.transaction() as conn:
        await conn.execute(LOCK_SQL)
        ids = await conn.fetch(
            "SELECT query_id FROM query_events WHERE completed_seq IS NULL "
            "AND state NOT IN ('FINISHED', 'FAILED', 'UNKNOWN') "
            "AND COALESCE(create_time, received_at) < %s ORDER BY id",
            cutoff,
        )
        for r in ids:
            await conn.execute(
                f"UPDATE query_events SET state = 'UNKNOWN', completed_seq = {SEQ_SQL} WHERE query_id = %s",
                r["query_id"],
            )
    return len(ids)


async def ingest_worker(ctx: Any) -> None:
    await get_ingestor().run(ctx)


async def retention_worker(ctx: Any) -> None:
    while True:
        try:
            n = await purge_once(ctx)
            if n:
                log.info("event retention purged %s rows", n)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("event retention failed")
        await asyncio.sleep(3600)


async def reaper_worker(ctx: Any) -> None:
    while True:
        try:
            n = await reap_once(ctx)
            if n:
                log.info("event reaper marked %s rows UNKNOWN", n)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("event reaper failed")
        await asyncio.sleep(3600)


WORKERS = [ingest_worker, retention_worker, reaper_worker]

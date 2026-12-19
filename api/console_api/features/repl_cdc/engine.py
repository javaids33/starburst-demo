"""CDC batch engine: Kafka topic (Debezium envelopes, read through a Trino kafka catalog) -> Iceberg MERGE.

One batch for a job, under a Postgres advisory lock on the job:

1. probe   SELECT per partition max/min offset and count of the messages after the stored offsets;
           the batch window is CLOSED here: (stored, upper] per partition (upper capped at CONSOLE_CDC_MAX_BATCH).
2. merge   MERGE INTO target USING (latest event per primary key inside the window, by offset)
             WHEN MATCHED AND op = 'd' THEN DELETE
             WHEN MATCHED THEN UPDATE SET <all non-key columns>
             WHEN NOT MATCHED AND op <> 'd' THEN INSERT
3. commit  only after the MERGE returned (Trino returns once the Iceberg snapshot is committed) the offsets
           are advanced to `upper` in repl_cdc_offsets (one Postgres transaction, monotonic GREATEST).

Exactly-once effect = idempotent MERGE on the primary key + offsets stored after the commit:
- The target only ever holds the newest image of a key that has been applied, and applying the newest image of
  a key again is a no-op (UPDATE to the same values, DELETE of an absent row, INSERT guarded by NOT MATCHED).
- Crash/restart before step 3 (after the Iceberg commit): the offsets were not advanced, so the next batch
  re-reads the same window (the REPLAY WINDOW is exactly one batch: from the stored offsets up to the upper bound
  of the interrupted batch, plus whatever arrived since). Its lower bound is unchanged and its upper bound is
  >= the old one, so the newest event per key in the new window is still the newest event overall: the replay
  converges to the same rows. Nothing is lost (offsets never run ahead of a commit) and nothing is duplicated
  (MERGE on the key, never INSERT ... SELECT).
- Crash before or during step 2: Iceberg commits atomically, so either the whole batch is visible or none of it.
- Two workers (or API processes) never run the same job concurrently: pg_try_advisory_lock(LOCK_NS, job_id).
- A run row left `running` by a crash is closed as failed by `reconcile_orphans` when the worker restarts, which
  also publishes its single run.finished.
Limits: a key must always land in the same partition (Debezium keys by primary key, so it does); a topic that is
deleted and recreated restarts offsets at 0 and needs POST /jobs/{id}/reset-offsets; truncate events are ignored.

Only polls that find pending messages are runs (one run.finished each, target_type 'cdc'); empty polls and
setup problems (Kafka Connect down, catalog missing) are recorded on the job (`last_error`) and backed off.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from typing import Any

from psycopg.types.json import Jsonb

from ...core import runs
from ...core.sqlsafe import split_fqn
from ...core.tags import console_tags, source_for
from . import connect, service, sqlgen
from .config import CdcConfig

log = logging.getLogger("console.repl_cdc")

FEATURE_ID = "repl_cdc"
TARGET_TYPE = "cdc"
SOURCE = source_for(FEATURE_ID)
LOCK_NS = 7_203  # advisory lock namespace (first key); repl_jobs uses 7_201
TIMEOUT_S = 900
MAX_BACKOFF_S = 300.0
ACTOR = "repl_cdc"

_catalog_lock = asyncio.Lock()
_setup_ok: dict[int, tuple[Any, ...]] = {}  # job id -> signature of a job whose setup succeeded
_columns: dict[int, list[tuple[str, str]]] = {}
_backoff: dict[int, tuple[int, float]] = {}  # job id -> (consecutive failures, monotonic time of next attempt)


class SetupError(Exception):
    pass


class BatchError(Exception):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC)


def _signature(job: dict[str, Any]) -> tuple[Any, ...]:
    return (job.get("topic"), job.get("target_fqn"), job.get("source_table"), tuple(job.get("pk_columns") or ()),
            job.get("register_connector"), job.get("connector_name"))


def forget(job_id: int) -> None:
    _setup_ok.pop(job_id, None)
    _columns.pop(job_id, None)
    _backoff.pop(job_id, None)


# ---------------------------------------------------------------- locking / trino


@contextlib.asynccontextmanager
async def try_job_lock(ctx: Any, job_id: int) -> AsyncIterator[bool]:
    """Non-blocking session advisory lock per job; yields False when another worker holds it."""
    conn_cm = getattr(ctx.db, "connection", None)
    if conn_cm is None:  # FakeDb
        yield True
        return
    async with conn_cm() as conn:
        cur = await conn.execute("SELECT pg_try_advisory_lock(%s, %s) AS ok", (LOCK_NS, int(job_id)))
        row = await cur.fetchone()
        ok = bool(row["ok"] if isinstance(row, dict) else row[0])
        try:
            yield ok
        finally:
            if ok:
                with contextlib.suppress(Exception):
                    await conn.execute("SELECT pg_advisory_unlock(%s, %s)", (LOCK_NS, int(job_id)))


async def _sql(ctx: Any, sql: str, job_id: int, run_id: str | None = None, max_rows: int | None = None,
               query_ids: list[str] | None = None) -> Any:
    res = await ctx.trino.execute(sql, source=SOURCE, timeout_s=TIMEOUT_S, max_rows=max_rows,
                                  client_tags=console_tags(FEATURE_ID, job=job_id, run=run_id))
    if query_ids is not None and res.query_id:
        query_ids.append(res.query_id)
    if res.error:
        raise BatchError(res.error.message)
    return res


# ---------------------------------------------------------------- setup


def catalog_props(cfg: CdcConfig, topics: set[str] | list[str]) -> dict[str, Any]:
    return {
        "kafka.nodes": cfg.kafka_nodes,
        "kafka.table-names": ",".join(sorted(set(topics))),
        "kafka.hide-internal-columns": "false",
        "kafka.table-description-supplier": "FILE",
        "kafka.table-description-dir": cfg.topic_description_dir,
    }


async def ensure_connector(ctx: Any, job: dict[str, Any], cfg: CdcConfig) -> str | None:
    if not job.get("register_connector"):
        return job.get("connector_name")
    name, action = await connect.ensure(job, cfg)
    if name != job.get("connector_name"):
        await service.set_connector(ctx, job["id"], name)
        job["connector_name"] = name
        log.info("repl_cdc job %s: connector %s (%s)", job["id"], name, action)
    return name


async def topic_visible(ctx: Any, cfg: CdcConfig, topic: str, job_id: int) -> bool:
    try:
        res = await _sql(ctx, sqlgen.topic_exists_sql(cfg.kafka_catalog, topic), job_id, max_rows=1)
    except BatchError:  # catalog does not exist (yet)
        return False
    return bool(res.rows)


async def ensure_catalog(ctx: Any, cfg: CdcConfig, topic: str, job_id: int) -> str:
    """Make the topic a table of the kafka catalog, registering/updating the catalog through catalogs_admin."""
    if await topic_visible(ctx, cfg, topic, job_id):
        return "present"
    svc = ctx.registry.service("catalogs_admin")
    if svc is None:
        raise SetupError("catalogs_admin is not installed; cannot register the kafka catalog")
    cat = cfg.kafka_catalog
    async with _catalog_lock:
        topics = set(await service.all_topics(ctx)) | {topic}
        try:
            definition = await svc.get_definition(cat)
        except Exception as e:  # noqa: BLE001  (CatalogError(404) when not managed)
            if getattr(e, "status", None) != 404:
                raise SetupError(f"catalogs_admin: {e}") from e
            definition = None
        try:
            if definition is None:
                await svc.create(cat, "kafka", catalog_props(cfg, topics), ACTOR, note="repl_cdc topics")
                return "created"
            props = {k: v for k, v in (definition.get("properties") or {}).items() if not isinstance(v, dict)}
            current = {t for t in str(props.get("kafka.table-names") or "").split(",") if t}
            if topic in current:
                return "present"
            new = {**props, **catalog_props(cfg, current | topics)}
            await svc.update(cat, new, ACTOR, note=f"repl_cdc: add topic {topic}")
            return "updated"
        except Exception as e:  # noqa: BLE001
            raise SetupError(f"kafka catalog {cat!r}: {e}") from e


async def ensure_target(ctx: Any, job: dict[str, Any]) -> list[tuple[str, str]]:
    """Create the Iceberg target from the source table's schema when missing; return its (column, type) list."""
    cat, schema, table = split_fqn(job["target_fqn"])
    res = await _sql(ctx, sqlgen.columns_sql(cat, schema, table), job["id"], max_rows=10000)
    cols = [(str(r[0]), str(r[1])) for r in res.rows]
    if not cols:
        if not job.get("source_table"):
            raise SetupError(f"target {job['target_fqn']} does not exist and the job has no source_table")
        await _sql(ctx, sqlgen.create_schema_sql(cat, schema), job["id"])
        await _sql(ctx, sqlgen.create_target_sql(job["target_fqn"], job["source_table"]), job["id"])
        res = await _sql(ctx, sqlgen.columns_sql(cat, schema, table), job["id"], max_rows=10000)
        cols = [(str(r[0]), str(r[1])) for r in res.rows]
    names = {c for c, _ in cols}
    missing = [p for p in job["pk_columns"] if p not in names]
    if missing:
        raise SetupError(f"pk column(s) {missing} not in target {job['target_fqn']}")
    return cols


async def setup(ctx: Any, job: dict[str, Any], cfg: CdcConfig) -> tuple[list[tuple[str, str]], str | None]:
    """Connector + catalog + target. Returns (target columns, connector warning). Cached while the job is unchanged."""
    sig = _signature(job)
    if _setup_ok.get(job["id"]) == sig and job["id"] in _columns:
        return _columns[job["id"]], None
    warning = None
    try:
        await ensure_connector(ctx, job, cfg)
    except connect.ConnectError as e:  # the topic may still be readable; keep going and report
        warning = str(e)
    await ensure_catalog(ctx, cfg, job["topic"], job["id"])
    cols = await ensure_target(ctx, job)
    if warning is None:
        _setup_ok[job["id"]] = _signature(job)
    _columns[job["id"]] = cols
    return cols, warning


# ---------------------------------------------------------------- offsets / batch


async def probe(ctx: Any, cfg: CdcConfig, job: dict[str, Any], stored: Mapping[int, int]) -> list[list[Any]]:
    res = await _sql(ctx, sqlgen.probe_sql(job["topic"], cfg.kafka_catalog, stored), job["id"], max_rows=100000)
    return [list(r) for r in res.rows]


async def commit_offsets(ctx: Any, job_id: int, upper: Mapping[int, int]) -> None:
    async with ctx.db.transaction() as tx:
        for p, o in sorted(upper.items()):
            await tx.execute(
                'INSERT INTO repl_cdc_offsets (job_id, partition, "offset", updated_at) VALUES (%s, %s, %s, now()) '
                'ON CONFLICT (job_id, partition) DO UPDATE SET "offset" = GREATEST(repl_cdc_offsets."offset", '
                'EXCLUDED."offset"), updated_at = now()', job_id, int(p), int(o))


def _json_offsets(d: Mapping[int, int]) -> dict[str, int]:
    return {str(k): int(v) for k, v in sorted(d.items())}


async def run_batch(ctx: Any, cfg: CdcConfig, job: dict[str, Any], columns: list[tuple[str, str]],
                    lower: Mapping[int, int], upper: Mapping[int, int], messages: int,
                    trigger: str = "poll") -> dict[str, Any]:
    """Apply one closed window. Always records the run and publishes run.finished exactly once."""
    run_id = str(uuid.uuid4())
    lower_used = {p: int(lower.get(p, -1)) for p in upper}
    await ctx.db.execute(
        "INSERT INTO repl_cdc_runs (id, job_id, trigger, status, messages, offsets_from, offsets_to) "
        "VALUES (%s, %s, %s, 'running', %s, %s, %s)",
        run_id, job["id"], trigger, messages, Jsonb(_json_offsets(lower_used)), Jsonb(_json_offsets(upper)))
    started = utcnow()
    status, error, rows_merged = "failed", None, None
    query_ids: list[str] = []
    cancelled = False
    try:
        window = sqlgen.window_predicate(lower_used, upper)
        sql = sqlgen.merge_sql(sqlgen.target_ref(job["target_fqn"]), job["topic"], cfg.kafka_catalog, columns,
                               job["pk_columns"], window)
        res = await _sql(ctx, sql, job["id"], run_id, query_ids=query_ids)
        rows_merged = int(res.rows[0][0]) if res.rows and res.rows[0] and res.rows[0][0] is not None else 0
        # The MERGE is committed in Iceberg. Only now may the offsets move (see module docstring).
        await commit_offsets(ctx, job["id"], upper)
        status = "succeeded"
    except asyncio.CancelledError:
        cancelled = True
        status, error = "cancelled", "cancelled"
    except Exception as e:  # noqa: BLE001
        status, error = "failed", str(e) or type(e).__name__
        log.warning("repl_cdc job %s batch %s failed: %s", job["id"], run_id, error)
    try:
        await asyncio.shield(ctx.db.execute(
            "UPDATE repl_cdc_runs SET status = %s, finished_at = now(), rows_merged = %s, trino_query_ids = %s, "
            "error = %s WHERE id = %s", status, rows_merged, query_ids, error, run_id))
        if status == "succeeded":
            await asyncio.shield(ctx.db.execute(
                "UPDATE repl_cdc_jobs SET last_batch_at = now() WHERE id = %s", job["id"]))
    except Exception:  # noqa: BLE001
        log.exception("repl_cdc job %s: could not record run %s", job["id"], run_id)
    try:
        await runs.finish(
            ctx, target_type=TARGET_TYPE, target_id=job["id"], target_name=job.get("name"), run_id=run_id,
            state=status, trigger=trigger, started_at=started, finished_at=utcnow(), error=error,
            outputs=[job["target_fqn"]])
    finally:
        if cancelled:
            raise asyncio.CancelledError
    return {"run_id": run_id, "status": status, "error": error, "rows_merged": rows_merged, "messages": messages,
            "offsets_from": _json_offsets(lower_used), "offsets_to": _json_offsets(upper)}


def _batch_messages(stored: Mapping[int, int], rows: list[list[Any]], upper: Mapping[int, int]) -> int:
    total = 0
    for r in rows:
        p, lo, cnt = int(r[0]), int(r[2]), int(r[3])
        base = int(stored.get(p, lo - 1))
        total += min(cnt, int(upper[p]) - base)
    return total


async def poll_job(ctx: Any, cfg: CdcConfig, job_id: int, trigger: str = "poll") -> dict[str, Any] | None:
    """One tick for one job: setup, probe, and one batch when messages are pending.

    Returns the batch result, {"status": "idle"} when nothing is pending, {"status": "error"} for setup/probe
    problems (recorded on the job, no run), or None when the job is locked elsewhere / disabled / gone.
    """
    async with try_job_lock(ctx, job_id) as ok:
        if not ok:
            return None
        job = await service.get(ctx, job_id)
        if job is None or not job["enabled"]:
            return None
        try:
            columns, warning = await setup(ctx, job, cfg)
            stored = await service.get_offsets(ctx, job["id"])
            rows = await probe(ctx, cfg, job, stored)
        except (SetupError, BatchError, connect.ConnectError, ValueError) as e:
            _setup_ok.pop(job["id"], None)
            await service.set_error(ctx, job["id"], str(e))
            return {"status": "error", "error": str(e)}
        await service.set_error(ctx, job["id"], warning)
        if not rows:
            return {"status": "idle", "warning": warning}
        upper = sqlgen.batch_upper(stored, rows, cfg.max_batch)
        result = await run_batch(ctx, cfg, job, columns, stored, upper, _batch_messages(stored, rows, upper),
                                 trigger)
        if result["status"] == "failed":
            _setup_ok.pop(job["id"], None)  # re-check connector/catalog/target before the retry
            await service.set_error(ctx, job["id"], result["error"])
        return result


# ---------------------------------------------------------------- worker helpers


def due(job_id: int, now: float | None = None) -> bool:
    b = _backoff.get(job_id)
    return b is None or (now if now is not None else time.monotonic()) >= b[1]


def record_outcome(job_id: int, result: dict[str, Any] | None, poll_s: float, now: float | None = None) -> None:
    """Exponential backoff (poll_s * 2^n, max 300s) after failed batches or setup errors."""
    now = now if now is not None else time.monotonic()
    if result is not None and result.get("status") in ("error", "failed"):
        n = _backoff.get(job_id, (0, 0.0))[0] + 1
        _backoff[job_id] = (n, now + min(MAX_BACKOFF_S, poll_s * (2 ** (n - 1))))
    else:
        _backoff.pop(job_id, None)


async def tick(ctx: Any, cfg: CdcConfig, job_id: int) -> dict[str, Any] | None:
    try:
        result = await poll_job(ctx, cfg, job_id)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("repl_cdc job %s: tick failed", job_id)
        result = {"status": "error", "error": str(e)}
    record_outcome(job_id, result, cfg.poll_s)
    return result


async def reconcile_orphans(ctx: Any) -> int:
    """Close runs left 'running' by a crashed worker (their offsets were never advanced: the window replays)."""
    rows = await ctx.db.fetch(
        "SELECT r.id, r.job_id, r.trigger, r.started_at, j.name, j.target_fqn FROM repl_cdc_runs r "
        "JOIN repl_cdc_jobs j ON j.id = r.job_id WHERE r.status = 'running' ORDER BY r.started_at")
    n = 0
    for r in rows:
        async with try_job_lock(ctx, r["job_id"]) as ok:
            if not ok:
                continue
            err = "interrupted: the worker stopped before the batch finished; offsets were not advanced"
            changed = await ctx.db.execute(
                "UPDATE repl_cdc_runs SET status = 'failed', finished_at = now(), error = %s "
                "WHERE id = %s AND status = 'running'", err, r["id"])
            if changed:
                n += 1
                await runs.finish(ctx, target_type=TARGET_TYPE, target_id=r["job_id"], target_name=r["name"],
                                  run_id=str(r["id"]), state="failed", trigger=r["trigger"],
                                  started_at=r["started_at"], finished_at=utcnow(), error=err,
                                  outputs=[r["target_fqn"]])
    return n


# ---------------------------------------------------------------- lag / teardown


def _ts(v: Any) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=UTC)
    try:
        d = datetime.fromisoformat(str(v).replace(" UTC", ""))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


async def lag(ctx: Any, cfg: CdcConfig, job: dict[str, Any]) -> dict[str, Any]:
    stored = await service.get_offsets(ctx, job["id"])
    out: dict[str, Any] = {
        "job_id": job["id"], "topic": job["topic"], "catalog": cfg.kafka_catalog,
        "topic_table": sqlgen.topic_ref(cfg.kafka_catalog, job["topic"]),
        "last_batch_at": job.get("last_batch_at"), "last_error": job.get("last_error"), "error": None,
    }
    rows: list[list[Any]] = []
    try:
        rows = await probe(ctx, cfg, job, stored)
    except BatchError as e:
        out["error"] = str(e)
    pending = {int(r[0]): r for r in rows}
    parts = []
    oldest: datetime | None = None
    for p in sorted(set(stored) | set(pending)):
        r = pending.get(p)
        committed = stored.get(p)
        latest = int(r[1]) if r else committed
        cnt = int(r[3]) if r else 0
        ts = _ts(r[4]) if r and len(r) > 4 else None
        if ts and (oldest is None or ts < oldest):
            oldest = ts
        parts.append({"partition": p, "committed_offset": committed, "latest_offset": latest, "pending": cnt,
                      "oldest_pending_at": ts})
    out["partitions"] = parts
    out["pending_total"] = sum(x["pending"] for x in parts)
    out["lag_seconds"] = round((utcnow() - oldest).total_seconds(), 3) if oldest else 0.0
    return out


async def teardown(ctx: Any, cfg: CdcConfig, job: dict[str, Any]) -> dict[str, Any]:
    """After a job is deleted: remove the connector this feature created for it and drop its replication slot.

    Reused connectors (not named by connect.connector_name) are left alone. The kafka catalog keeps the topic listed.
    """
    forget(int(job["id"]))
    out: dict[str, Any] = {"connector_deleted": False, "slot_dropped": False}
    if job.get("connector_name") != connect.connector_name(job):
        return out
    try:
        out["connector_deleted"] = await connect.delete(cfg, job["connector_name"])
        out["slot_dropped"] = await connect.drop_slot(cfg, connect.slot_name(job))
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
        log.warning("repl_cdc job %s teardown: %s", job["id"], e)
    return out

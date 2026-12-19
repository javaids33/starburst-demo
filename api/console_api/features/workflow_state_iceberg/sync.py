"""One sync cycle: new definitions and finished runs -> Iceberg, tracked by watermarks (idempotent via MERGE)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from . import definitions as D
from . import store

BATCH = 500
TERMINAL_RUN_SOURCES = ("jobs_runs_v", "dags_runs_v")


def cluster_id(ctx: Any) -> str:
    return ctx.settings.env


# ---------------------------------------------------------------- watermarks / seen


async def get_wm(ctx: Any, source: str) -> str | None:
    return await ctx.db.fetchval("SELECT value FROM workflow_state_iceberg_watermarks WHERE source = %s", source)


async def set_wm(ctx: Any, source: str, value: str) -> None:
    await ctx.db.execute(
        "INSERT INTO workflow_state_iceberg_watermarks (source, value, updated_at) VALUES (%s, %s, now()) "
        "ON CONFLICT (source) DO UPDATE SET value = EXCLUDED.value, updated_at = now()", source, value)


async def _seen(ctx: Any, wtype: str, wid: str) -> list[dict[str, Any]]:
    return await ctx.db.fetch(
        "SELECT version, content_hash FROM workflow_state_iceberg_seen WHERE workflow_type = %s AND workflow_id = %s",
        wtype, wid)


async def _mark_seen(ctx: Any, rows: list[dict[str, Any]]) -> None:
    await ctx.db.executemany(
        "INSERT INTO workflow_state_iceberg_seen (workflow_type, workflow_id, version, content_hash) "
        "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
        [(r["workflow_type"], r["workflow_id"], r["version"], r["content_hash"]) for r in rows])


def _row(wtype: str, wid: str, version: int, definition: dict[str, Any], author: str | None,
         created_at: Any, cid: str) -> dict[str, Any]:
    return {"workflow_id": wid, "workflow_type": wtype, "version": version, "name": wid,
            "definition_json": D.canonical(definition), "author": author, "created_at": created_at,
            "content_hash": D.content_hash(definition), "cluster_id": cid}


def _unseen(rows: list[dict[str, Any]], seen: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop rows already mirrored (managed MVs match on hash alone: their version is a local sequence)."""
    out: list[dict[str, Any]] = []
    have = {(s["version"], s["content_hash"]) for s in seen}
    hashes = {s["content_hash"] for s in seen}
    for r in rows:
        if r["workflow_type"] == D.MV:
            if r["content_hash"] in hashes:
                continue
            r = {**r, "version": max([s["version"] for s in seen] + [0]) + 1}
        elif (r["version"], r["content_hash"]) in have:
            continue
        out.append(r)
    return out


# ---------------------------------------------------------------- definitions


async def collect_job_definitions(ctx: Any, cid: str) -> list[dict[str, Any]]:
    """New versions since the watermark plus every current version (catches non-versioned field edits)."""
    wm = await get_wm(ctx, "jobs_versions")
    jobs = await ctx.db.fetch("SELECT * FROM jobs_jobs WHERE NOT generated ORDER BY name")
    out: list[dict[str, Any]] = []
    for job in jobs:
        if wm is None:
            vers = await ctx.db.fetch("SELECT * FROM jobs_versions WHERE job_id = %s ORDER BY version", job["id"])
        else:
            vers = await ctx.db.fetch(
                "SELECT * FROM jobs_versions WHERE job_id = %s AND (version = %s OR created_at >= %s::timestamptz) "
                "ORDER BY version", job["id"], job["current_version"], wm)
        rows = [_row(D.JOB, job["name"], v["version"], D.job_definition(job, v), v["created_by"], v["created_at"], cid)
                for v in vers]
        # job-level fields reflect "now", so only the current version can have drifted; older ones keep their hash
        out.extend(_unseen(rows, await _seen(ctx, D.JOB, job["name"])))
    return out


async def collect_dag_definitions(ctx: Any, cid: str) -> list[dict[str, Any]]:
    wm = await get_wm(ctx, "dags_versions")
    names = await D.job_names(ctx)
    dags = await ctx.db.fetch("SELECT * FROM dags_dags WHERE NOT generated ORDER BY name")
    out: list[dict[str, Any]] = []
    for dag in dags:
        if wm is None:
            vers = await ctx.db.fetch("SELECT * FROM dags_versions WHERE dag_id = %s ORDER BY version", dag["id"])
        else:
            vers = await ctx.db.fetch(
                "SELECT * FROM dags_versions WHERE dag_id = %s AND (version = %s OR created_at >= %s::timestamptz) "
                "ORDER BY version", dag["id"], dag["current_version"], wm)
        rows = [_row(D.DAG, dag["name"], v["version"], D.dag_definition(dag, v, names), v["created_by"],
                     v["created_at"], cid) for v in vers]
        out.extend(_unseen(rows, await _seen(ctx, D.DAG, dag["name"])))
    return out


async def collect_mv_definitions(ctx: Any, cid: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for mv in await ctx.db.fetch("SELECT * FROM managed_mv_defs ORDER BY id"):
        wid = D.mv_workflow_id(mv)
        rows = [_row(D.MV, wid, 0, D.mv_definition(mv), mv.get("owner"), mv.get("updated_at"), cid)]
        out.extend(_unseen(rows, await _seen(ctx, D.MV, wid)))
    return out


async def sync_definitions(ctx: Any, cid: str) -> int:
    started = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()  # margin for long-open transactions
    total = 0
    for name, fn, wm_src in (("jobs", collect_job_definitions, "jobs_versions"),
                             ("dags", collect_dag_definitions, "dags_versions"),
                             ("managed_mv", collect_mv_definitions, "managed_mv_defs")):
        try:
            rows = await fn(ctx, cid)
        except Exception as e:  # source feature missing/disabled: skip, others continue
            ctx.log.debug("workflow_state_iceberg: %s definitions unavailable: %s", name, e)
            continue
        if rows:
            await store.merge_definitions(ctx, rows)
            await _mark_seen(ctx, rows)
            total += len(rows)
        await set_wm(ctx, wm_src, started)
    return total


# ---------------------------------------------------------------- runs


async def _node_states(ctx: Any, run_ids: list[Any]) -> dict[str, dict[str, Any]]:
    if not run_ids:
        return {}
    rows = await ctx.db.fetch(
        "SELECT run_id, node_key, job_name, state, hold_reason, started_at, finished_at FROM dags_node_runs_v "
        "WHERE run_id = ANY(%s)", run_ids)
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        out.setdefault(str(r["run_id"]), {})[r["node_key"]] = {
            "state": r["state"], "job_name": r["job_name"], "hold_reason": r["hold_reason"],
            "started_at": store.iso(r["started_at"]), "finished_at": store.iso(r["finished_at"])}
    return out


async def _runs_batch(ctx: Any, source: str, cid: str) -> tuple[list[dict[str, Any]], str | None]:
    wm = await get_wm(ctx, source)
    ts, _, rid = (wm or "").partition("|")
    ts = ts or "1970-01-01T00:00:00+00:00"
    rid = rid or "00000000-0000-0000-0000-000000000000"
    if source == "jobs_runs_v":
        rows = await ctx.db.fetch(
            "SELECT * FROM jobs_runs_v WHERE finished_at IS NOT NULL AND (finished_at, run_id) > (%s::timestamptz, "
            "%s::uuid) ORDER BY finished_at, run_id LIMIT %s", ts, rid, BATCH)
    else:
        rows = await ctx.db.fetch(
            "SELECT * FROM dags_runs_v WHERE finished_at IS NOT NULL AND (finished_at, run_id) > (%s::timestamptz, "
            "%s::uuid) ORDER BY finished_at, run_id LIMIT %s", ts, rid, BATCH)
    if not rows:
        return [], None
    nodes = await _node_states(ctx, [r["run_id"] for r in rows]) if source == "dags_runs_v" else {}
    out = []
    for r in rows:
        is_job = source == "jobs_runs_v"
        started = r.get("started_at") or r.get("queued_at") or r["finished_at"]
        if is_job:
            states: Any = {"attempt": r.get("attempt"), "error": r.get("error"), "outputs": r.get("outputs") or [],
                           "run_as": r.get("run_as")}
        else:
            states = nodes.get(str(r["run_id"]), {})
        out.append({
            "run_id": str(r["run_id"]), "workflow_id": r["job_name"] if is_job else r["dag_name"],
            "workflow_type": D.JOB if is_job else D.DAG, "version": r["version"], "state": r["state"],
            "trigger": r["trigger"], "started_at": started, "finished_at": r["finished_at"],
            "node_states_json": json.dumps(states, sort_keys=True, default=str), "cluster_id": cid})
    last = rows[-1]
    return out, f"{store.iso(last['finished_at'])}|{last['run_id']}"


async def sync_runs(ctx: Any, cid: str) -> int:
    total = 0
    for source in TERMINAL_RUN_SOURCES:
        try:
            rows, wm = await _runs_batch(ctx, source, cid)
        except Exception as e:
            ctx.log.debug("workflow_state_iceberg: %s unavailable: %s", source, e)
            continue
        if rows and wm:
            await store.merge_runs(ctx, rows)
            await set_wm(ctx, source, wm)
            total += len(rows)
    return total


_ready = False


async def sync_once(ctx: Any) -> dict[str, Any]:
    """Ensure tables, then mirror definitions and runs. Raises if Trino is unavailable (the worker retries)."""
    global _ready
    if ctx.trino is None:
        return {"definitions": 0, "runs": 0, "skipped": "trino unavailable"}
    if not _ready:
        await store.ensure_tables(ctx)
        _ready = True
    cid = cluster_id(ctx)
    d = await sync_definitions(ctx, cid)
    r = await sync_runs(ctx, cid)
    return {"definitions": d, "runs": r, "cluster_id": cid}

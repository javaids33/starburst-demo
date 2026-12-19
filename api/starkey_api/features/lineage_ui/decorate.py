"""Enrich a lineage.graph with freshness, owners, incidents, last run state and health. Every source is optional."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

log = logging.getLogger(__name__)

FAILED_STATES = {"failed", "error", "errored", "cancelled_error", "timed_out"}


async def _safe(coro: Any, default: Any = None) -> Any:
    try:
        return await coro
    except Exception as e:  # noqa: BLE001 - each decoration source is optional
        log.debug("lineage_ui source unavailable: %s", e)
        return default


async def _per_node(ids: list[str], fn: Any) -> dict[str, Any]:
    sem = asyncio.Semaphore(16)

    async def one(i: str) -> Any:
        async with sem:
            return await _safe(fn(i))

    return dict(zip(ids, await asyncio.gather(*(one(i) for i in ids)), strict=True))


async def _incidents(db: Any, ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    rows = await db.fetch(
        "SELECT id, fqn, kind, severity, title, status, opened_at FROM incidents_open WHERE fqn = ANY(%s) "
        "ORDER BY opened_at DESC", ids,
    )
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r["fqn"], []).append(r)
    return out


async def _job_runs(db: Any, ids: list[str]) -> dict[str, dict[str, Any]]:
    rows = await db.fetch(
        "SELECT DISTINCT ON (o.fqn) o.fqn, r.run_id, r.job_name, r.state, r.finished_at, r.started_at, r.error "
        "FROM jobs_runs_v r, unnest(r.outputs) AS o(fqn) WHERE o.fqn = ANY(%s) "
        "ORDER BY o.fqn, COALESCE(r.finished_at, r.started_at, r.queued_at) DESC NULLS LAST", ids,
    )
    return {r["fqn"]: {"source": "job", "id": r["run_id"], "name": r["job_name"], "state": r["state"],
                       "at": r["finished_at"] or r["started_at"], "error": r["error"]} for r in rows}


async def _mv_runs(db: Any, ids: list[str]) -> dict[str, dict[str, Any]]:
    rows = await db.fetch(
        "SELECT DISTINCT ON (target_fqn) target_fqn, refresh_id, state, started_at, finished_at, error "
        "FROM managed_mv_refreshes_v WHERE target_fqn = ANY(%s) "
        "ORDER BY target_fqn, COALESCE(finished_at, started_at) DESC NULLS LAST", ids,
    )
    return {r["target_fqn"]: {"source": "mv", "id": r["refresh_id"], "name": r["target_fqn"], "state": r["state"],
                              "at": r["finished_at"] or r["started_at"], "error": r["error"]} for r in rows}


def _ts(v: Any) -> float:
    return v.timestamp() if hasattr(v, "timestamp") else 0.0


async def decorate(ctx: Any, graph: dict[str, Any]) -> dict[str, Any]:
    ids = [n["id"] for n in graph.get("nodes", [])]
    reg = ctx.registry
    fresh, contacts, health = {}, {}, {}
    if ids and (svc := reg.service("freshness")) is not None:
        fresh = await _per_node(ids, svc.get)
    if ids and (svc := reg.service("gov_tags")) is not None:
        contacts = await _per_node(ids, svc.effective_contacts)
    if ids and (svc := reg.service("health_score")) is not None:
        health = await _per_node(ids, svc.get)
    inc = await _safe(_incidents(ctx.db, ids), {}) if ids else {}
    jr = await _safe(_job_runs(ctx.db, ids), {}) if ids else {}
    mr = await _safe(_mv_runs(ctx.db, ids), {}) if ids else {}

    nodes = []
    for n in graph.get("nodes", []):
        i = n["id"]
        f = fresh.get(i) or {}
        c = contacts.get(i) or {}
        runs = [r for r in (jr.get(i), mr.get(i)) if r]
        last = max(runs, key=lambda r: _ts(r["at"])) if runs else None
        h = health.get(i)
        nodes.append({
            **n,
            "last_refreshed_at": f.get("last_data_change_at") or n.get("last_write_at"),
            "owner": _contact(c, "owner"),
            "team": _contact(c, "team"),
            "open_incidents": inc.get(i, []),
            "last_run_state": last["state"] if last else None,
            "last_run": last,
            "health_score": h.get("score") if isinstance(h, dict) else h,
        })
    return {**graph, "nodes": nodes}


def _contact(c: dict[str, Any], key: str) -> Any:
    v = c.get(key)
    return v.get("value") if isinstance(v, dict) else v

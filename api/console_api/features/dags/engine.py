"""DAG run engine: ready-node computation, enqueue via jobs, hold-and-explain, terminal run.finished."""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any

from ...core import runs as core_runs
from .graph import parents_of
from .service import jobs_service

log = logging.getLogger("console.dags")

TICK_S = 2.0
DONE = {"succeeded", "failed", "upstream_failed", "held", "skipped"}
BAD = {"failed", "upstream_failed", "held"}
ACTIVE = {"queued", "running"}


async def _maybe(v: Any) -> Any:
    return await v if inspect.isawaitable(v) else v


def _short(s: Any) -> str:
    return str(s or "unknown error")[:200]


def _cause(key: str, parents: list[str], st: dict[str, dict[str, Any]], run_id: str) -> str:
    """Why a node cannot run: names the root failed node (propagated through held / upstream_failed parents)."""
    for p in parents:
        n = st[p]
        if n["state"] == "failed":
            who = n.get("job_name") or n.get("job_id")
            return f"upstream {p} ({who}) failed in run {run_id}: {_short(n.get('error'))}"
    for p in parents:
        n = st[p]
        if n["state"] in ("held", "upstream_failed") and n.get("hold_reason"):
            r = n["hold_reason"]
            return r.split(": ", 1)[1] if r.startswith(("held: ", "upstream_failed: ")) else r
    return f"upstream of {key} did not succeed in run {run_id}"


def decide(node: dict[str, Any], parents: list[str], st: dict[str, dict[str, Any]]) -> str:
    """'ready' | 'wait' | 'blocked' for a pending node under its trigger rule."""
    if not parents:
        return "ready"
    ps = [st[p]["state"] for p in parents]
    rule = node.get("trigger_rule") or "all_success"
    if rule == "all_done":
        return "ready" if all(s in DONE for s in ps) else "wait"
    if rule == "one_success":
        if "succeeded" in ps:
            return "ready"
        return "blocked" if all(s in DONE for s in ps) else "wait"
    # all_success: skipped parents (only_nodes) count as satisfied
    if any(s in BAD for s in ps):
        return "blocked"
    return "ready" if all(s in ("succeeded", "skipped") for s in ps) else "wait"


async def _refresh_active(ctx: Any, tx: Any, run: dict[str, Any], st: dict[str, dict[str, Any]]) -> None:
    svc = jobs_service(ctx)
    for key, n in st.items():
        if n["state"] not in ACTIVE or not n.get("job_run_id"):
            continue
        jr = await _maybe(svc.get_run(n["job_run_id"]))
        if jr is None:
            new, err = "failed", "job run not found"
        elif jr["state"] == "succeeded":
            new, err = "succeeded", None
        elif jr["state"] in ("failed", "cancelled"):
            new, err = "failed", jr.get("error") or jr["state"]
        elif jr["state"] == "running" and n["state"] == "queued":
            await tx.execute(
                "UPDATE dags_node_runs SET state = 'running', started_at = now() "
                "WHERE dag_run_id = %s AND node_key = %s",
                run["id"], key,
            )
            n["state"] = "running"
            continue
        else:
            continue
        outs = list((jr or {}).get("outputs") or [])
        await tx.execute(
            "UPDATE dags_node_runs SET state = %s, error = %s, outputs = %s, finished_at = now(), "
            "started_at = COALESCE(started_at, now()) WHERE dag_run_id = %s AND node_key = %s",
            new, err, outs, run["id"], key,
        )
        n.update(state=new, error=err, outputs=outs)


async def step_run(ctx: Any, tx: Any, run: dict[str, Any]) -> str | None:
    """Advance one running dag run inside a transaction holding its row lock. Returns final state if it ended."""
    rid = str(run["id"])
    ver = await tx.fetchrow(
        "SELECT * FROM dags_versions WHERE dag_id = %s AND version = %s", run["dag_id"], run["version"])
    dag = await tx.fetchrow("SELECT * FROM dags_dags WHERE id = %s", run["dag_id"])
    nodes = {n["key"]: n for n in ver["nodes"]}
    parents = parents_of(ver["edges"])
    rows = await tx.fetch("SELECT * FROM dags_node_runs WHERE dag_run_id = %s", run["id"])
    st = {r["node_key"]: r for r in rows}

    await _refresh_active(ctx, tx, run, st)

    # propagate blocked nodes to a fixpoint (chains of upstream_failed / held in one tick)
    changed = True
    while changed:
        changed = False
        for key, node in nodes.items():
            n = st[key]
            if n["state"] != "pending" or decide(node, parents.get(key, []), st) != "blocked":
                continue
            why = _cause(key, parents.get(key, []), st, rid)
            if node.get("hold_until_fresh"):
                new, reason = "held", f"held: {why}"
            else:
                new, reason = "upstream_failed", f"upstream_failed: {why}"
            await tx.execute(
                "UPDATE dags_node_runs SET state = %s, hold_reason = %s, finished_at = now() "
                "WHERE dag_run_id = %s AND node_key = %s", new, reason, run["id"], key,
            )
            n.update(state=new, hold_reason=reason)
            changed = True

    # enqueue ready nodes up to max_parallel
    slots = max(int(dag["max_parallel"]) - sum(1 for n in st.values() if n["state"] in ACTIVE), 0)
    svc = None
    for key, node in nodes.items():
        n = st[key]
        if slots <= 0:
            break
        if n["state"] != "pending" or decide(node, parents.get(key, []), st) != "ready":
            continue
        svc = svc or jobs_service(ctx)
        merged = {**(run["params"] or {}), **(node.get("params") or {})}
        try:
            job_run_id = await _maybe(svc.enqueue_run(
                node["job_id"], trigger="dag", params=merged, run_as=run["run_as"],
                extra_tags=[f"dag:{run['dag_id']}", f"dagrun:{rid}"],
            ))
        except Exception as e:  # missing / invalid job: fail the node, let rules decide downstream
            log.warning("dag run %s node %s enqueue failed: %s", rid, key, e)
            await tx.execute(
                "UPDATE dags_node_runs SET state = 'failed', error = %s, started_at = now(), finished_at = now() "
                "WHERE dag_run_id = %s AND node_key = %s", f"enqueue failed: {_short(e)}", run["id"], key,
            )
            n.update(state="failed", error=f"enqueue failed: {_short(e)}")
            continue
        await tx.execute(
            "UPDATE dags_node_runs SET state = 'queued', job_run_id = %s, started_at = now() "
            "WHERE dag_run_id = %s AND node_key = %s", str(job_run_id), run["id"], key,
        )
        n.update(state="queued", job_run_id=str(job_run_id))
        slots -= 1

    # a failed enqueue can block more nodes next tick; if nothing is pending/active the run is over
    if any(n["state"] == "pending" or n["state"] in ACTIVE for n in st.values()):
        return None
    states = [n["state"] for n in st.values()]
    final = "failed" if any(s in ("failed", "upstream_failed") for s in states) else (
        "held" if "held" in states else "succeeded")
    await tx.execute(
        "UPDATE dags_runs SET state = %s, finished_at = now() WHERE id = %s", final, run["id"],
    )
    return final


async def _resolve_after_retry(ctx: Any, run_id: Any) -> None:
    """A retried run that now succeeded publishes no second run.finished (exactly once per run), so the run_failed
    incidents its first finish opened would stay open; resolve them the way a succeeded run.finished would."""
    svc = ctx.registry.service("incidents")
    dag_id = await ctx.db.fetchval("SELECT dag_id FROM dags_runs WHERE id = %s", run_id)
    if svc is None or dag_id is None:
        return
    try:
        await svc.resolve(dedup_key=f"dag:{dag_id}:", resolution=f"retried run {run_id} succeeded", prefix=True)
    except Exception:
        log.warning("resolving incidents of retried dag run %s failed", run_id, exc_info=True)


async def publish_finish(ctx: Any, run_id: Any, final: str) -> None:
    """Exactly-once run.finished: guarded by dags_runs.finish_published (retry_failed reopens runs)."""
    row = await ctx.db.fetchrow(
        "UPDATE dags_runs r SET finish_published = true FROM dags_dags d WHERE r.id = %s AND d.id = r.dag_id "
        "AND NOT r.finish_published AND r.state <> 'running' "
        "RETURNING r.id, r.dag_id, r.trigger, r.started_at, r.finished_at, d.name, d.owner, d.team",
        run_id,
    )
    if not row:
        if final == "succeeded":
            await _resolve_after_retry(ctx, run_id)
        return
    if final == "succeeded":
        outs = await ctx.db.fetch(
            "SELECT DISTINCT o AS fqn FROM dags_node_runs n, unnest(n.outputs) o "
            "WHERE n.dag_run_id = %s ORDER BY o", run_id)
    else:
        # A failed run's outputs are what it did NOT refresh (run_failed incidents and subscriptions key on them):
        # the outputs its failed / upstream_failed / held nodes had in their last successful run of this DAG, not
        # the tables healthy nodes wrote.
        outs = await ctx.db.fetch(
            "SELECT DISTINCT o AS fqn FROM dags_node_runs n "
            "CROSS JOIN LATERAL (SELECT p.outputs FROM dags_node_runs p JOIN dags_runs pr ON pr.id = p.dag_run_id "
            "WHERE pr.dag_id = %s AND p.node_key = n.node_key AND p.state = 'succeeded' "
            "AND cardinality(p.outputs) > 0 ORDER BY p.finished_at DESC NULLS LAST LIMIT 1) j, unnest(j.outputs) o "
            "WHERE n.dag_run_id = %s AND n.state IN ('failed', 'upstream_failed', 'held') ORDER BY o",
            row["dag_id"], run_id)
    outputs = [r["fqn"] for r in outs]
    failed = await ctx.db.fetch(
        "SELECT node_key, error, hold_reason FROM dags_node_runs WHERE dag_run_id = %s "
        "AND state IN ('failed', 'upstream_failed', 'held') ORDER BY node_key", run_id,
    )
    err = None
    if final != "succeeded" and failed:
        f = failed[0]
        err = f"node {f['node_key']}: {_short(f['error'] or f['hold_reason'])}"
    state = final if final in core_runs.STATES else ("failed" if final == "held" else "cancelled")
    await core_runs.finish(
        ctx, target_type="dag", target_id=str(row["dag_id"]), target_name=row["name"], run_id=str(row["id"]),
        state=state, trigger=row["trigger"], started_at=row["started_at"], finished_at=row["finished_at"],
        error=err, outputs=outputs, owner=row["owner"], team=row["team"],
    )


async def tick(ctx: Any) -> int:
    """Advance every running dag run once. Returns the number of runs processed."""
    ids = [r["id"] for r in await ctx.db.fetch("SELECT id FROM dags_runs WHERE state = 'running' ORDER BY started_at")]
    n = 0
    for rid in ids:
        final: str | None = None
        try:
            async with ctx.db.transaction() as tx:
                run = await tx.fetchrow(
                    "SELECT * FROM dags_runs WHERE id = %s AND state = 'running' FOR UPDATE SKIP LOCKED", rid)
                if run is None:
                    continue
                final = await step_run(ctx, tx, run)
                n += 1
        except Exception:
            ctx.log.exception("dag run %s step failed", rid)
            continue
        if final:
            await publish_finish(ctx, rid, final)
    # crash recovery: terminal runs whose run.finished was never published
    for r in await ctx.db.fetch(
        "SELECT id, state FROM dags_runs WHERE state <> 'running' AND NOT finish_published"
    ):
        await publish_finish(ctx, r["id"], r["state"])
    return n


async def cancel_run(ctx: Any, run_id: Any) -> bool:
    """Cancel a running dag run: cancel in-flight job runs, mark the rest skipped, publish run.finished once."""
    async with ctx.db.transaction() as tx:
        run = await tx.fetchrow("SELECT * FROM dags_runs WHERE id = %s AND state = 'running' FOR UPDATE", run_id)
        if run is None:
            return False
        rows = await tx.fetch("SELECT * FROM dags_node_runs WHERE dag_run_id = %s", run_id)
        svc = ctx.registry.service("jobs")
        for r in rows:
            if r["state"] in ACTIVE and r["job_run_id"] and svc is not None and hasattr(svc, "cancel_run"):
                try:
                    await _maybe(svc.cancel_run(r["job_run_id"]))
                except Exception:
                    ctx.log.warning("cancel of job run %s failed", r["job_run_id"], exc_info=True)
        await tx.execute(
            "UPDATE dags_node_runs SET "
            "state = CASE WHEN state IN ('queued', 'running') THEN 'failed' ELSE 'skipped' END, "
            "error = CASE WHEN state IN ('queued', 'running') THEN 'cancelled' ELSE error END, "
            "hold_reason = 'cancelled', finished_at = now() "
            "WHERE dag_run_id = %s AND state IN ('pending', 'queued', 'running', 'held')", run_id,
        )
        await tx.execute("UPDATE dags_runs SET state = 'cancelled', finished_at = now() WHERE id = %s", run_id)
    await publish_finish(ctx, run_id, "cancelled")
    return True


async def retry_failed(ctx: Any, run_id: Any) -> list[str]:
    """Reset failed / upstream_failed / held nodes to pending and reopen the run. Returns reset node keys."""
    async with ctx.db.transaction() as tx:
        run = await tx.fetchrow("SELECT * FROM dags_runs WHERE id = %s FOR UPDATE", run_id)
        if run is None:
            raise KeyError(str(run_id))
        if run["state"] == "cancelled":
            raise ValueError("cancelled runs cannot be retried")
        rows = await tx.fetch(
            "UPDATE dags_node_runs SET state = 'pending', job_run_id = NULL, hold_reason = NULL, error = NULL, "
            "started_at = NULL, finished_at = NULL WHERE dag_run_id = %s "
            "AND state IN ('failed', 'upstream_failed', 'held') RETURNING node_key", run_id,
        )
        if not rows:
            raise ValueError("no failed, upstream_failed or held nodes to retry")
        await tx.execute("UPDATE dags_runs SET state = 'running', finished_at = NULL WHERE id = %s", run_id)
    return sorted(r["node_key"] for r in rows)


async def run_worker(ctx: Any) -> None:
    """Worker: tick every 2s, or sooner when a job run finishes."""
    sub = ctx.bus.subscribe("run.finished")
    loop = asyncio.get_running_loop()
    try:
        while True:
            try:
                await tick(ctx)
            except asyncio.CancelledError:
                raise
            except Exception:
                ctx.log.exception("dags tick failed")
            deadline = loop.time() + TICK_S
            try:
                while True:
                    evt = await sub.get(timeout=max(deadline - loop.time(), 0.01))
                    if evt.get("target_type") == "job":
                        break
            except TimeoutError:
                pass
    finally:
        sub.close()

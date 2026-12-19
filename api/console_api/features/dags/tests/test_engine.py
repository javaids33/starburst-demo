from __future__ import annotations

from typing import Any

import pytest

from console_api.features.dags import engine, service
from console_api.testing.db import assert_run_finished_once

from .conftest import FakeJobs, edges, nodes

pytestmark = pytest.mark.pg_features("dags")

DIAMOND = edges(("a", "c"), ("b", "c"))


async def mk(ctx: Any, name: str, ns: list[dict[str, Any]], es: list[dict[str, Any]], **kw: Any) -> str:
    return await service.create_dag(ctx, {"name": name, "nodes": ns, "edges": es, **kw}, created_by="alice")


async def states(ctx: Any, run_id: str) -> dict[str, str]:
    rows = await ctx.db.fetch("SELECT node_key, state FROM dags_node_runs WHERE dag_run_id = %s", run_id)
    return {r["node_key"]: r["state"] for r in rows}


async def run_state(ctx: Any, run_id: str) -> str:
    return await ctx.db.fetchval("SELECT state FROM dags_runs WHERE id = %s", run_id)


async def test_diamond_runs_c_after_both(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "dia", nodes("a", "b", "c"), DIAMOND)
    rid = await service.start_run(ctx, did, "manual", {}, "alice")
    await engine.tick(ctx)
    assert sorted(jobs.active()) == ["a", "b"]  # c not yet
    jobs.finish("a")
    await engine.tick(ctx)
    assert sorted(jobs.active()) == ["b"] and "c" not in jobs.names_enqueued()
    jobs.finish("b", outputs=["iceberg.s.t1"])
    await engine.tick(ctx)
    assert jobs.active() == ["c"]
    e = jobs.enqueued[-1]
    assert e["trigger"] == "dag" and e["run_as"] == "alice"
    assert f"dag:{did}" in e["extra_tags"] and f"dagrun:{rid}" in e["extra_tags"]
    jobs.finish("c", outputs=["iceberg.s.t2"])
    await engine.tick(ctx)
    assert await run_state(ctx, rid) == "succeeded"
    payload = assert_run_finished_once(ctx.bus, rid)
    assert payload["target_type"] == "dag" and payload["state"] == "succeeded"
    assert payload["outputs"] == ["iceberg.s.t1", "iceberg.s.t2"]
    await engine.tick(ctx)
    assert_run_finished_once(ctx.bus, rid)


async def test_failure_upstream_failed_and_retry_failed(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "fail", nodes("a", "b", "c"), DIAMOND)
    rid = await service.start_run(ctx, did, "manual", {}, "alice")
    await engine.tick(ctx)
    jobs.finish("a")
    jobs.finish("b", "failed", error="boom " + "x" * 300)
    await engine.tick(ctx)
    st = await states(ctx, rid)
    assert st == {"a": "succeeded", "b": "failed", "c": "upstream_failed"}
    reason = await ctx.db.fetchval("SELECT hold_reason FROM dags_node_runs WHERE dag_run_id=%s AND node_key='c'", rid)
    assert f"upstream b (b) failed in run {rid}: boom" in reason
    assert len(reason.split(": ", 2)[2]) <= 200
    assert await run_state(ctx, rid) == "failed"
    done = assert_run_finished_once(ctx.bus, rid)
    assert done["state"] == "failed"
    n_before = len(jobs.enqueued)

    # retry: only B and C re-run, A is untouched
    from console_api.features.dags.engine import retry_failed
    assert await retry_failed(ctx, rid) == ["b", "c"]
    await engine.tick(ctx)
    assert jobs.names_enqueued()[n_before:] == ["b"]
    jobs.finish("b")
    await engine.tick(ctx)
    assert jobs.names_enqueued()[n_before:] == ["b", "c"]
    jobs.finish("c")
    await engine.tick(ctx)
    assert await run_state(ctx, rid) == "succeeded"
    assert jobs.names_enqueued().count("a") == 1
    assert_run_finished_once(ctx.bus, rid)  # still exactly one


async def test_retry_rejects_when_nothing_failed(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "ok1", nodes("a"), [])
    rid = await service.start_run(ctx, did)
    await engine.tick(ctx)
    jobs.finish("a")
    await engine.tick(ctx)
    with pytest.raises(ValueError):
        await engine.retry_failed(ctx, rid)


async def test_all_done_runs_after_failure(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "alldone", nodes("a", "b", "c", c={"trigger_rule": "all_done"}), DIAMOND)
    rid = await service.start_run(ctx, did)
    await engine.tick(ctx)
    jobs.finish("a")
    jobs.finish("b", "failed", error="nope")
    await engine.tick(ctx)
    assert jobs.active() == ["c"]
    jobs.finish("c")
    await engine.tick(ctx)
    assert await run_state(ctx, rid) == "failed"  # B still failed the run
    assert (await states(ctx, rid))["c"] == "succeeded"


async def test_one_success(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "one", nodes("a", "b", "c", c={"trigger_rule": "one_success"}), DIAMOND)
    rid = await service.start_run(ctx, did)
    await engine.tick(ctx)
    jobs.finish("a")
    await engine.tick(ctx)
    assert "c" in jobs.active()  # runs while b is still running
    jobs.finish("b", "failed", error="x")
    jobs.finish("c")
    await engine.tick(ctx)
    assert await run_state(ctx, rid) == "failed"


async def test_one_success_blocked_when_all_parents_fail(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "one2", nodes("a", "b", "c", c={"trigger_rule": "one_success"}), DIAMOND)
    rid = await service.start_run(ctx, did)
    await engine.tick(ctx)
    jobs.finish("a", "failed", error="e1")
    jobs.finish("b", "failed", error="e2")
    await engine.tick(ctx)
    assert (await states(ctx, rid))["c"] == "upstream_failed"


async def test_hold_until_fresh_holds_and_explains(ctx: Any, jobs: FakeJobs) -> None:
    ns = nodes("a", "b", "c", "d", c={"hold_until_fresh": True})
    did = await mk(ctx, "hold", ns, edges(("a", "b"), ("b", "c"), ("c", "d")))
    rid = await service.start_run(ctx, did)
    await engine.tick(ctx)
    jobs.finish("a")
    await engine.tick(ctx)
    jobs.finish("b", "failed", error="table missing")
    await engine.tick(ctx)
    st = await states(ctx, rid)
    assert st == {"a": "succeeded", "b": "failed", "c": "held", "d": "upstream_failed"}
    rows = {r["node_key"]: r["hold_reason"] for r in await ctx.db.fetch(
        "SELECT node_key, hold_reason FROM dags_node_runs_v WHERE run_id = %s", rid)}
    assert rows["c"] == f"held: upstream b (b) failed in run {rid}: table missing"
    assert "upstream b (b) failed" in rows["d"]  # root cause propagated
    v = await ctx.db.fetchrow("SELECT * FROM dags_runs_v WHERE run_id = %s", rid)
    assert v["failed_nodes"] == 2 and v["held_nodes"] == 1 and v["dag_name"] == "hold"
    # retry resets held nodes too
    assert await engine.retry_failed(ctx, rid) == ["b", "c", "d"]


async def test_max_parallel_one_never_overlaps(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "serial", nodes("a", "b", "c", "d"), [], max_parallel=1)
    rid = await service.start_run(ctx, did)
    for _ in range(4):
        await engine.tick(ctx)
        assert len(jobs.active()) == 1
        await engine.tick(ctx)
        assert len(jobs.active()) == 1
        jobs.finish(jobs.active()[0])
    await engine.tick(ctx)
    assert await run_state(ctx, rid) == "succeeded"
    assert sorted(jobs.names_enqueued()) == ["a", "b", "c", "d"]


async def test_only_nodes_skips_others(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "only", nodes("a", "b", "c"), DIAMOND)
    rid = await service.start_run(ctx, did, only_nodes=["c"])
    await engine.tick(ctx)
    assert jobs.active() == ["c"]
    jobs.finish("c")
    await engine.tick(ctx)
    assert await states(ctx, rid) == {"a": "skipped", "b": "skipped", "c": "succeeded"}
    assert await run_state(ctx, rid) == "succeeded"
    reason = await ctx.db.fetchval("SELECT hold_reason FROM dags_node_runs WHERE dag_run_id=%s AND node_key='a'", rid)
    assert "only_nodes" in reason
    with pytest.raises(Exception, match="unknown node"):
        await service.start_run(ctx, did, only_nodes=["zzz"])


async def test_cancel_run(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "canc", nodes("a", "b", "c"), edges(("a", "b"), ("b", "c")))
    rid = await service.start_run(ctx, did)
    await engine.tick(ctx)
    assert await engine.cancel_run(ctx, rid) is True
    assert await engine.cancel_run(ctx, rid) is False
    assert len(jobs.cancelled) == 1
    await engine.tick(ctx)
    assert await run_state(ctx, rid) == "cancelled"
    assert assert_run_finished_once(ctx.bus, rid)["state"] == "cancelled"
    with pytest.raises(ValueError, match="cancelled"):
        await engine.retry_failed(ctx, rid)


async def test_enqueue_failure_fails_node(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "enq", nodes("a", "b"), edges(("a", "b")))
    rid = await service.start_run(ctx, did)
    jobs.enqueue_run = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("job disabled"))  # type: ignore[method-assign]
    await engine.tick(ctx)
    await engine.tick(ctx)
    assert await states(ctx, rid) == {"a": "failed", "b": "upstream_failed"}
    assert await run_state(ctx, rid) == "failed"
    assert_run_finished_once(ctx.bus, rid)


async def test_params_passed_to_jobs(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "par", nodes("a", a={"params": {"y": 2}}), [])
    await service.start_run(ctx, did, params={"x": 1})
    await engine.tick(ctx)
    assert jobs.enqueued[0]["params"] == {"x": 1, "y": 2}


async def test_two_concurrent_runs_independent(ctx: Any, jobs: FakeJobs) -> None:
    did = await mk(ctx, "two", nodes("a"), [])
    r1 = await service.start_run(ctx, did)
    r2 = await service.start_run(ctx, did)
    await engine.tick(ctx)
    assert len(jobs.active()) == 2
    jobs.finish("a")
    jobs.finish("a")
    await engine.tick(ctx)
    assert_run_finished_once(ctx.bus, r1)
    assert_run_finished_once(ctx.bus, r2)


async def test_failed_run_outputs_are_what_it_did_not_refresh(ctx: Any, jobs: FakeJobs) -> None:
    """run.finished of a failed run names the outputs of its failed / blocked nodes (from their last successful
    run), not the tables its healthy nodes wrote, so run_failed incidents land on what actually went stale."""
    did = await mk(ctx, "outs", nodes("a", "b", "c"), DIAMOND)
    ok = await service.start_run(ctx, did, "manual", {}, "alice")
    await engine.tick(ctx)
    jobs.finish("a", outputs=["iceberg.s.ta"])
    jobs.finish("b", outputs=["iceberg.s.tb"])
    await engine.tick(ctx)
    jobs.finish("c", outputs=["iceberg.s.tc"])
    await engine.tick(ctx)
    assert assert_run_finished_once(ctx.bus, ok)["outputs"] == ["iceberg.s.ta", "iceberg.s.tb", "iceberg.s.tc"]
    bad = await service.start_run(ctx, did, "manual", {}, "alice")
    await engine.tick(ctx)
    jobs.finish("a", outputs=["iceberg.s.ta"])
    jobs.finish("b", "failed", error="boom")
    await engine.tick(ctx)
    done = assert_run_finished_once(ctx.bus, bad)
    assert done["state"] == "failed" and done["outputs"] == ["iceberg.s.tb", "iceberg.s.tc"]


async def test_successful_retry_resolves_run_failed_incidents(ctx: Any, jobs: FakeJobs) -> None:
    """retry_failed publishes no second run.finished, so the engine resolves the run's incidents itself."""
    resolved: list[dict[str, Any]] = []

    class Incidents:
        async def resolve(self, **kw: Any) -> list[Any]:
            resolved.append(kw)
            return []

    ctx.registry.register("service", "incidents", Incidents())
    did = await mk(ctx, "rr", nodes("a"), [])
    rid = await service.start_run(ctx, did, "manual", {}, "alice")
    await engine.tick(ctx)
    jobs.finish("a", "failed", error="boom")
    await engine.tick(ctx)
    assert resolved == []
    await engine.retry_failed(ctx, rid)
    await engine.tick(ctx)
    jobs.finish("a")
    await engine.tick(ctx)
    assert await run_state(ctx, rid) == "succeeded"
    assert_run_finished_once(ctx.bus, rid)
    assert [(r["dedup_key"], r["prefix"]) for r in resolved] == [(f"dag:{did}:", True)]

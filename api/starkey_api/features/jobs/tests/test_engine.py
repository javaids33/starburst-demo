from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest

from starkey_api.core.trino import TrinoError
from starkey_api.features.jobs import engine, service
from starkey_api.testing.db import assert_run_finished_once
from starkey_api.testing.trino import FakeTrino

from .conftest import drain, sql_job

pytestmark = pytest.mark.pg_features("jobs")


async def _run(ctx: Any, spec: dict[str, Any], **kw: Any) -> tuple[str, dict[str, Any]]:
    jid = await service.create_job(ctx, spec)
    rid = await service.enqueue_run(ctx, jid, "manual", kw.get("params"), kw.get("run_as", "alice"))
    await drain(ctx)
    return rid, await service.get_run(ctx, rid)  # type: ignore[return-value]


async def test_two_statement_job_succeeds_with_query_ids_and_outputs(ctx: Any, trino: FakeTrino) -> None:
    trino.when(r"CREATE TABLE", update_type="CREATE TABLE AS SELECT", columns=["rows"], rows=[[3]], query_id="q1")
    trino.when(r"INSERT INTO", update_type="INSERT", columns=["rows"], rows=[[7]], query_id="q2")
    rid, run = await _run(
        ctx, sql_job("two", "CREATE TABLE t1 AS SELECT 1 x", "INSERT INTO other.s.t2 SELECT * FROM t1")
    )
    assert run["state"] == "succeeded" and run["attempt"] == 1
    assert [s["trino_query_id"] for s in run["statements"]] == ["q1", "q2"]
    assert [s["rows"] for s in run["statements"]] == [3, 7]
    assert run["outputs"] == ["iceberg.scratch_jobs.t1", "other.s.t2"]
    ev = assert_run_finished_once(ctx.bus, rid)
    assert ev["state"] == "succeeded" and ev["target_type"] == "job" and ev["target_name"] == "two"
    assert ev["outputs"] == run["outputs"]
    call = trino.calls[0]
    assert call["source"] == "starkey-jobs" and call["user"] == "alice"
    assert f"run:{rid}" in call["tags"] and any(t.startswith("job:") for t in call["tags"])
    assert call["catalog"] == "iceberg" and call["schema"] == "scratch_jobs"


async def test_outputs_prefer_query_events(ctx: Any, trino: FakeTrino) -> None:
    await ctx.db.execute("INSERT INTO query_events (query_id, output_table) VALUES ('qe1', 'iceberg.zz.real_target')")
    trino.when(r"INSERT INTO", update_type="INSERT", rows=[[1]], query_id="qe1")
    _, run = await _run(ctx, sql_job("ev", "INSERT INTO t SELECT 1"))
    assert run["outputs"] == ["iceberg.zz.real_target"]


async def test_set_session_carries_over(ctx: Any, trino: FakeTrino) -> None:
    trino.when(r"SET SESSION", set_session={"query_max_run_time": "5m"})
    spec = sql_job(
        "sess", "SET SESSION query_max_run_time = '5m'", "SELECT 1", session={"join_distribution_type": "AUTOMATIC"}
    )
    _, run = await _run(ctx, spec)
    assert run["state"] == "succeeded"
    assert trino.calls[0]["session"] == {"join_distribution_type": "AUTOMATIC"}
    assert trino.calls[1]["session"] == {"join_distribution_type": "AUTOMATIC", "query_max_run_time": "5m"}


async def test_failure_retries_then_fails_and_skips_rest(ctx: Any, trino: FakeTrino) -> None:
    trino.when(r"BOOM", error=TrinoError("boom happened", "GENERIC_INTERNAL_ERROR"))
    rid, run = await _run(ctx, sql_job("fail", "SELECT 'ok'", "SELECT BOOM", "SELECT 3", retries=2))
    assert run["state"] == "failed" and run["attempt"] == 3
    assert "statement 2 failed: boom happened" in run["error"]
    assert [s["state"] for s in run["statements"]] == ["succeeded", "failed", "skipped"]
    assert sum("BOOM" in c["sql"] for c in trino.calls) == 3
    assert not any("SELECT 3" in c["sql"] for c in trino.calls)
    assert assert_run_finished_once(ctx.bus, rid)["state"] == "failed"


async def test_retry_can_succeed(ctx: Any, trino: FakeTrino) -> None:
    n = {"i": 0}
    orig = trino._match

    def flaky(sql: str) -> Any:
        res = orig(sql)
        if "FLAKY" in sql:
            n["i"] += 1
            if n["i"] == 1:
                res.error = TrinoError("first try fails")
        return res

    trino._match = flaky  # type: ignore[method-assign]
    rid, run = await _run(ctx, sql_job("flaky", "SELECT FLAKY", retries=1))
    assert run["state"] == "succeeded" and run["attempt"] == 2
    assert assert_run_finished_once(ctx.bus, rid)["state"] == "succeeded"


async def test_params_substituted_and_bad_param_rejected(ctx: Any, trino: FakeTrino) -> None:
    decl = {"t": {"type": "identifier", "default": "a"}, "v": 1}
    spec = sql_job("p", "SELECT * FROM ${t} WHERE c = ${v}", params=decl)
    _, run = await _run(ctx, spec, params={"t": "b", "v": "x'y"})
    assert trino.calls[0]["sql"] == "SELECT * FROM b WHERE c = 'x''y'"
    assert run["state"] == "succeeded"
    with pytest.raises(service.JobError):
        await service.enqueue_run(ctx, "p", "manual", {"t": "b; drop"}, "alice")


async def test_actions_dispatched(ctx: Any, trino: FakeTrino) -> None:
    seen: list[Any] = []

    async def act(c: Any, args: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
        seen.append((args, run["job_name"], run["run_as"]))
        return {"rows": 2, "outputs": ["iceberg.mv.x"]}

    ctx.registry.register("job_action", "t.act", act)
    spec = {"name": "act", "statements": [{"kind": "action", "action": "t.act", "args": {"mv_id": 5}}]}
    rid, run = await _run(ctx, spec)
    assert seen == [({"mv_id": 5}, "act", "alice")]
    assert run["state"] == "succeeded" and run["outputs"] == ["iceberg.mv.x"]
    assert run["statements"][0]["rows"] == 2
    assert_run_finished_once(ctx.bus, rid)


async def test_unknown_action_fails(ctx: Any) -> None:
    spec = {"name": "badact", "retries": 0, "statements": [{"kind": "action", "action": "nope"}]}
    rid, run = await _run(ctx, spec)
    assert run["state"] == "failed" and "unknown job action" in run["error"]
    assert_run_finished_once(ctx.bus, rid)


class BlockingTrino(FakeTrino):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()
        self.gate = asyncio.Event()

    async def start(self, sql: str, **kw: Any) -> Any:
        res = await super().start(sql, **kw)
        res.query_id = "blocked_q"
        self.started.set()
        await self.gate.wait()
        return res


async def test_cancel_running(ctx: Any) -> None:
    bt = BlockingTrino()
    ctx.trino = bt
    jid = await service.create_job(ctx, sql_job("cx", "SELECT slow", "SELECT never"))
    rid = await service.enqueue_run(ctx, jid, "manual", {}, "alice")
    tasks: set[asyncio.Task[Any]] = set()
    await engine.tick(ctx, tasks)
    await asyncio.wait_for(bt.started.wait(), 5)
    assert await engine.cancel_run(ctx, rid) == "cancelled"
    assert await engine.cancel_run(ctx, rid) is None  # already terminal
    bt.gate.set()
    await asyncio.gather(*tasks)
    run = await service.get_run(ctx, rid)
    assert run["state"] == "cancelled"
    assert not any("never" in c["sql"] for c in bt.calls)
    assert assert_run_finished_once(ctx.bus, rid)["state"] == "cancelled"
    assert not engine._ACTIVE


async def test_cancel_queued(ctx: Any) -> None:
    jid = await service.create_job(ctx, sql_job("cq"))
    rid = await service.enqueue_run(ctx, jid, "manual", {}, "alice")
    assert await engine.cancel_run(ctx, rid) == "cancelled"
    await drain(ctx)
    assert (await service.get_run(ctx, rid))["state"] == "cancelled"
    assert_run_finished_once(ctx.bus, rid)


async def test_stale_running_run_is_requeued_with_fake_clock(ctx: Any, trino: FakeTrino) -> None:
    jid = await service.create_job(ctx, sql_job("stale"))
    rid = await service.enqueue_run(ctx, jid, "manual", {}, "alice")
    claimed = await engine.claim(ctx)
    assert str(claimed["id"]) == rid
    hb = await ctx.db.fetchval("SELECT heartbeat_at FROM jobs_runs WHERE id = %s", rid)
    # 1 minute later: still healthy
    assert await engine.requeue_stale(ctx, now=hb + timedelta(seconds=60)) == 0
    # 3 minutes later: stale
    assert await engine.requeue_stale(ctx, now=hb + timedelta(minutes=3)) == 1
    run = await service.get_run(ctx, rid)
    assert run["state"] == "queued"
    await drain(ctx)
    run = await service.get_run(ctx, rid)
    assert run["state"] == "succeeded"
    assert_run_finished_once(ctx.bus, rid)


async def test_two_claimers_never_get_same_run(ctx: Any) -> None:
    jid = await service.create_job(ctx, sql_job("race"))
    for _ in range(3):
        await service.enqueue_run(ctx, jid, "manual", {}, "alice")
    got = await asyncio.gather(*[engine.claim(ctx) for _ in range(6)])
    ids = [str(g["id"]) for g in got if g]
    assert len(ids) == 3 and len(set(ids)) == 3


async def test_disabled_job_schedule_target_cancels_once(ctx: Any) -> None:
    from starkey_api.features.jobs.registry_api import schedule_target

    jid = await service.create_job(ctx, sql_job("off", enabled=False))
    rid = await schedule_target(ctx, jid, {}, "cron")
    assert (await service.get_run(ctx, rid))["state"] == "cancelled"
    assert_run_finished_once(ctx.bus, rid)
    ok = await service.create_job(ctx, sql_job("on"))
    rid2 = await schedule_target(ctx, ok, {}, "cron")
    await drain(ctx)
    assert (await service.get_run(ctx, rid2))["state"] == "succeeded"

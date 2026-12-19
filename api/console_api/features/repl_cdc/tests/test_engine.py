from __future__ import annotations

import importlib
from typing import Any

import pytest

from console_api.features.repl_cdc import connect, engine, service, sqlgen
from console_api.testing.db import app_client, assert_run_finished_once
from console_api.testing.trino import FakeTrino

from .conftest import COLS, JOB, TOPIC, TOPIC_REF, FakeCatalogs, script

pytestmark = pytest.mark.pg_features("repl_cdc")


def _merges(t: FakeTrino) -> list[str]:
    return [c["sql"] for c in t.calls if c["sql"].startswith("MERGE")]


# ---------------------------------------------------------------- service


def test_normalize() -> None:
    d = service.normalize({**JOB, "target_fqn": "Iceberg.CDC.Orders", "pk_columns": "Order_Id"})
    assert d["target_fqn"] == "iceberg.cdc.orders" and d["pk_columns"] == ["order_id"]
    assert d["enabled"] and d["register_connector"]
    assert service.normalize({**JOB, "topic": None})["topic"] == "console.public.orders"
    for bad in ({"pk_columns": []}, {"target_fqn": "cdc.orders"}, {"topic": "Bad Topic"},
                {"target_fqn": None}, {"source_table": None},  # register_connector needs source_table
                {"connector_config": {"database.password": "x"}}, {"pk_columns": ["a;b"]}, {"name": " "}):
        with pytest.raises(service.SpecError):
            service.normalize({**JOB, **bad})
    ok = service.normalize({**JOB, "source_table": None, "register_connector": False})
    assert ok["source_table"] is None


async def test_update_resets_offsets_on_topic_change(ctx: Any) -> None:
    job = await service.create(ctx, JOB, "alice")
    await engine.commit_offsets(ctx, job["id"], {0: 5})
    same = await service.update(ctx, job["id"], {"enabled": False})
    assert same["offsets"] == {"0": 5}
    moved = await service.update(ctx, job["id"], {"topic": "shop.public.orders2"})
    assert moved["offsets"] == {}
    with pytest.raises(service.Conflict):
        await service.create(ctx, JOB)


# ---------------------------------------------------------------- batches


async def test_batch_merges_then_commits_offsets(ctx: Any, trino: FakeTrino, catalogs: FakeCatalogs,
                                                 fake_connect: Any, cfg: Any) -> None:
    script(trino, topic_listed=False, probe=[[0, 9, 0, 10, "2026-12-18 10:00:00.000"]], merged=7)
    job = await service.create(ctx, JOB)
    res = await engine.poll_job(ctx, cfg, job["id"])
    assert res is not None and res["status"] == "succeeded", res
    assert res["rows_merged"] == 7 and res["messages"] == 10
    assert res["offsets_from"] == {"0": -1} and res["offsets_to"] == {"0": 9}
    # catalog registered through catalogs_admin with the topic listed
    assert catalogs.calls[0][0] == "create" and catalogs.calls[0][1] == "repl_cdc"
    assert catalogs.calls[0][2]["kafka.table-names"] == TOPIC
    assert catalogs.calls[0][2]["kafka.hide-internal-columns"] == "false"
    # Debezium connector registered via Connect REST
    name = connect.connector_name(job)
    assert name == f"console-cdc-{job['id']}-{int(job['created_at'].timestamp())}"
    assert name in fake_connect.connectors
    assert (await service.get(ctx, job["id"]))["connector_name"] == name
    # one MERGE over the closed window, then offsets
    merges = _merges(trino)
    assert len(merges) == 1 and TOPIC_REF in merges[0]
    assert "(_partition_id = 0 AND _partition_offset > -1 AND _partition_offset <= 9)" in merges[0]
    assert await service.get_offsets(ctx, job["id"]) == {0: 9}
    assert all(c["source"] == "console-repl_cdc" for c in trino.calls)
    assert f"job:{job['id']}" in trino.calls[-1]["tags"]
    ev = assert_run_finished_once(ctx.bus, res["run_id"])
    assert ev["target_type"] == "cdc" and ev["state"] == "succeeded" and ev["outputs"] == ["iceberg.cdc.orders"]
    row = (await service.list_runs(ctx, job["id"]))[0][0]
    assert row["status"] == "succeeded" and row["rows_merged"] == 7 and row["offsets_to"] == {"0": 9}

    # next poll starts after the committed offsets
    trino.calls.clear()
    script(trino, probe=[[0, 12, 10, 3, None]], merged=3)
    res2 = await engine.poll_job(ctx, cfg, job["id"])
    assert res2["status"] == "succeeded"
    probe_sql = next(c["sql"] for c in trino.calls if c["sql"].startswith("SELECT _partition_id"))
    assert "(_partition_id = 0 AND _partition_offset > 9)" in probe_sql
    assert "_partition_offset > 9 AND _partition_offset <= 12" in _merges(trino)[0]
    assert await service.get_offsets(ctx, job["id"]) == {0: 12}


async def test_merge_failure_keeps_offsets(ctx: Any, trino: FakeTrino, fake_connect: Any, cfg: Any) -> None:
    script(trino, probe=[[0, 9, 5, 5, None]], merge_error="boom")
    job = await service.create(ctx, JOB)
    await engine.commit_offsets(ctx, job["id"], {0: 4})
    res = await engine.poll_job(ctx, cfg, job["id"])
    assert res["status"] == "failed" and "boom" in res["error"]
    assert await service.get_offsets(ctx, job["id"]) == {0: 4}
    ev = assert_run_finished_once(ctx.bus, res["run_id"])
    assert ev["state"] == "failed"
    assert (await service.get(ctx, job["id"]))["last_error"] == "boom"


async def test_crash_after_commit_replays_same_window(ctx: Any, trino: FakeTrino, fake_connect: Any, cfg: Any,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """MERGE committed, offsets not stored (crash) -> the next batch re-reads from the same lower bound."""
    script(trino, probe=[[0, 9, 5, 5, None]])
    job = await service.create(ctx, JOB)
    await engine.commit_offsets(ctx, job["id"], {0: 4})

    async def crash(*a: Any, **k: Any) -> None:
        raise RuntimeError("process killed")

    real = engine.commit_offsets
    monkeypatch.setattr(engine, "commit_offsets", crash)
    first = await engine.poll_job(ctx, cfg, job["id"])
    assert first["status"] == "failed" and await service.get_offsets(ctx, job["id"]) == {0: 4}
    monkeypatch.setattr(engine, "commit_offsets", real)
    script(trino, probe=[[0, 11, 5, 7, None]])
    second = await engine.poll_job(ctx, cfg, job["id"])
    assert second["status"] == "succeeded"
    m1, m2 = _merges(trino)
    assert "_partition_offset > 4 AND _partition_offset <= 9" in m1
    assert "_partition_offset > 4 AND _partition_offset <= 11" in m2  # superset window: replay converges
    assert await service.get_offsets(ctx, job["id"]) == {0: 11}
    assert_run_finished_once(ctx.bus, first["run_id"])
    assert_run_finished_once(ctx.bus, second["run_id"])


async def test_idle_poll_is_not_a_run(ctx: Any, trino: FakeTrino, fake_connect: Any, cfg: Any) -> None:
    script(trino, probe=[])
    job = await service.create(ctx, JOB)
    assert (await engine.poll_job(ctx, cfg, job["id"])) == {"status": "idle", "warning": None}
    assert ctx.bus.published("run.finished") == [] and _merges(trino) == []


async def test_connect_down_is_a_warning_not_a_failure(ctx: Any, trino: FakeTrino, fake_connect: Any,
                                                       cfg: Any) -> None:
    fake_connect.down = True
    script(trino, probe=[[0, 1, 0, 2, None]])
    job = await service.create(ctx, JOB)
    res = await engine.poll_job(ctx, cfg, job["id"])
    assert res["status"] == "succeeded"
    assert "Kafka Connect unreachable" in (await service.get(ctx, job["id"]))["last_error"]
    assert job["id"] not in engine._setup_ok  # retried next tick


async def test_reuses_connector_that_already_feeds_topic(ctx: Any, trino: FakeTrino, fake_connect: Any,
                                                         cfg: Any) -> None:
    fake_connect.connectors["shop-pg-cdc"] = {"topic.prefix": "shop",
                                              "table.include.list": "public.customers,public.orders"}
    script(trino, probe=[])
    job = await service.create(ctx, JOB)
    await engine.poll_job(ctx, cfg, job["id"])
    assert set(fake_connect.connectors) == {"shop-pg-cdc"}
    assert (await service.get(ctx, job["id"]))["connector_name"] == "shop-pg-cdc"


async def test_setup_errors_record_and_back_off(ctx: Any, trino: FakeTrino, fake_connect: Any, cfg: Any) -> None:
    script(trino, topic_listed=False)
    ctx.registry.unregister("service", "catalogs_admin")
    job = await service.create(ctx, JOB)
    res = await engine.tick(ctx, cfg, job["id"])
    assert res["status"] == "error" and "catalogs_admin is not installed" in res["error"]
    assert ctx.bus.published("run.finished") == []
    assert not engine.due(job["id"])  # backed off
    engine.record_outcome(job["id"], {"status": "error"}, 10, now=0)
    assert engine._backoff[job["id"]][1] == 20  # second failure: 10 * 2
    engine.record_outcome(job["id"], {"status": "idle"}, 10)
    assert engine.due(job["id"])


async def test_catalog_update_adds_topic(ctx: Any, trino: FakeTrino, fake_connect: Any, cfg: Any) -> None:
    cats = FakeCatalogs({"repl_cdc": {"properties": {"kafka.nodes": "redpanda:9092",
                                                     "kafka.table-names": "other.public.t"}}})
    ctx.registry.unregister("service", "catalogs_admin")
    ctx.registry.register("service", "catalogs_admin", cats)
    script(trino, topic_listed=False, probe=[])
    job = await service.create(ctx, JOB)
    await engine.poll_job(ctx, cfg, job["id"])
    kind, name, props = cats.calls[0]
    assert kind == "update" and props["kafka.table-names"] == f"other.public.t,{TOPIC}"


async def test_target_created_from_source(ctx: Any, fake_connect: Any, cfg: Any) -> None:
    class T(FakeTrino):
        created = False

        async def execute(self, sql: str, **kw: Any) -> Any:
            if sql.startswith("CREATE TABLE"):
                T.created = True
                self.when(r"information_schema\.columns", ["column_name", "data_type"], COLS)
            return await super().execute(sql, **kw)

    t = script(T(), target_exists=False, probe=[])
    ctx.trino = t
    job = await service.create(ctx, JOB)
    res = await engine.poll_job(ctx, cfg, job["id"])
    assert res["status"] == "idle"
    sqls = [c["sql"] for c in t.calls]
    assert 'CREATE SCHEMA IF NOT EXISTS "iceberg"."cdc"' in sqls
    assert sqlgen.create_target_sql("iceberg.cdc.orders", "src_pg.public.orders") in sqls


async def test_lock_held_elsewhere_skips(ctx: Any, trino: FakeTrino, fake_connect: Any, cfg: Any) -> None:
    script(trino, probe=[[0, 1, 0, 2, None]])
    job = await service.create(ctx, JOB)
    async with engine.try_job_lock(ctx, job["id"]) as ok:
        assert ok
        assert await engine.poll_job(ctx, cfg, job["id"]) is None
    assert _merges(trino) == []


async def test_reconcile_orphans(ctx: Any) -> None:
    job = await service.create(ctx, JOB)
    rid = "00000000-0000-0000-0000-000000000001"
    await ctx.db.execute("INSERT INTO repl_cdc_runs (id, job_id, status) VALUES (%s, %s, 'running')", rid, job["id"])
    assert await engine.reconcile_orphans(ctx) == 1
    assert await engine.reconcile_orphans(ctx) == 0
    ev = assert_run_finished_once(ctx.bus, rid)
    assert ev["state"] == "failed" and ev["target_type"] == "cdc"


async def test_lag(ctx: Any, trino: FakeTrino, cfg: Any) -> None:
    job = await service.create(ctx, JOB)
    await engine.commit_offsets(ctx, job["id"], {0: 4, 1: 8})
    script(trino, probe=[[0, 9, 5, 5, "2026-12-18 10:00:00.000"]])
    lag = await engine.lag(ctx, cfg, await service.get(ctx, job["id"]))
    assert lag["pending_total"] == 5 and lag["lag_seconds"] > 0
    assert lag["partitions"][0] == {"partition": 0, "committed_offset": 4, "latest_offset": 9, "pending": 5,
                                    "oldest_pending_at": lag["partitions"][0]["oldest_pending_at"]}
    assert lag["partitions"][1]["pending"] == 0 and lag["partitions"][1]["latest_offset"] == 8


# ---------------------------------------------------------------- HTTP


async def test_http_crud_lag_and_admin(ctx: Any, trino: FakeTrino, fake_connect: Any,
                                       monkeypatch: pytest.MonkeyPatch) -> None:
    dropped: list[str] = []

    async def fake_drop(cfg: Any, slot: str, **kw: Any) -> bool:
        dropped.append(slot)
        return True

    monkeypatch.setattr(connect, "drop_slot", fake_drop)
    script(trino, probe=[])
    async with app_client(["repl_cdc"], ctx=ctx, user="alice", run_migrations=False) as c:
        r = await c.post("/api/v1/repl_cdc/jobs", json=JOB)
        assert r.status_code == 201, r.text
        jid = r.json()["id"]
        made = await service.get(ctx, jid)
        assert r.json()["offsets"] == {} and r.json()["created_by"] == "alice"
        assert (await c.post("/api/v1/repl_cdc/jobs", json=JOB)).status_code == 409
        assert (await c.post("/api/v1/repl_cdc/jobs/", json={**JOB, "name": "x", "pk_columns": []})
                ).status_code == 422
        for path in ("/api/v1/repl_cdc/jobs", "/api/v1/repl_cdc/jobs/"):
            lst = (await c.get(path)).json()
            assert lst["total"] == 1 and lst["items"][0]["name"] == "orders_cdc"
        assert (await c.post(f"/api/v1/repl_cdc/jobs/{jid}/poll")).json()["status"] == "idle"
        got = (await c.get(f"/api/v1/repl_cdc/jobs/{jid}")).json()
        assert got["connector"]["state"] == "RUNNING"
        assert "password" not in str(got).lower()
        lag = (await c.get(f"/api/v1/repl_cdc/jobs/{jid}/lag")).json()
        assert lag["pending_total"] == 0 and lag["topic"] == TOPIC
        assert (await c.patch(f"/api/v1/repl_cdc/jobs/{jid}", json={"enabled": False})).json()["enabled"] is False
        assert (await c.post(f"/api/v1/repl_cdc/jobs/{jid}/poll")).status_code == 409
        assert (await c.get(f"/api/v1/repl_cdc/jobs/{jid}/runs")).json() == {"items": [], "total": 0}
        assert (await c.post(f"/api/v1/repl_cdc/jobs/{jid}/reset-offsets")).status_code == 403
        assert (await c.delete(f"/api/v1/repl_cdc/jobs/{jid}")).status_code == 403
        assert (await c.get("/api/v1/repl_cdc/jobs/999")).status_code == 404
        hdr = {"X-Console-User": "admin"}
        assert (await c.post(f"/api/v1/repl_cdc/jobs/{jid}/reset-offsets", headers=hdr)).status_code == 200
        assert (await c.delete(f"/api/v1/repl_cdc/jobs/{jid}", headers=hdr)).status_code == 204
        router_mod = importlib.import_module("console_api.features.repl_cdc.router")
        for task in list(router_mod._tasks):
            await task
    assert dropped == [connect.slot_name(made)] and dropped[0].startswith(f"console_cdc_{jid}_")
    assert connect.connector_name(made) not in fake_connect.connectors and not fake_connect.connectors

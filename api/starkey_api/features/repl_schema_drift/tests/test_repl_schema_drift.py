from __future__ import annotations

from typing import Any

from starkey_api.features.repl_schema_drift import drift, service
from starkey_api.testing.db import FakeDb, app_client, make_ctx
from starkey_api.testing.trino import FakeTrino

JOB = {"id": 7, "name": "j", "source_catalog": "src_pg", "src_schema": "public", "src_table": "orders",
       "target_catalog": "iceberg", "target_schema": "scratch_x", "target_table": "orders", "paused_reason": None}
TGT = 'ALTER TABLE "iceberg"."scratch_x"."orders"'


class FakeJobs:
    def __init__(self) -> None:
        self.paused: list[tuple[Any, str]] = []

    async def get(self, job_id: Any) -> dict[str, Any]:
        return JOB

    async def pause(self, job_id: Any, reason: str) -> dict[str, Any]:
        self.paused.append((job_id, reason))
        return JOB


def P(a: str, d: str, t: str) -> dict[str, str]:
    return {"on_add": a, "on_drop": d, "on_type_change": t}


def setup(src: list[list[str]], tgt: list[list[str]],
          policy: dict[str, str] | None = None) -> tuple[Any, FakeTrino, FakeDb, FakeJobs]:
    t = FakeTrino()
    t.when(r"src_pg\".information_schema\.columns", ["column_name", "data_type"], src)
    t.when(r"iceberg\".information_schema\.columns", ["column_name", "data_type"], tgt)
    db = FakeDb()
    if policy:
        db.when(r"FROM repl_schema_drift_policies", [{"job_id": 7, **policy}])
    jobs = FakeJobs()
    ctx = make_ctx(db=db, trino=t, admins="admin")
    ctx.registry.register("service", "repl_jobs", jobs)
    return ctx, t, db, jobs


def ddl(t: FakeTrino) -> list[str]:
    return [c["sql"] for c in t.calls if c["sql"].startswith("ALTER")]


def events(db: FakeDb) -> list[tuple[str, tuple[Any, ...]]]:
    return db.calls(r"INSERT INTO repl_schema_drift_events")


BASE = [["id", "integer"], ["name", "varchar"]]


async def test_no_drift() -> None:
    ctx, t, db, jobs = setup(BASE, BASE)
    assert await service.check(ctx, 7) == {"status": "ok", "changes": []}
    assert not ddl(t) and not events(db)


async def test_added_column_is_added() -> None:
    ctx, t, db, jobs = setup(BASE + [["email", "varchar(50)"]], BASE)
    res = await service.check(ctx, 7)
    assert res["status"] == "evolved"
    assert ddl(t) == [f'{TGT} ADD COLUMN "email" varchar(50)']
    (_, args), = events(db)
    change = args[1].obj
    assert change["before"] == [{"column": "id", "type": "integer"}, {"column": "name", "type": "varchar"}]
    assert {"column": "email", "type": "varchar(50)"} in change["after"]
    assert change["diff"]["added"] == [{"column": "email", "type": "varchar(50)"}]
    assert args[2] == "evolved" and not jobs.paused


async def test_on_add_pause() -> None:
    ctx, t, db, jobs = setup(BASE + [["x", "bigint"]], BASE, P("pause", "keep", "pause"))
    assert (await service.check(ctx, 7))["status"] == "paused"
    assert not ddl(t) and jobs.paused[0][0] == 7


async def test_dropped_kept_and_deduped() -> None:
    ctx, t, db, jobs = setup([["id", "integer"]], BASE)
    res = await service.check(ctx, 7)
    assert res["status"] == "ok" and res["changes"][0]["action"] == "kept"
    assert len(events(db)) == 1 and not ddl(t) and not jobs.paused
    # same diff already logged -> no second event
    db.when(r"SELECT change FROM", [{"change": events(db)[0][1][1].obj}])
    await service.check(ctx, 7)
    assert len(events(db)) == 1


async def test_dropped_pause_policy() -> None:
    ctx, t, db, jobs = setup([["id", "integer"]], BASE, P("auto", "pause", "pause"))
    assert (await service.check(ctx, 7))["status"] == "paused"
    assert "dropped" in jobs.paused[0][1]


async def test_incompatible_type_change_pauses() -> None:
    ctx, t, db, jobs = setup([["id", "varchar"], ["name", "varchar"]], BASE,
                               P("auto", "keep", "widen"))
    res = await service.check(ctx, 7)
    assert res["status"] == "paused" and not ddl(t)
    assert jobs.paused and "id" in jobs.paused[0][1]
    (_, args), = events(db)
    assert args[2] == "paused" and args[1].obj["diff"]["type_changed"][0]["from"] == "integer"


async def test_default_policy_pauses_on_widening() -> None:
    ctx, t, db, jobs = setup([["id", "bigint"], ["name", "varchar"]], BASE)
    assert (await service.check(ctx, 7))["status"] == "paused"


async def test_widen_int_to_bigint() -> None:
    ctx, t, db, jobs = setup([["id", "bigint"], ["name", "varchar"]], BASE,
                               P("auto", "keep", "widen"))
    assert (await service.check(ctx, 7))["status"] == "evolved"
    assert ddl(t) == [f'{TGT} ALTER COLUMN "id" SET DATA TYPE bigint']


async def test_alter_failure_pauses() -> None:
    ctx, t, db, jobs = setup(BASE + [["e", "varchar"]], BASE)
    t.when(r"^ALTER TABLE", error="boom")
    res = await service.check(ctx, 7)
    assert res["status"] == "paused" and res["changes"][0]["action"] == "failed"
    assert "boom" in jobs.paused[0][1]


async def test_missing_target_is_ok() -> None:
    ctx, t, db, jobs = setup(BASE, [])
    assert (await service.check(ctx, 7))["status"] == "ok"


def test_type_rules() -> None:
    assert drift.can_widen("integer", "bigint")
    assert drift.can_widen("real", "double")
    assert drift.can_widen("varchar(10)", "varchar(20)") and drift.can_widen("varchar(10)", "varchar")
    assert drift.can_widen("decimal(10,2)", "decimal(12,2)")
    assert not drift.can_widen("decimal(10,2)", "decimal(12,3)")
    assert not drift.can_widen("bigint", "integer") and not drift.can_widen("integer", "varchar")
    assert drift.is_same("varchar(30)", "varchar")  # Iceberg strings are unbounded
    assert drift.is_same("timestamp(3) with time zone", "timestamp(6) with time zone")
    assert not drift.is_same("timestamp(3)", "timestamp(6) with time zone")


async def test_service_and_api() -> None:
    ctx, t, db, jobs = setup(BASE + [["e", "varchar"]], BASE)
    from starkey_api.features.repl_schema_drift import ReplSchemaDriftService
    assert (await ReplSchemaDriftService(ctx).check(7))["status"] == "evolved"
    db.when(r"FROM repl_schema_drift_events", [{"id": 1, "job_id": 7, "change": {}, "action_taken": "evolved"}])
    async with app_client(["repl_jobs", "repl_schema_drift"], ctx=ctx, user="admin", run_migrations=False) as c:
        ctx.registry.register("service", "repl_jobs", jobs)
        r = await c.get("/api/v1/repl_schema_drift/events?job_id=7")
        assert r.status_code == 200 and r.json()["items"][0]["action_taken"] == "evolved"
        r = await c.put("/api/v1/repl_schema_drift/policies/7", json={"on_add": "nope"})
        assert r.status_code == 422
        r = await c.put("/api/v1/repl_schema_drift/policies/7", json={"on_type_change": "widen"})
        assert r.status_code == 200
        assert db.calls(r"INSERT INTO repl_schema_drift_policies")[0][1] == (7, "auto", "keep", "widen")
        assert (await c.get("/api/v1/repl_schema_drift/policies/7")).status_code == 200
        r = await c.post("/api/v1/repl_schema_drift/check", json={"job_id": 7})
        assert r.status_code == 200 and r.json()["status"] in ("ok", "evolved")


async def test_put_policy_requires_admin() -> None:
    ctx, *_ = setup(BASE, BASE)
    async with app_client(["repl_jobs", "repl_schema_drift"], ctx=ctx, user="bob", run_migrations=False) as c:
        assert (await c.put("/api/v1/repl_schema_drift/policies/7", json={})).status_code == 403

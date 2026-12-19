# ruff: noqa: E501
"""Release lifecycle on real Postgres with a scripted Trino and stub registry services."""

import re
from datetime import UTC, datetime, timedelta

import pytest

from console_api.core.trino import QueryResult, TrinoError
from console_api.features.releases import ddl, planner
from console_api.features.releases.service import ReleaseError, ReleaseService, StateError, schedule_target
from console_api.testing.db import assert_run_finished_once, make_ctx

pytestmark = pytest.mark.pg_features("releases")


class ScriptedTrino:
    """Answers metadata queries for one table iceberg.sales.orders; records everything else."""

    def __init__(self, fail_on: str | None = None):
        self.executed: list[str] = []
        self.fail_on = fail_on
        self.rules = [
            (r"information_schema\.schemata", [["sales"]]),
            (r"\$snapshots", [[777]]),
            (r"information_schema\.tables WHERE table_schema = 'sales' AND table_name = 'orders'", [["BASE TABLE"]]),
            (r"information_schema\.tables WHERE table_schema = 'sales' AND table_name = 'v_orders'", [["VIEW"]]),
            (r"information_schema\.tables", [["sales", "orders", "BASE TABLE"], ["sales", "v_orders", "VIEW"]]),
            (r"columns WHERE table_schema = ", [["id", "bigint"], ["amount", "double"]]),
            (r"information_schema\.columns", [["sales", "orders", "id", "bigint"], ["sales", "orders", "amount", "double"]]),
            (r"views WHERE table_schema = ", [["SELECT id FROM iceberg.sales.orders"]]),
            (r"information_schema\.views", [["sales", "v_orders", "SELECT id FROM iceberg.sales.orders"]]),
            (r"materialized_views", []),
        ]

    async def execute(self, sql, **kw):
        for rx, rows in self.rules:
            if re.search(rx, sql):
                return QueryResult(state="FINISHED", rows=rows, query_id="q-meta")
        self.executed.append(sql)
        if self.fail_on and self.fail_on in sql:
            return QueryResult(state="FAILED", error=TrinoError("boom", "X", "USER_ERROR"), query_id="q-bad")
        return QueryResult(state="FINISHED", query_id=f"q{len(self.executed)}")


class Recorder:
    def __init__(self):
        self.sent: list[dict] = []
        self.calls: list[tuple] = []

    async def send(self, **kw):
        self.sent.append(kw)
        return [1]

    async def upsert_for_target(self, target_type, target_id, cron, **opts):
        self.calls.append(("upsert", target_type, target_id, cron, opts))
        return {"id": "sched-1"}

    async def pause_for_target(self, *a, **k):
        self.calls.append(("pause", *a))
        return 1

    async def delete_for_target(self, *a, **k):
        self.calls.append(("delete", *a))
        return 1


def build(pg_db, trino=None):
    ctx = make_ctx(db=pg_db, trino=trino or ScriptedTrino(), admins="root")
    rec = Recorder()
    ctx.registry.register("service", "notify", rec)
    ctx.registry.register("service", "schedules", rec)
    svc = ReleaseService(ctx)
    ctx.registry.register("service", "releases", svc)
    return ctx, svc, rec


DDL = {
    "statements": [
        "ALTER TABLE iceberg.sales.orders ADD COLUMN region varchar",
        "CREATE OR REPLACE VIEW iceberg.sales.v_orders AS SELECT id, amount FROM iceberg.sales.orders",
        "INSERT INTO iceberg.sales.orders VALUES (1, 2.0, 'eu')",
    ]
}


async def make(svc, **over):
    data = {"name": "r1", "source_kind": "ddl", "source": DDL, "catalog": "iceberg", **over}
    return await svc.create("alice", data)


async def test_lifecycle_plan_schedule_apply_rollback(pg_db):
    ctx, svc, rec = build(pg_db)
    rel = await make(svc)
    assert rel["state"] == "draft"
    planned = await svc.plan(rel["id"], "alice")
    assert planned["state"] == "planned"
    assert [s["kind"] for s in planned["steps"]] == ["add_column", "replace_view", "insert"]
    assert planned["summary"]["errors"] == 0 and planned["summary"]["validator"] == "skipped"
    assert planned["risk"] in ("medium", "high")
    assert planned["steps"][0]["before_text"] == "id bigint\namount double"

    with pytest.raises(StateError):  # cannot schedule before approval
        await svc.schedule(rel["id"], "root", datetime.now(UTC) + timedelta(hours=1))
    await svc.approve(rel["id"], "root")
    with pytest.raises(ReleaseError):
        await svc.schedule(rel["id"], "root", datetime.now(UTC) - timedelta(hours=1))
    when = (datetime.now(UTC) + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
    sched = await svc.schedule(rel["id"], "root", when)
    assert sched["state"] == "scheduled" and sched["schedule_id"] == "sched-1"
    up = next(c for c in rec.calls if c[0] == "upsert")
    assert up[1:4] == ("release", str(rel["id"]), f"0 6 {when.day} {when.month} *")
    assert up[4]["name"] == f"release:{rel['id']}:r1"
    assert up[4]["timezone"] == "UTC" and up[4]["misfire_policy"] == "run_once"
    assert rec.sent[-1]["kind"] == "release.scheduled" and "alice" in rec.sent[-1]["recipients"]

    # the schedule fires: the registered schedule_target claims and applies
    run_id = await schedule_target(ctx, str(rel["id"]), {}, "manual")
    for _ in range(100):
        cur = await svc.row(rel["id"])
        if cur["state"] != "applying":
            break
        import asyncio

        await asyncio.sleep(0.05)
    assert cur["state"] == "applied", cur["error"]
    ev = assert_run_finished_once(ctx.bus, run_id)
    assert ev["target_type"] == "release" and ev["state"] == "succeeded"
    assert ("pause", "release", str(rel["id"])) in [c[:3] for c in rec.calls if c[0] == "pause"]
    assert rec.sent[-1]["kind"] == "release.applied"

    full = await svc.get(rel["id"])
    assert [s["status"] for s in full["steps"]] == ["ok", "ok", "ok"]
    info = [s["rollback_info"] for s in full["steps"]]
    assert info[0]["rollback_sql"] == ['ALTER TABLE "iceberg"."sales"."orders" DROP COLUMN "region"']
    assert info[1]["rollback_sql"][0].startswith('CREATE OR REPLACE VIEW "iceberg"."sales"."v_orders" AS')
    assert info[2]["rollback_sql"] == ['ALTER TABLE "iceberg"."sales"."orders" EXECUTE rollback_to_snapshot(777)']
    assert info[2]["snapshot_id"] == 777
    assert [e["event"] for e in full["events"]][:3] == ["created", "planned", "approved"]

    with pytest.raises(StateError):
        await svc.start_apply(rel["id"], "root")  # already applied
    ctx.trino.executed.clear()
    await svc.start_rollback(rel["id"], "root", wait=True)
    assert (await svc.row(rel["id"]))["state"] == "rolled_back"
    assert ctx.trino.executed[0].endswith("rollback_to_snapshot(777)")  # reverse order
    assert ctx.trino.executed[-1].endswith('DROP COLUMN "region"')
    assert rec.sent[-1]["kind"] == "release.rolled_back"
    assert {s["status"] for s in (await svc.get(rel["id"]))["steps"]} == {"rolled_back"}


async def test_failed_step_stops_and_can_retry(pg_db):
    trino = ScriptedTrino(fail_on="CREATE OR REPLACE VIEW")
    ctx, svc, rec = build(pg_db, trino)
    rel = await make(svc)
    await svc.plan(rel["id"], "alice")
    await svc.approve(rel["id"], "root")
    run_id = await svc.start_apply(rel["id"], "root", wait=True)
    cur = await svc.get(rel["id"])
    assert cur["state"] == "failed" and "step 2 failed: boom" in cur["error"]
    assert [s["status"] for s in cur["steps"]] == ["ok", "failed", "skipped"]
    assert assert_run_finished_once(ctx.bus, run_id)["state"] == "failed"
    assert rec.sent[-1]["kind"] == "release.failed" and rec.sent[-1]["severity"] == "warning"
    # rollback restores only what was applied
    trino.executed.clear()
    await svc.start_rollback(rel["id"], "root", wait=True)
    assert trino.executed == ['ALTER TABLE "iceberg"."sales"."orders" DROP COLUMN "region"']
    assert (await svc.row(rel["id"]))["state"] == "rolled_back"


async def test_retry_after_failure_resumes_after_ok_steps(pg_db):
    trino = ScriptedTrino(fail_on="INSERT INTO")
    ctx, svc, _ = build(pg_db, trino)
    rel = await make(svc)
    await svc.plan(rel["id"], "alice")
    await svc.approve(rel["id"], "root")
    await svc.start_apply(rel["id"], "root", wait=True)
    assert (await svc.row(rel["id"]))["state"] == "failed"
    trino.fail_on = None
    trino.executed.clear()
    await svc.start_apply(rel["id"], "root", wait=True)
    assert (await svc.row(rel["id"]))["state"] == "applied"
    assert len(trino.executed) == 1 and trino.executed[0].startswith("INSERT INTO")  # ok steps not repeated


async def test_plan_errors_block_approval_and_edit_resets(pg_db):
    ctx, svc, _ = build(pg_db)
    rel = await make(svc, source={"statements": ["ALTER TABLE iceberg.sales.missing ADD COLUMN x int"]})
    planned = await svc.plan(rel["id"], "alice")
    assert planned["summary"]["errors"] == 1
    with pytest.raises(StateError, match="validation errors"):
        await svc.approve(rel["id"], "root")
    edited = await svc.update(rel["id"], "alice", {"source": DDL})
    assert edited["state"] == "draft"
    assert (await svc.get(rel["id"]))["steps"] == []
    with pytest.raises(StateError):
        await svc.start_apply(rel["id"], "root")  # draft cannot be applied


async def test_catalog_json_source_diffs_against_live(pg_db):
    ctx, svc, _ = build(pg_db)
    doc = {"catalog": "iceberg", "schemas": {"sales": {"tables": {"orders": {"columns": [
        {"name": "id", "type": "bigint"}, {"name": "amount", "type": "double"}, {"name": "region", "type": "varchar"}]}}}}}
    rel = await svc.create("alice", {"name": "from json", "source_kind": "catalog_json", "source": {"catalog": doc}})
    planned = await svc.plan(rel["id"], "alice")
    assert [s["sql"] for s in planned["steps"]] == ['ALTER TABLE "iceberg"."sales"."orders" ADD COLUMN "region" varchar']
    assert planned["risk"] == "low"
    # nothing to change -> an empty plan is a planning error, not a release
    same = {"catalog": "iceberg", "schemas": {"sales": {"tables": {"orders": {"columns": [
        {"name": "id", "type": "bigint"}, {"name": "amount", "type": "double"}]}}}}}
    rel2 = await svc.create("alice", {"name": "noop", "source_kind": "catalog_json", "source": {"catalog": same}})
    plan2 = await svc.plan(rel2["id"], "alice")
    assert plan2["summary"]["steps"] == 0


async def test_worker_applies_overdue_scheduled_when_no_schedules_service(pg_db):
    from console_api.features.releases import worker

    ctx = make_ctx(db=pg_db, trino=ScriptedTrino(), admins="root")
    svc = ReleaseService(ctx)
    ctx.registry.register("service", "releases", svc)
    rel = await make(svc)
    await svc.plan(rel["id"], "alice")
    await svc.approve(rel["id"], "root")
    await svc.schedule(rel["id"], "root", datetime.now(UTC) + timedelta(seconds=30))
    await pg_db.execute("UPDATE releases_releases SET window_start = now() - interval '1 minute' WHERE id = %s", rel["id"])
    await worker.tick(ctx)
    import asyncio

    for _ in range(100):
        if (await svc.row(rel["id"]))["state"] != "applying":
            break
        await asyncio.sleep(0.05)
    assert (await svc.row(rel["id"]))["state"] == "applied"


def test_planner_rejects_unknown_source(monkeypatch):
    from console_api.features.releases import versions

    def gone():
        raise versions.VersionsUnavailable("catalog_as_code is not installed: upload the catalog JSON")

    monkeypatch.setattr(versions, "_service_module", gone)
    import asyncio

    async def go():
        ctx = make_ctx()
        with pytest.raises(planner.PlanError):
            await planner.resolve_statements(ctx, {"source_kind": "diff", "source": {"from": "live", "to": "live"}}, None)
        with pytest.raises(planner.PlanError, match="catalog_as_code"):
            await planner.resolve_statements(
                ctx, {"source_kind": "diff", "source": {"from": {"version": 1}, "to": "live"}}, None
            )
        with pytest.raises(planner.PlanError):
            await planner.resolve_statements(ctx, {"source_kind": "ddl", "source": {"statements": []}}, None)

    asyncio.run(go())
    assert ddl.classify("SELECT 1").kind == "other"


async def test_create_planned_contract_for_dataset_heat(pg_db):
    _, svc, _ = build(pg_db)
    rel = await svc.create_planned(
        title="Drop dead tables", description="cleanup", planned_for="2030-01-01", created_by="alice",
        items=[{"type": "drop_table", "fqn": "iceberg.sales.old", "sql": "DROP TABLE iceberg.sales.old"},
               {"type": "drop_mv", "fqn": "iceberg.sales.mv_old", "sql": None}],
    )
    assert rel["state"] == "draft" and rel["source"]["statements"] == ["DROP TABLE iceberg.sales.old"]
    assert "mv_old" in rel["description"]
    with pytest.raises(ReleaseError):
        await svc.create_planned(title="x", items=[{"type": "drop_mv", "fqn": "a.b.c", "sql": None}])

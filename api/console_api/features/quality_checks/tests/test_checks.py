from __future__ import annotations

import asyncio
from typing import Any

import pytest

from console_api.features.quality_checks import QualityChecksService, engine, service
from console_api.features.quality_checks.bundle import QualityChecksBundleProvider
from console_api.testing.db import app_client, assert_run_finished_once

pytestmark = pytest.mark.pg_features("quality_checks")

FQN = "iceberg.demo.t"


def _client(ctx: Any, user: str = "admin") -> Any:
    return app_client(["quality_checks"], ctx=ctx, user=user, run_migrations=False)


async def _make(ctx: Any, name: str = "c1", kind: str = "row_count_min", **kw: Any) -> dict[str, Any]:
    params = kw.pop("params", {"min": 1})
    return await service.create(ctx, {"fqn": FQN, "name": name, "kind": kind, "params": params, **kw})


async def test_crud_and_validation(ctx: Any) -> None:
    async with _client(ctx) as c:
        body = {"fqn": "Iceberg.Demo.T", "name": "rows", "kind": "row_count_min", "params": {"min": 1},
                "cron": "*/5 * * * *"}
        r = await c.post("/api/v1/quality_checks/checks", json=body)
        assert r.status_code == 201, r.text
        chk = r.json()
        assert chk["fqn"] == FQN and chk["cron"] == "*/5 * * * *" and chk["source_fingerprint"]
        assert ctx.registry.service("schedules").upserts[0][:3] == ("check", str(chk["id"]), "*/5 * * * *")
        assert (await c.post("/api/v1/quality_checks/checks", json=body)).status_code == 409
        bad = {**body, "name": "x", "kind": "unique", "params": {}}
        assert (await c.post("/api/v1/quality_checks/checks", json=bad)).status_code == 422
        bad_cron = {**body, "name": "y", "cron": "bad"}
        assert (await c.post("/api/v1/quality_checks/checks", json=bad_cron)).status_code == 422
        lst = (await c.get("/api/v1/quality_checks/checks", params={"fqn": FQN})).json()
        assert lst["total"] == 1 and lst["items"][0]["last_status"] is None
        r = await c.put(f"/api/v1/quality_checks/checks/{chk['id']}", json={"params": {"min": 5}, "enabled": False})
        assert r.status_code == 200 and r.json()["params"] == {"min": 5} and not r.json()["enabled"]
        assert ctx.registry.service("schedules").paused == [chk["id"]]
        assert (await c.get("/api/v1/quality_checks/checks/999")).status_code == 404
        assert (await c.delete(f"/api/v1/quality_checks/checks/{chk['id']}")).status_code == 200
        assert (await c.get(f"/api/v1/quality_checks/checks/{chk['id']}")).status_code == 404
        # the schedule is removed (not merely paused) so its unique name can be reused
        assert ctx.registry.service("schedules").deleted == [chk["id"]]


async def test_admin_guards(ctx: Any) -> None:
    async with _client(ctx, user="bob") as c:
        raw = {"fqn": FQN, "name": "r", "kind": "custom_sql", "sql": "SELECT 1"}
        assert (await c.post("/api/v1/quality_checks/checks", json=raw)).status_code == 403
        tmpl = {"fqn": FQN, "name": "t", "kind": "non_empty"}
        r = await c.post("/api/v1/quality_checks/checks", json=tmpl)
        assert r.status_code == 201
        assert (await c.delete(f"/api/v1/quality_checks/checks/{r.json()['id']}")).status_code == 403


async def test_pass_and_fail_opens_incident(ctx: Any, trino: Any) -> None:
    trino.when(r"count\(\*\)", ["c"], [[7]])
    ok = await _make(ctx, "ok", params={"min": 1})
    big = await _make(ctx, "big", params={"min": 1e6})
    async with _client(ctx) as c:
        r = (await c.post(f"/api/v1/quality_checks/checks/{ok['id']}/run")).json()
        assert r["status"] == "pass" and float(r["observed_value"]) == 7
        assert_run_finished_once(ctx.bus, r["run_id"])
        assert ctx.bus.published("run.finished")[0]["state"] == "succeeded"
        assert ctx.registry.service("incidents").opened == []

        r = (await c.post(f"/api/v1/quality_checks/checks/{big['id']}/run")).json()
        assert r["status"] == "fail"
        fin = assert_run_finished_once(ctx.bus, r["run_id"])
        assert fin["state"] == "failed" and fin["target_type"] == "check" and fin["outputs"] == []
        inc = ctx.registry.service("incidents").opened
        assert len(inc) == 1 and inc[0]["kind"] == "quality_fail" and inc[0]["dedup_key"] == f"check:{big['id']}"
        assert inc[0]["fqn"] == FQN

        runs = (await c.get(f"/api/v1/quality_checks/checks/{big['id']}/runs")).json()
        assert runs["total"] == 1 and runs["items"][0]["status"] == "fail"
        s = (await c.get("/api/v1/quality_checks/summary", params={"fqn": FQN})).json()["items"][0]
        assert s["checks"] == 2 and s["failing"] == 1 and s["last_status"] == "fail"
        assert float(s["pass_rate_30d"]) == 50.0

    # source and tags
    call = trino.calls[0]
    assert call["source"] == "console-quality_checks"
    assert f"check:{ok['id']}" in call["tags"] and "feature:quality_checks" in call["tags"]
    assert any(t.startswith("run:") for t in call["tags"])


async def test_pass_resolves_incident(ctx: Any, trino: Any) -> None:
    chk = await _make(ctx, "flip", params={"min": 5})
    trino.when(r"count\(\*\)", ["c"], [[1]])
    assert (await engine.run_check(ctx, chk))["status"] == "fail"
    trino.when(r"count\(\*\)", ["c"], [[9]])
    assert (await engine.run_check(ctx, chk))["status"] == "pass"
    assert ctx.registry.service("incidents").resolved == [
        {"dedup_key": f"check:{chk['id']}", "resolution": "check passed"}]


async def test_custom_sql_and_sql_error(ctx: Any, trino: Any) -> None:
    zero = await _make(ctx, "zero", "custom_sql", params={}, sql="SELECT id FROM iceberg.demo.t WHERE id < 0")
    trino.when(r"WHERE id < 0", ["id"], [])
    assert (await engine.run_check(ctx, zero))["status"] == "pass"
    cell = await _make(ctx, "cell", "custom_sql", params={}, sql="SELECT count(*) > 100 FROM iceberg.demo.t")
    trino.when(r"> 100", ["b"], [[False]])
    assert (await engine.run_check(ctx, cell))["status"] == "fail"
    trino.when(r"> 100", ["b"], [[True]])
    assert (await engine.run_check(ctx, cell))["status"] == "pass"
    broken = await _make(ctx, "broken", "custom_sql", params={}, sql="SELECT nope FROM iceberg.demo.t")
    trino.when(r"nope", error="Column 'nope' cannot be resolved")
    res = await engine.run_check(ctx, broken)
    assert res["status"] == "error" and "nope" in res["message"] and res["observed_value"] is None
    assert ctx.bus.published("run.finished")[-1]["state"] == "failed"

    class Boom:
        async def execute(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("trino down")

    ctx.trino = Boom()
    res = await engine.run_check(ctx, broken)
    assert res["status"] == "error" and "trino down" in res["message"]
    assert_run_finished_once(ctx.bus, str(res["run_id"]))


async def test_schedule_target(ctx: Any, trino: Any) -> None:
    trino.when(r"count\(\*\)", ["c"], [[3]])
    chk = await _make(ctx, "sched")
    run_id = await engine.schedule_target(ctx, str(chk["id"]), {}, "cron")
    await asyncio.gather(*list(engine._tasks))
    fin = assert_run_finished_once(ctx.bus, run_id)
    assert fin["state"] == "succeeded" and fin["trigger"] == "cron" and fin["target_id"] == chk["id"]
    rows = await ctx.db.fetch("SELECT status, trigger FROM quality_checks_runs WHERE run_id = %s", run_id)
    assert rows == [{"status": "pass", "trigger": "cron"}]
    with pytest.raises(LookupError):
        await engine.schedule_target(ctx, "999", {}, "cron")
    await service.update(ctx, chk["id"], {"enabled": False})
    rid = await engine.schedule_target(ctx, chk["id"], {}, "cron")
    assert assert_run_finished_once(ctx.bus, rid)["state"] == "cancelled"


async def _write_event(ctx: Any, qid: str, table: str, state: str = "FINISHED") -> None:
    await ctx.db.execute(
        "INSERT INTO query_events (query_id, state, output_table, completed_seq) "
        "VALUES (%s, %s, %s, nextval('query_events_completed_seq'))", qid, state, table)


async def test_trigger_on_write(ctx: Any, trino: Any) -> None:
    trino.when(r"count\(\*\)", ["c"], [[3]])
    on = await _make(ctx, "on_write", trigger_on_write=True)
    await _make(ctx, "manual_only")
    other = await service.create(ctx, {"fqn": "iceberg.demo.other", "name": "o", "kind": "non_empty",
                                       "trigger_on_write": True})
    await _write_event(ctx, "q1", FQN)
    await _write_event(ctx, "q2", FQN)  # same table twice in one batch -> one run
    await _write_event(ctx, "q3", "iceberg.demo.other", "FAILED")  # failed write: no trigger
    assert await engine.process_writes(ctx) == 3
    runs = await ctx.db.fetch("SELECT check_id, trigger FROM quality_checks_runs")
    assert runs == [{"check_id": on["id"], "trigger": "write"}]
    assert other["id"] not in {r["check_id"] for r in runs}
    assert await engine.process_writes(ctx) == 0  # watermark advanced
    await _write_event(ctx, "q4", FQN)
    await engine.process_writes(ctx)
    assert len(await ctx.db.fetch("SELECT 1 FROM quality_checks_runs")) == 2


async def test_service_create_and_bundle(ctx: Any) -> None:
    svc = QualityChecksService(ctx)
    row = await svc.create({"fqn": FQN, "name": "svc", "kind": "unique", "params": {"column": "id"},
                            "cron": "0 * * * *", "severity": "critical", "source_fingerprint": "fp1"})
    assert row["source_fingerprint"] == "fp1" and ctx.registry.service("schedules").upserts

    prov = QualityChecksBundleProvider()
    await _make(ctx, "raw", "custom_sql", params={}, sql="SELECT 1")
    files = await prov.export(ctx, None)
    assert [f.path for f in files] == ["quality_checks/iceberg.demo.t__raw.yaml",
                                       "quality_checks/iceberg.demo.t__svc.yaml"]
    assert b"cron" not in files[1].content and b"created_by" not in files[1].content
    payload = {f.path: f.content for f in files}
    assert {i.action for i in await prov.plan(ctx, payload)} == {"noop"}

    await ctx.db.execute("DELETE FROM quality_checks_checks")
    items = await prov.plan(ctx, payload)
    assert {i.action for i in items} == {"create"}
    for i in items:
        assert (await prov.apply(ctx, i)).status == "ok"
    assert {i.action for i in await prov.plan(ctx, payload)} == {"noop"}
    changed = {p: c.replace(b"critical", b"info") for p, c in payload.items()}
    items = await prov.plan(ctx, changed)
    assert sorted(i.action for i in items) == ["noop", "update"]
    upd = next(i for i in items if i.action == "update")
    assert (await prov.apply(ctx, upd)).status == "ok"
    assert (await service.find(ctx, FQN, "svc"))["severity"] == "info"
    blocked = await prov.plan(ctx, {"quality_checks/x.yaml": b"fqn: a.b.c\nname: n\nkind: unique\n"})
    assert blocked[0].action == "blocked"

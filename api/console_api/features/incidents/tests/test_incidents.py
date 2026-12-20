from typing import Any

import pytest

from console_api.core.event_mapping import map_event
from console_api.features.incidents import rules
from console_api.features.incidents.service import IncidentsService
from console_api.testing import FakeDb, app_client, make_ctx, make_trino_event
from console_api.testing.events import load_fixture

TABLE = "iceberg.scratch_incidents.t"


def ev(state: str, **kw: Any) -> dict[str, Any]:
    base = {
        "query_id": "q1", "state": state, "output_table": TABLE, "source": "console-test",
        "user_name": "alice", "error_type": None, "error_code": None, "failure_message": None,
    }
    base.update(kw)
    return base


def mapped(**kw: Any) -> dict[str, Any]:
    ctx = make_ctx()
    m = map_event(make_trino_event(**kw), ctx.settings, None)
    assert m is not None
    return m.row


# ---- fixtures: ad hoc errors are ignored (FakeDb: no insert is issued) ----

async def test_adhoc_user_error_ignored_by_source() -> None:
    db = FakeDb().when("FROM incidents_rules", [{"kind": "write_failed", "enabled": True, "params": {}}])
    ctx = make_ctx(db=db)
    out = await rules.handle_query_event(
        IncidentsService(ctx),
        ev("FAILED", source="trino-cli", error_type="USER_ERROR", failure_message="line 1:1: syntax error"),
    )
    assert out is None
    assert not db.calls(r"INSERT INTO incidents_incidents")


async def test_adhoc_user_error_ignored_by_classifier_view() -> None:
    db = (
        FakeDb()
        .when("FROM incidents_rules", [{"kind": "write_failed", "enabled": True, "params": {}}])
        .when("workload_classifier_v", [{"workload_type": "adhoc"}])
    )
    out = await rules.handle_query_event(
        IncidentsService(make_ctx(db=db)), ev("FAILED", source="odd-app", error_type="USER_ERROR")
    )
    assert out is None


async def test_non_write_event_ignored() -> None:
    db = FakeDb()
    assert await rules.handle_query_event(IncidentsService(make_ctx(db=db)), ev("FAILED", output_table=None)) is None
    assert not db.calls("INSERT")


def test_fixtures_carry_output_and_error_type() -> None:
    ctx = make_ctx()
    for name in ("completed_failed_analysis", "completed_failed_runtime"):
        m = map_event(load_fixture(name), ctx.settings, None)
        assert m is not None and m.row["state"] == "FAILED"
    row = mapped(
        sql=f"INSERT INTO {TABLE} VALUES (1)", query_type="INSERT", output=(TABLE, [("a", [])]),
        failure=("TABLE_NOT_FOUND", "USER_ERROR", "boom"),
    )
    assert row["output_table"] == TABLE and row["error_type"] == "USER_ERROR"


# ---- postgres-backed ----

pg = pytest.mark.pg_features("incidents")


@pg
async def test_write_failed_opens_once_then_resolves(pg_db: Any) -> None:
    ctx = make_ctx(db=pg_db)
    svc = IncidentsService(ctx)
    for state in ("runtime", "analysis"):
        err = "GENERIC_INTERNAL_ERROR" if state == "runtime" else "TABLE_NOT_FOUND"
        et = "INTERNAL_ERROR" if state == "runtime" else "USER_ERROR"
        assert await rules.handle_query_event(
            svc, ev("FAILED", source="console-incidents", error_code=err, error_type=et, failure_message="x")
        ) == "opened"
    rows = await pg_db.fetch("SELECT * FROM incidents_incidents")
    assert len(rows) == 1 and rows[0]["count"] == 2 and rows[0]["kind"] == "write_failed"
    assert rows[0]["dedup_key"] == f"write:{TABLE}"
    assert len(ctx.bus.published("incident.opened")) == 1  # no second bus event
    assert await rules.handle_query_event(svc, ev("FINISHED")) == "resolved"
    r = await pg_db.fetchrow("SELECT status, resolved_at FROM incidents_incidents")
    assert r["status"] == "resolved" and r["resolved_at"] is not None
    assert len(ctx.bus.published("incident.resolved")) == 1
    # a new failure after resolution opens a fresh incident
    await rules.handle_query_event(svc, ev("FAILED", error_type="INTERNAL_ERROR"))
    assert await pg_db.fetchval("SELECT count(*) FROM incidents_incidents") == 2
    assert len(ctx.bus.published("incident.opened")) == 2
    assert await pg_db.fetchval("SELECT count(*) FROM incidents_open") == 1


@pg
async def test_run_failed_per_output_and_resolves(pg_db: Any) -> None:
    ctx = make_ctx(db=pg_db)
    svc = IncidentsService(ctx)
    fail = {
        "target_type": "job", "target_id": 7, "target_name": "nightly", "run_id": 1, "state": "failed",
        "error": "boom", "outputs": ["a.b.c", "a.b.d"], "trigger": "manual",
    }
    await rules.handle_run_finished(svc, fail)
    await rules.handle_run_finished(svc, {**fail, "run_id": 2})
    rows = await pg_db.fetch("SELECT * FROM incidents_incidents ORDER BY fqn")
    assert [r["dedup_key"] for r in rows] == ["job:7:a.b.c", "job:7:a.b.d"]
    assert all(r["count"] == 2 and r["detail"]["run_id"] == 2 for r in rows)
    assert len(ctx.bus.published("incident.opened")) == 2
    await rules.handle_run_finished(svc, {**fail, "run_id": 3, "state": "succeeded"})
    assert await pg_db.fetchval("SELECT count(*) FROM incidents_open") == 0


@pg
async def test_run_failed_is_routed_to_the_targets_team(pg_db: Any) -> None:
    svc = IncidentsService(make_ctx(db=pg_db))
    await rules.handle_run_finished(svc, {
        "target_type": "dag", "target_id": 3, "target_name": "acme", "run_id": 1, "state": "failed",
        "outputs": ["iceberg.acme.t"], "owner": "eve.etl", "team": "data-eng",
    })
    await rules.handle_run_finished(svc, {
        "target_type": "job", "target_id": 4, "target_name": "j", "run_id": 2, "state": "failed", "outputs": [],
    })
    rows = {r["dedup_key"]: r["detail"] for r in await pg_db.fetch("SELECT dedup_key, detail FROM incidents_incidents")}
    assert rows["dag:3:iceberg.acme.t"]["team"] == "data-eng" and rows["dag:3:iceberg.acme.t"]["owner"] == "eve.etl"
    assert "team" not in rows["job:4:"] and "owner" not in rows["job:4:"]


@pg
async def test_run_failed_without_outputs_and_skips(pg_db: Any) -> None:
    svc = IncidentsService(make_ctx(db=pg_db))
    base = {"target_id": 1, "target_name": "x", "run_id": 1, "state": "failed", "outputs": []}
    await rules.handle_run_finished(svc, {**base, "target_type": "dag"})
    await rules.handle_run_finished(svc, {**base, "target_type": "check"})
    await rules.handle_run_finished(svc, {**base, "target_type": "mv"})
    rows = await pg_db.fetch("SELECT * FROM incidents_incidents")
    assert len(rows) == 1 and rows[0]["fqn"] is None and rows[0]["dedup_key"] == "dag:1:"


@pg
async def test_cluster_down_two_misses_and_autoresolve(pg_db: Any) -> None:
    ctx = make_ctx(db=pg_db)
    svc = IncidentsService(ctx)
    state = {"up": False}

    class Probe:
        async def rest_get(self, path: str, user: str | None = None) -> Any:
            if not state["up"]:
                raise ConnectionError("down")
            return {}

    ctx.trino = Probe()
    watch = rules.ClusterWatch(svc)
    assert await watch.check() is None  # first miss only
    assert await watch.check() == "down"
    assert await watch.check() == "down"
    assert await pg_db.fetchval("SELECT count FROM incidents_incidents") == 2
    state["up"] = True
    assert await watch.check() == "resolved"
    assert await pg_db.fetchval("SELECT count(*) FROM incidents_open") == 0


@pg
async def test_cluster_down_from_sample(pg_db: Any) -> None:
    ctx = make_ctx(db=pg_db)

    class Overview:
        def latest_sample(self) -> dict[str, Any]:
            return {"up": False}

    ctx.registry.register("service", "cluster_overview", Overview())
    watch = rules.ClusterWatch(IncidentsService(ctx))
    assert await watch.check() == "down"


@pg
async def test_api_flow(pg_db: Any) -> None:
    ctx = make_ctx(db=pg_db, admins="root")
    async with app_client(["incidents"], ctx=ctx, user="root") as c:
        r = await c.post("/api/v1/incidents/simulate", json={"kind": "anomaly", "fqn": "a.b.c"})
        assert r.status_code == 200, r.text
        iid = r.json()["id"]
        r = await c.get("/api/v1/incidents", params={"kind": "anomaly"})
        assert r.json()["total"] == 1
        assert (await c.get("/api/v1/incidents/")).status_code == 200
        r = await c.get(f"/api/v1/incidents/{iid}")
        assert r.json()["impact"] == []
        assert (await c.post(f"/api/v1/incidents/{iid}/ack")).json()["status"] == "ack"
        assert (await c.post(f"/api/v1/incidents/{iid}/resolve")).json()["status"] == "resolved"
        assert (await c.post(f"/api/v1/incidents/{iid}/resolve")).status_code == 404
        body = {"items": [{"kind": "write_failed", "enabled": False, "params": {}}]}
        r = await c.put("/api/v1/incidents/rules", json=body)
        assert any(i["kind"] == "write_failed" and not i["enabled"] for i in r.json()["items"])
    async with app_client(["incidents"], ctx=make_ctx(db=pg_db, admins="root"), user="bob") as c:
        assert (await c.post("/api/v1/incidents/simulate", json={"kind": "cost"})).status_code == 403
        assert (await c.get("/api/v1/incidents/rules")).status_code == 403


@pg
async def test_real_trino_fixtures_open_write_failed(pg_db: Any) -> None:
    """Payloads captured live from Trino 484: runtime and analysis failures of a write both open write_failed."""
    ctx = make_ctx(db=pg_db)
    svc = IncidentsService(ctx)
    for name in ("completed_failed_analysis", "completed_failed_runtime"):
        row = map_event(load_fixture(name), ctx.settings, None).row  # type: ignore[union-attr]
        if not row.get("output_table"):
            continue
        row = {**row, "source": "console-incidents"}
        assert await rules.handle_query_event(svc, row) == "opened"
    n = await pg_db.fetchval("SELECT count(*) FROM incidents_incidents")
    assert n == len({r["dedup_key"] for r in await pg_db.fetch("SELECT dedup_key FROM incidents_incidents")})


async def test_list_fqn_is_substring_and_sorted_by_severity() -> None:
    db = FakeDb().when(r"count\(\*\)", [{"count": 0}])
    async with app_client(["incidents"], ctx=make_ctx(db=db)) as c:
        r = await c.get("/api/v1/incidents", params={"fqn": "iceberg.acme", "q": "failed"})
        assert r.status_code == 200
    sql, args = db.calls("FROM incidents_incidents WHERE")[0]
    assert "position(lower(%s) in lower(coalesce(fqn" in sql
    assert "fqn = %s" not in sql
    assert "CASE severity WHEN 'critical'" in sql
    assert args[:3] == ("iceberg.acme", "failed", "failed")


async def test_get_incident_lists_related_by_run() -> None:
    row = {
        "id": 1, "fqn": "a.b.c", "kind": "run_failed", "severity": "warning", "title": "t",
        "detail": {"run_id": "r1", "error": "x" * 300}, "status": "open",
    }
    db = (
        FakeDb()
        .when("WHERE id = %s", [row])
        .when("detail->>'run_id'", [{"id": 2, "kind": "refresh_failed", "title": "u", "fqn": "a.b.d"}])
    )
    async with app_client(["incidents"], ctx=make_ctx(db=db)) as c:
        r = await c.get("/api/v1/incidents/1")
    body = r.json()
    assert [x["id"] for x in body["related"]] == [2]
    assert len(body["detail"]["error"]) == 300

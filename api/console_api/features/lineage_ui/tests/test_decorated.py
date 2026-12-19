# ruff: noqa: E501
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from console_api.testing import FakeDb, app_client

NOW = datetime.now(UTC)
GRAPH = {"root": "iceberg.demo.marts", "truncated": False,
         "nodes": [{"id": "iceberg.demo.stg", "kind": "table", "last_write_at": None},
                   {"id": "iceberg.demo.marts", "kind": "table", "last_write_at": None},
                   {"id": "iceberg.demo.kpi", "kind": "view", "last_write_at": None}],
         "edges": [{"src": "iceberg.demo.stg", "dst": "iceberg.demo.marts", "edge_type": "write", "run_count": 2,
                    "last_query_id": "q1", "stale": False},
                   {"src": "iceberg.demo.marts", "dst": "iceberg.demo.kpi", "edge_type": "view", "run_count": 1,
                    "last_query_id": None, "stale": False}]}


class FakeLineage:
    async def graph(self, root, direction, depth, columns):
        self.args = (root, direction, depth, columns)
        return GRAPH


class FakeFresh:
    async def get(self, fqn):
        if fqn.endswith("kpi"):
            return None
        return {"last_data_change_at": NOW - timedelta(minutes=5)}


class FakeTags:
    async def effective_contacts(self, fqn):
        return {"owner": {"value": "alice"}, "team": {"value": "data"}}


async def test_decorated_enriches():
    db = (FakeDb()
          .when(r"FROM incidents_open", [{"id": 1, "fqn": "iceberg.demo.stg", "kind": "k", "severity": "critical",
                                          "title": "t", "status": "open", "opened_at": NOW}])
          .when(r"FROM jobs_runs_v", [{"fqn": "iceberg.demo.stg", "run_id": 7, "job_name": "j", "state": "failed",
                                       "finished_at": NOW, "started_at": NOW, "error": "boom"}]))
    async with app_client(["lineage", "lineage_ui"], db=db, user="bob", run_migrations=False) as c:
        lin = FakeLineage()
        for name, svc in (("lineage", lin), ("freshness", FakeFresh()), ("gov_tags", FakeTags())):
            c.ctx.registry.register("service", name, svc)
        r = await c.get("/api/v1/lineage_ui/decorated", params={"root": "Iceberg.Demo.Marts", "direction": "both"})
        assert r.status_code == 200, r.text
        assert lin.args == ("iceberg.demo.marts", "both", 3, False)
        n = {x["id"]: x for x in r.json()["nodes"]}
        assert n["iceberg.demo.stg"]["last_run_state"] == "failed"
        assert n["iceberg.demo.stg"]["open_incidents"][0]["severity"] == "critical"
        assert n["iceberg.demo.stg"]["owner"] == "alice" and n["iceberg.demo.stg"]["team"] == "data"
        assert n["iceberg.demo.kpi"]["last_refreshed_at"] is None
        assert n["iceberg.demo.marts"]["last_run_state"] is None and n["iceberg.demo.marts"]["health_score"] is None
        assert len(r.json()["edges"]) == 2
        assert (await c.get("/api/v1/lineage_ui/decorated/", params={"root": "iceberg.demo.marts"})).status_code == 200


async def test_missing_sources_are_null():
    async with app_client(["lineage", "lineage_ui"], db=FakeDb(), run_migrations=False) as c:
        c.ctx.registry.register("service", "lineage", FakeLineage())
        r = await c.get("/api/v1/lineage_ui/decorated", params={"root": "iceberg.demo.marts"})
        assert r.status_code == 200
        n = r.json()["nodes"][0]
        assert n["owner"] is None and n["last_refreshed_at"] is None and n["open_incidents"] == []


MV_GRAPH = {
    "root": "iceberg.acme.exec_kpi", "truncated": False,
    "nodes": [{"id": i, "kind": "table", "last_write_at": None} for i in (
        "iceberg.acme.exec_kpi", "iceberg.acme.exec_kpi__v1", "iceberg.acme.exec_kpi__v2",
        "iceberg.acme.customer_ltv", "iceberg.acme.customer_ltv__v2", "iceberg.acme.src.orders", "iceberg.acme.src__v9")],
    "edges": [
        {"src": "iceberg.acme.exec_kpi", "dst": "iceberg.acme.exec_kpi__v2", "edge_type": "view", "run_count": 0, "last_query_id": None, "stale": False},
        {"src": "iceberg.acme.customer_ltv__v1", "dst": "iceberg.acme.exec_kpi__v1", "edge_type": "write", "run_count": 1, "last_query_id": "a", "stale": False},
        {"src": "iceberg.acme.customer_ltv__v2", "dst": "iceberg.acme.exec_kpi__v2", "edge_type": "write", "run_count": 2, "last_query_id": "b", "stale": False},
    ],
}
DEFS = {f"iceberg.acme.{n}": {"owner": o, "team": "fin", "live_version": v}
        for n, o, v in (("exec_kpi", "gina.ledger", 2), ("customer_ltv", "gina.ledger", 2))}


def test_collapse_versions_folds_physical_into_mv():
    from console_api.features.lineage_ui.decorate import collapse_versions

    g = collapse_versions(MV_GRAPH, DEFS)
    ids = {n["id"] for n in g["nodes"]}
    assert ids == {"iceberg.acme.exec_kpi", "iceberg.acme.customer_ltv", "iceberg.acme.src.orders", "iceberg.acme.src__v9"}
    kpi = next(n for n in g["nodes"] if n["id"] == "iceberg.acme.exec_kpi")
    assert kpi["kind"] == "mv" and kpi["serving_version"] == 2 and kpi["versions_collapsed"] == 2
    assert [(e["src"], e["dst"], e["run_count"]) for e in g["edges"]] == [
        ("iceberg.acme.customer_ltv", "iceberg.acme.exec_kpi", 3)]


async def test_decorated_collapses_and_uses_mv_owner_and_refresh():
    db = (FakeDb()
          .when(r"FROM managed_mv_defs", [{"catalog": "iceberg", "schema_name": "acme", "name": "exec_kpi",
                                           "owner": "gina.ledger", "team": "fin", "live_version": 2}])
          .when(r"FROM managed_mv_refreshes_v", [{"target_fqn": "iceberg.acme.exec_kpi", "refresh_id": 5, "state": "failed",
                                                  "started_at": NOW, "finished_at": NOW, "error": "x"}])
          .when(r"FROM jobs_runs_v", [{"fqn": "iceberg.acme.exec_kpi", "run_id": 1, "job_name": "j", "state": "succeeded",
                                       "finished_at": NOW + timedelta(minutes=1), "started_at": NOW, "error": None}]))

    class Lin:
        async def graph(self, root, direction, depth, columns):
            return MV_GRAPH

    class Tags:
        async def effective_contacts(self, fqn):
            return {"owner": {"value": "fin.fox"}}

    async with app_client(["lineage", "lineage_ui"], db=db, run_migrations=False) as c:
        c.ctx.registry.register("service", "lineage", Lin())
        c.ctx.registry.register("service", "gov_tags", Tags())
        r = await c.get("/api/v1/lineage_ui/decorated", params={"root": "iceberg.acme.exec_kpi"})
        n = {x["id"]: x for x in r.json()["nodes"]}
        assert "iceberg.acme.exec_kpi__v1" not in n
        assert n["iceberg.acme.exec_kpi"]["owner"] == "gina.ledger"
        assert n["iceberg.acme.exec_kpi"]["last_run_state"] == "failed"
        raw = await c.get("/api/v1/lineage_ui/decorated", params={"root": "iceberg.acme.exec_kpi", "versions": "true"})
        assert "iceberg.acme.exec_kpi__v1" in {x["id"] for x in raw.json()["nodes"]}

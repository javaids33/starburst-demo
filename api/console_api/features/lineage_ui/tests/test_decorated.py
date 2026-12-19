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

from __future__ import annotations

import io
import json
import zipfile
from typing import Any

import pytest

from console_api.core.bundles import BundleFile, dump_json
from console_api.features.catalog_as_code import service
from console_api.testing.db import app_client, make_ctx
from console_api.testing.trino import FakeTrino

SHOW_T = (
    "CREATE TABLE iceberg.demo.t (\n   id bigint,\n   name varchar\n)\nCOMMENT 'Orders'\n"
    "WITH (\n   format = 'PARQUET',\n   location = 's3://w/demo/t-1',\n   partitioning = ARRAY['id']\n)"
)
SHOW_V = "CREATE VIEW iceberg.demo.v SECURITY DEFINER AS\nSELECT id FROM iceberg.demo.t"


class GovProvider:
    id = "gov_tags_export"
    order = 70

    def __init__(self) -> None:
        self.rows = [{"fqn": "iceberg.demo.t", "owner": "ann", "team": "fin", "tags": {"tier": "gold"}}]

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        return [BundleFile("gov_tags_export/tags.json", dump_json(self.rows))]


class MvProvider:
    id = "managed_mv"
    order = 45

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        doc = "fqn: iceberg.demo.mv\ndefinition_sql: SELECT 1\nrefresh_mode: replace\nteam: fin\n"
        return [BundleFile("managed_mv/iceberg.demo.mv.yaml", doc.encode())]


class FakeMvSvc:
    async def get(self, fqn: str) -> dict[str, Any]:
        return {"id": 7, "depends_on": ["iceberg.demo.t"]}

    async def managed_fqns(self) -> list[str]:
        return ["iceberg.demo.mv"]


class FakeSched:
    async def list_for_target(self, tt: str, tid: Any) -> list[dict[str, Any]]:
        return [{"name": "mv:x", "cron": "*/15 * * * *", "timezone": "UTC", "enabled": True}]


@pytest.fixture
def state() -> dict[str, Any]:
    return {"cols": [["t", "id", "bigint", "YES", None], ["t", "name", "varchar", "YES", "the name"]]}


@pytest.fixture
def ctx(state, tmp_path, monkeypatch):
    monkeypatch.setenv("CONSOLE_CATALOG_GIT_DIR", str(tmp_path / "git"))
    service._repos.clear()
    service._live_cache.clear()
    t = FakeTrino()
    t.when(r"^SHOW SCHEMAS", rows=[["information_schema"], ["demo"]])
    t.when(r"information_schema\.tables", rows=[["t", "BASE TABLE"], ["v", "VIEW"], ["mv", "VIEW"]])
    t.when(r"^SHOW CREATE TABLE .*\"t\"", rows=[[SHOW_T]])
    t.when(r"^SHOW CREATE VIEW .*\"v\"", rows=[[SHOW_V]])
    t.when(r"table_comments", rows=[["t", "Orders"]])
    t.when(r"information_schema\.columns", rows=state["cols"])
    c = make_ctx(db=None, trino=t, admins="admin")
    c.registry.register("service", "managed_mv", FakeMvSvc())
    c.registry.register("service", "schedules", FakeSched())
    c.registry.register("bundle_provider", "managed_mv", MvProvider())
    c.registry.register("bundle_provider", "gov_tags_export", GovProvider())
    return c


BASE = "/api/v1/catalog_as_code"


async def _doc(c, path):
    r = await c.get(f"{BASE}/file/HEAD", params={"path": path})
    return json.loads(r.json()["content"])


async def test_admin_only(ctx):
    async with app_client(["catalog_as_code"], ctx=ctx, user="alice") as c:
        assert (await c.post(f"{BASE}/export", json={})).status_code == 403
        assert (await c.get(f"{BASE}/drift")).status_code == 403


async def test_export_commit_history_diff_drift_download(ctx, state):
    async with app_client(["catalog_as_code"], ctx=ctx, user="admin") as c:
        assert (await c.get(f"{BASE}/drift")).json()["has_baseline"] is False
        r = await c.post(f"{BASE}/export", json={"scope": {"catalogs": ["iceberg"]}, "message": "first import"})
        assert r.status_code == 200, r.text
        first = r.json()
        assert first["committed"] and first["stats"]["added"] == 4  # schema, table, view, managed MV
        files = (await c.get(f"{BASE}/files/{first['sha']}")).json()
        paths = [f["path"] for f in files["items"]]
        assert paths == ["iceberg/demo/_schema.json", "iceberg/demo/mv.mv.json", "iceberg/demo/t.table.json",
                         "iceberg/demo/v.view.json"]
        tdoc = await _doc(c, "iceberg/demo/t.table.json")
        assert tdoc["partition_spec"] == ["id"] and tdoc["properties"] == {"format": "PARQUET"}
        assert tdoc["comment"] == "Orders" and tdoc["governance"]["contacts"]["owner"] == "ann"
        assert [x["name"] for x in tdoc["columns"]] == ["id", "name"]
        mv = await _doc(c, "iceberg/demo/mv.mv.json")
        assert mv["schedules"][0]["cron"] == "*/15 * * * *" and mv["depends_on"] == ["iceberg.demo.t"]
        assert not any(p.endswith("mv.view.json") for p in paths)  # managed MV view not exported as a view

        # unchanged re-export: no new commit
        again = (await c.post(f"{BASE}/export", json={"scope": {"catalogs": ["iceberg"]}})).json()
        assert again["committed"] is False and again["sha"] == first["sha"]
        assert (await c.get(f"{BASE}/drift")).json()["drifted"] is False

        # live change -> drift, diff vs live
        state["cols"].append(["t", "extra", "double", "YES", None])
        d = (await c.get(f"{BASE}/drift", params={"fresh": "true"})).json()
        assert d["drifted"] and d["summary"]["changed"] == 1
        assert d["items"][0]["name"] == "iceberg.demo.t" and d["items"][0]["fields"] == ["columns"]
        live = (await c.get(f"{BASE}/diff", params={"from": first["sha"], "to": "live"})).json()
        assert '+      "name": "extra"' in live["items"][0]["diff"]

        second = (await c.post(f"{BASE}/export", json={"message": "add extra"})).json()
        assert second["committed"] and second["stats"] == {"added": 0, "removed": 0, "changed": 1, "files": 4}
        h = (await c.get(f"{BASE}/history")).json()
        assert [x["message"] for x in h["items"]] == ["add extra", "first import"]
        assert h["items"][0]["author"] == "admin" and h["items"][0]["stats"]["changed"] == 1
        dd = (await c.get(f"{BASE}/diff", params={"from": first["short"], "to": second["sha"]})).json()
        assert dd["summary"] == {"added": 0, "removed": 0, "changed": 1, "total": 1}

        # a dropped view shows as removed
        ctx.trino.when(r"information_schema\.tables", rows=[["t", "BASE TABLE"], ["mv", "VIEW"]])
        service._live_cache.clear()
        d2 = (await c.get(f"{BASE}/drift")).json()
        assert d2["summary"]["removed"] == 1 and d2["items"][0]["name"] == "iceberg.demo.v"

        z = await c.get(f"{BASE}/download/{first['sha']}")
        assert z.status_code == 200 and z.headers["content-type"] == "application/zip"
        names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
        assert "catalog_as_code.json" in names and "iceberg/demo/t.table.json" in names
        assert (await c.get(f"{BASE}/download/deadbeef")).status_code == 404


async def test_export_is_deterministic_across_repos(ctx, tmp_path, monkeypatch):
    shas = []
    for i in range(2):
        monkeypatch.setenv("CONSOLE_CATALOG_GIT_DIR", str(tmp_path / f"g{i}"))
        service._repos.clear()
        service._live_cache.clear()
        async with app_client(["catalog_as_code"], ctx=ctx, user="admin") as c:
            await c.post(f"{BASE}/export", json={"scope": {"schemas": ["iceberg.demo"]}})
            h = (await c.get(f"{BASE}/files/HEAD")).json()
            shas.append([f["path"] for f in h["items"]])
            r = service._open_repo()
            shas.append(sorted(r.read_tree(r.read_commit(r.head()).tree).items()))
    assert shas[0] == shas[2] and shas[1] == shas[3]


async def test_partial_scope_keeps_other_schemas(ctx):
    ctx.trino.when(r"^SHOW SCHEMAS", rows=[["information_schema"], ["demo"], ["other"]])
    async with app_client(["catalog_as_code"], ctx=ctx, user="admin") as c:
        await c.post(f"{BASE}/export", json={"scope": {"catalogs": ["iceberg"]}})
        before = {f["path"] for f in (await c.get(f"{BASE}/files/HEAD")).json()["items"]}
        assert any(p.startswith("iceberg/other/") for p in before)
        await c.post(f"{BASE}/export", json={"scope": {"schemas": ["iceberg.demo"]}, "message": "only demo"})
        after = (await c.get(f"{BASE}/files/HEAD")).json()
        assert {f["path"] for f in after["items"]} == before and after["covered"] == ["iceberg"]


async def test_bad_scope_and_empty_catalog(ctx):
    async with app_client(["catalog_as_code"], ctx=ctx, user="admin") as c:
        assert (await c.post(f"{BASE}/export", json={"scope": {"schemas": ["nodot"]}})).status_code == 422
        assert (await c.get(f"{BASE}/diff", params={"from": "HEAD"})).status_code in (404, 422)


async def test_dropped_schema_shows_up_as_removed_in_drift(ctx):
    async with app_client(["catalog_as_code"], ctx=ctx, user="admin") as c:
        await c.post(f"{BASE}/export", json={"scope": {"schemas": ["iceberg.demo"]}})
        ctx.trino.when(r"information_schema\.tables", error="Schema 'demo' does not exist")
        ctx.trino.when(r"^SHOW SCHEMAS FROM .* LIKE", rows=[])
        service._live_cache.clear()
        d = (await c.get(f"{BASE}/drift")).json()
        assert d["drifted"] and d["summary"]["removed"] == 4 and d["summary"]["added"] == 0
        # an explicit export of a missing schema is an error, not an empty commit
        r = await c.post(f"{BASE}/export", json={"scope": {"schemas": ["iceberg.demo"]}})
        assert r.status_code == 422

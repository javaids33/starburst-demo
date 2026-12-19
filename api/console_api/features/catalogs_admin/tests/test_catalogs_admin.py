"""Service + HTTP tests on a real Postgres (pg_db, throwaway schema) with a stateful fake Trino."""

import json

import pytest

from console_api.features.catalogs_admin.service import CatalogError, CatalogsAdminService, build_create_sql
from console_api.testing.db import app_client, make_ctx

CANARY = "canary-p@ss'w0rd-XYZ"


def test_sql_literal_escaping():
    sql = build_create_sql("x", "postgresql", {"connection-user": "o'brien", "connection-url": "jdbc:postgresql://h/d"})
    assert "\"connection-user\" = 'o''brien'" in sql
    assert sql.startswith('CREATE CATALOG "x" USING postgresql WITH (')


def test_bad_property_key_rejected():
    with pytest.raises(CatalogError):
        build_create_sql("x", "tpch", {'a" = 1; DROP': "v"})


@pytest.mark.pg_features("catalogs_admin")
async def test_create_update_rollback_and_secrets(pg_db, trino, caplog):
    ctx = make_ctx(db=pg_db, trino=trino)
    svc = CatalogsAdminService(ctx)
    d = await svc.create("demo_tpch", "tpch", {"tpch.splits-per-node": 2}, "admin")
    assert d["current_version"] == 1 and "demo_tpch" in trino.live

    await svc.create("pg1", "postgresql", {"connection-url": "jdbc:postgresql://h/d",
                                           "connection-user": "o'brien", "connection-password": CANARY}, "admin")
    assert f"'{CANARY.replace(chr(39), chr(39) * 2)}'" in " ".join(trino.sql)
    d = await svc.get_definition("pg1")
    assert d["properties"]["connection-password"] == "****"
    assert CANARY not in json.dumps(d, default=str)

    # bad URL edit: rolled back, catalog still present, previous version current
    with pytest.raises(CatalogError) as ei:
        await svc.update("pg1", {"connection-url": "jdbc:bad", "connection-user": "o'brien",
                                 "connection-password": "****"}, "admin")
    assert ei.value.extra["outcome"] == "rolled_back"
    assert "pg1" in trino.live
    assert (await svc.get_definition("pg1"))["current_version"] == 1
    hist = await svc.history("pg1")
    assert hist[0]["outcome"] == "rolled_back"
    blob = json.dumps(hist, default=str) + json.dumps(await svc.list_versions("pg1"), default=str)
    assert CANARY not in blob and CANARY not in caplog.text

    # good update keeps the secret when omitted and makes v3 (v2 was the failed attempt)
    d = await svc.update("pg1", {"connection-url": "jdbc:postgresql://h2/d", "connection-user": "bob"}, "admin")
    assert d["current_version"] == 3
    assert CANARY.replace("'", "''") in trino.sql[-1]
    d = await svc.rollback("pg1", 1, "admin")
    assert d["properties"]["connection-url"] == "jdbc:postgresql://h/d"
    assert CANARY not in json.dumps(await svc.list_catalogs(), default=str)


@pytest.mark.pg_features("catalogs_admin")
async def test_failed_create_leaves_nothing_and_readonly(pg_db, trino):
    svc = CatalogsAdminService(make_ctx(db=pg_db, trino=trino))
    with pytest.raises(CatalogError):
        await svc.create("bad", "postgresql", {"connection-url": "jdbc:bad"}, "admin")
    assert "bad" not in trino.live
    assert await pg_db.fetchval("SELECT count(*) FROM catalogs_admin_catalogs") == 0
    assert (await svc.history("bad"))[0]["outcome"] == "failed"
    for n in ("system", "jmx", "tpch"):  # tpch is unmanaged here
        with pytest.raises(CatalogError) as ei:
            await svc.update(n, {}, "admin")
        assert ei.value.status == 400
    with pytest.raises(CatalogError):
        await svc.create("Bad-Name", "tpch", {}, "admin")


@pytest.mark.pg_features("catalogs_admin")
async def test_disable_enable_delete_and_reconcile(pg_db, trino):
    svc = CatalogsAdminService(make_ctx(db=pg_db, trino=trino))
    await svc.create("a1", "tpch", {}, "admin")
    await svc.create("a2", "tpch", {}, "admin")
    trino.live.pop("a1")  # out-of-band DROP
    listed = {c["name"]: c for c in await svc.list_catalogs()}
    assert listed["a1"]["drift"] == "missing" and listed["tpch"]["drift"] == "unmanaged"
    done = await svc.reconcile()
    assert [d["name"] for d in done] == ["a1"] and "a1" in trino.live
    await svc.disable("a2", "admin")
    assert "a2" not in trino.live
    assert await svc.reconcile() == []
    await svc.enable("a2", "admin")
    assert "a2" in trino.live
    with pytest.raises(CatalogError):
        await svc.delete("a2", "nope", "admin")
    await svc.delete("a2", "a2", "admin")
    assert "a2" not in trino.live


@pytest.mark.pg_features("catalogs_admin")
async def test_http_admin_guard_and_flow(pg_db, trino):
    ctx = make_ctx(db=pg_db, trino=trino)
    async with app_client(["catalogs_admin"], ctx=ctx, user="alice") as c:
        r = await c.post("/api/v1/catalogs_admin/catalogs", json={"name": "x", "connector": "tpch"})
        assert r.status_code == 403
        assert (await c.put("/api/v1/catalogs_admin/catalogs/x", json={})).status_code == 403
        assert (await c.delete("/api/v1/catalogs_admin/catalogs/x?confirm=x")).status_code == 403
        assert (await c.post("/api/v1/catalogs_admin/catalogs/x/disable")).status_code == 403
        r = await c.get("/api/v1/catalogs_admin/connectors")
        assert r.status_code == 200 and r.json()["total"] >= 20
        assert (await c.get("/api/v1/catalogs_admin/catalogs/")).status_code in (200, 404)
    async with app_client(["catalogs_admin"], ctx=ctx, user="admin") as c:
        r = await c.post("/api/v1/catalogs_admin/catalogs", json={
            "name": "pgx", "connector": "postgresql",
            "properties": {"connection-url": "jdbc:postgresql://h/d", "connection-password": CANARY}})
        assert r.status_code == 201 and CANARY not in r.text
        r = await c.put("/api/v1/catalogs_admin/catalogs/pgx", json={"properties": {"connection-url": "jdbc:bad"}})
        assert r.status_code == 400 and r.json()["detail"]["outcome"] == "rolled_back"
        assert CANARY not in r.text
        r = await c.get("/api/v1/catalogs_admin/catalogs/pgx/history")
        assert r.json()["items"][0]["outcome"] == "rolled_back" and CANARY not in r.text
        r = await c.get("/api/v1/catalogs_admin/catalogs")
        assert CANARY not in r.text and r.json()["total"] >= 4
        r = await c.post("/api/v1/catalogs_admin/catalogs/pgx/test")
        assert r.json()["ok"] is True
        assert (await c.put("/api/v1/catalogs_admin/catalogs/system", json={})).status_code == 400
        assert (await c.delete("/api/v1/catalogs_admin/catalogs/pgx")).status_code == 400
        assert (await c.delete("/api/v1/catalogs_admin/catalogs/pgx?confirm=pgx")).status_code == 200
        r = await c.post("/api/v1/catalogs_admin/adopt/tpch", json={"connector": "tpch"})
        assert r.status_code == 200 and r.json()["managed"] is True


@pytest.mark.pg_features("catalogs_admin")
async def test_bundle_export_has_no_secrets_and_import_roundtrip(pg_db, trino):
    from console_api.features.catalogs_admin.bundle import CatalogsBundleProvider

    ctx = make_ctx(db=pg_db, trino=trino)
    svc = CatalogsAdminService(ctx)
    await svc.create("pgb", "postgresql", {"connection-url": "jdbc:postgresql://h/d",
                                           "connection-password": CANARY}, "admin")
    prov = CatalogsBundleProvider()
    files = await prov.export(ctx, None)
    blob = files[0].content.decode()
    assert CANARY not in blob and "catalogs.pgb.connection-password" in blob
    await svc.delete("pgb", "pgb", "admin")
    plan = await prov.plan(ctx, {f.path: f.content for f in files})
    assert plan[0].action == "create" and plan[0].needs_secrets == ["catalogs.pgb.connection-password"]
    res = await prov.apply(ctx, plan[0])
    assert res.status == "failed"  # secret not supplied yet
    await svc.store_secret("catalogs.pgb.connection-password", "new")
    plan = await prov.plan(ctx, {f.path: f.content for f in files})
    assert plan[0].needs_secrets == []
    assert (await prov.apply(ctx, plan[0])).status == "ok" and "pgb" in trino.live


def test_pushdown_suspect_thresholds():
    from console_api.features.catalogs_admin.health import GB, pushdown_suspect

    assert pushdown_suspect("postgresql", 3, GB)
    assert not pushdown_suspect("postgresql", 2, 5 * GB)
    assert not pushdown_suspect("postgresql", 5, GB - 1)
    assert not pushdown_suspect("iceberg", 50, 50 * GB)
    assert not pushdown_suspect(None, 50, 50 * GB)


async def test_catalog_health_joins_pull_volume(monkeypatch):
    from console_api.features.catalogs_admin import health as h

    class DB:
        async def fetch(self, sql, *a):
            return [{"catalog": "pg1", "n": 4, "bytes": 3 * h.GB}, {"catalog": "iceberg", "n": 9, "bytes": 1}]

    class Ctx:
        db = DB()

    out = await h.catalog_health(Ctx(), {"pg1": "postgresql", "iceberg": "iceberg"}, 60)
    assert out["pg1"]["pushdown_suspect"] is True and out["pg1"]["queries"] == 4
    assert out["iceberg"]["pushdown_suspect"] is False

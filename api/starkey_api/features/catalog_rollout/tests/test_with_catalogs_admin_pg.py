"""End to end against the real catalogs_admin service (stateful fake Trino): canary + promote + rollback."""

import re
from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.core.trino import QueryResult, TrinoError
from starkey_api.features.catalog_rollout.service import RolloutEngine
from starkey_api.features.catalogs_admin.service import CatalogsAdminService
from starkey_api.testing.db import make_ctx

T0 = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
SECRET = "real-secret-PW-777"


class StatefulTrino:
    def __init__(self):
        self.live = {"system": "x"}
        self.sql: list[str] = []

    async def execute(self, sql, **kw):
        self.sql.append(sql)
        if m := re.match(r'DROP CATALOG IF EXISTS "(\w+)"', sql):
            self.live.pop(m.group(1), None)
        elif m := re.match(r'CREATE CATALOG "(\w+)" USING (\w+)', sql):
            if "jdbc:bad" in sql:
                return QueryResult(state="FAILED", error=TrinoError("Invalid JDBC URL", "X", "USER_ERROR"))
            self.live[m.group(1)] = m.group(2)
        elif "system.metadata.catalogs" in sql:
            return QueryResult(state="FINISHED", rows=[[k, v] for k, v in self.live.items()])
        elif re.search(r'FROM "(\w+)"|SHOW SCHEMAS FROM "(\w+)"', sql):
            name = re.search(r'FROM "(\w+)"', sql).group(1)
            if name not in self.live:
                return QueryResult(state="FAILED", error=TrinoError("catalog not found", "X", "USER_ERROR"))
        return QueryResult(state="FINISHED")


class Health:
    async def error_rate(self, catalog, since, until):
        return {"queries": 100, "rate": 0.0, "p95_wall_s": 1.0}


async def setup(pg_db):
    trino = StatefulTrino()
    ctx = make_ctx(db=pg_db, trino=trino)
    admin = CatalogsAdminService(ctx)
    ctx.registry.register("service", "catalogs_admin", admin)
    ctx.registry.register("service", "connector_health", Health())
    await admin.create("pg1", "postgresql", {"connection-url": "jdbc:postgresql://h/d", "connection-user": "u",
                                             "connection-password": SECRET}, "admin")
    return ctx, admin, trino


@pytest.mark.pg_features("catalogs_admin", "catalog_rollout", "connector_health")
async def test_bad_config_stops_at_canary_good_config_promotes(pg_db):
    ctx, admin, trino = await setup(pg_db)
    eng = RolloutEngine(ctx)
    pol = {"watch_minutes": 1, "probe_interval_s": 1}

    bad = await eng.create("pg1", {"connection-url": "jdbc:bad"}, pol, "alice")
    assert await eng.step(bad["id"], T0) == "failed"
    assert (await admin.get_definition("pg1"))["current_version"] == 1
    assert "pg1__canary" not in trino.live and "pg1" in trino.live

    good = await eng.create("pg1", {"connection-url": "jdbc:postgresql://h2/d"}, pol, "alice")
    assert await eng.step(good["id"], T0) == "watching"
    assert "pg1__canary" not in trino.live
    d = await admin.get_definition("pg1", redacted=False)
    assert d["current_version"] == 2 and d["properties"]["connection-url"] == "jdbc:postgresql://h2/d"
    assert d["properties"]["connection-password"] == SECRET  # omitted secret kept
    assert await eng.step(good["id"], T0 + timedelta(minutes=2)) == "succeeded"

    new_pw = await eng.create("pg1", {"connection-password": "other-PW"}, pol, "alice")
    await eng.step(new_pw["id"], T0)
    out = await eng.manual_rollback(new_pw["id"], "alice")
    assert out["state"] == "rolled_back"
    d = await admin.get_definition("pg1", redacted=False)
    assert d["properties"]["connection-password"] == SECRET
    assert SECRET not in str(await eng.get(new_pw["id"], with_checks=True))

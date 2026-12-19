"""Unit tests for connector_health: rollup classification, probes, error-rate reads, API (FakeDb / FakeTrino)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from starkey_api.core.event_mapping import map_event
from starkey_api.features.connector_health import service
from starkey_api.features.connector_health.worker import tick
from starkey_api.testing import FakeDb, FakeTrino, app_client, make_ctx, make_trino_event

T0 = datetime(2026, 12, 18, 12, 30, 15, tzinfo=UTC)


def completed_row(
    query_id, *, catalogs=("iceberg",), state="FINISHED", error_type=None, wall_s=1.0, minute=T0, catalog=None
):
    return {
        "query_id": query_id,
        "state": state,
        "error_type": error_type,
        "error_code": "X" if state == "FAILED" else None,
        "catalogs": list(catalogs),
        "catalog": catalog if catalog is not None else (catalogs[0] if catalogs else None),
        "wall_s": wall_s,
        "end_time": minute,
    }


def test_user_error_is_separate_from_external_fixture():
    # Real mapping of a USER_ERROR (COLUMN_NOT_FOUND) completion, plus an EXTERNAL failure and a success.
    user = map_event(
        make_trino_event(
            kind="completed",
            query_id="q_user",
            state="FAILED",
            failure=("COLUMN_NOT_FOUND", "USER_ERROR", "bad col"),
            inputs=[("iceberg.demo.orders", ["id"], 10)],
            catalog="iceberg",
            schema="demo",
            end_time=T0,
        )
    ).row
    external = map_event(
        make_trino_event(
            kind="completed",
            query_id="q_ext",
            state="FAILED",
            failure=("REMOTE_TASK_ERROR", "EXTERNAL", "s3 down"),
            inputs=[("pg.public.t", ["id"], 10)],
            catalog="pg",
            schema="public",
            end_time=T0,
        )
    ).row
    ok = map_event(
        make_trino_event(
            kind="completed",
            query_id="q_ok",
            inputs=[("iceberg.demo.orders", ["id"], 10)],
            catalog="iceberg",
            schema="demo",
            end_time=T0,
        )
    ).row

    assert service.failure_kind(user) == "user"
    assert service.failure_kind(external) == "external"
    assert service.failure_kind(ok) is None

    sums = service.summarize([user, external, ok])
    ice = sums[("iceberg", T0.replace(second=0, microsecond=0))]
    assert (ice.queries, ice.failures_external, ice.failures_user) == (2, 0, 1)
    pg = sums[("pg", T0.replace(second=0, microsecond=0))]
    assert (pg.queries, pg.failures_external, pg.failures_user) == (1, 1, 0)


def test_summarize_per_minute_and_catalog_fallback():
    rows = [
        completed_row("a", catalogs=("iceberg", "pg"), state="FAILED", error_type="EXTERNAL"),
        completed_row("b", catalogs=(), catalog="iceberg", state="FAILED", error_type="USER_ERROR"),
        completed_row("c", catalogs=("system",), catalog="system"),  # system only: skipped
        completed_row("d", catalogs=("iceberg",), minute=T0 + timedelta(minutes=1)),
        completed_row("e", catalogs=("iceberg",), state="FAILED", error_type=None),  # untyped -> external
    ]
    sums = service.summarize(rows)
    m0 = T0.replace(second=0, microsecond=0)
    m1 = m0 + timedelta(minutes=1)
    assert ("system", m0) not in sums
    assert (
        sums[("iceberg", m0)].queries,
        sums[("iceberg", m0)].failures_external,
        sums[("iceberg", m0)].failures_user,
    ) == (3, 2, 1)
    assert sums[("pg", m0)].queries == 1 and sums[("pg", m0)].failures_external == 1
    assert sums[("iceberg", m1)].queries == 1


def test_error_rate_math():
    assert service.error_rate(0, 0) == 0.0
    assert service.error_rate(8, 2) == 0.25


def test_normalize_catalog():
    assert service.normalize_catalog(" Iceberg ") == "iceberg"
    for bad in ("", "a b", 'x"; drop', "a.b"):
        with pytest.raises(ValueError):
            service.normalize_catalog(bad)


async def test_fold_is_idempotent_and_upserts_counts():
    db = FakeDb().when("connector_health_processed", rowcount=1)
    ctx = make_ctx(db=db)
    rows = [completed_row("a", state="FAILED", error_type="USER_ERROR"), completed_row("b")]
    assert await service.fold(db, rows) == 2
    upserts = db.calls("INSERT INTO connector_health_stats")
    assert len(upserts) == 1
    assert upserts[0][1][0] == "iceberg" and upserts[0][1][2:] == (2, 0, 1)
    assert len(db.calls("p95_wall_s")) == 1
    assert ctx.db is db

    # Replayed rows: processed ledger says already seen -> nothing is folded again.
    replay = FakeDb().when("connector_health_processed", rowcount=0)
    assert await service.fold(replay, rows) == 0
    assert replay.calls("INSERT INTO connector_health_stats") == []


async def test_probe_ok_and_failure_rows():
    trino = FakeTrino().when("information_schema.schemata", columns=["name"], rows=[["information_schema"]])
    db = FakeDb()
    ctx = make_ctx(db=db, trino=trino)
    ok = await service.probe_catalog(ctx, "iceberg")
    assert ok["ok"] is True and ok["error"] is None and ok["latency_ms"] is not None
    call = trino.calls[-1]
    assert call["sql"] == 'SELECT 1 FROM "iceberg".information_schema.schemata LIMIT 1'
    assert call["source"] == "starkey-internal"
    assert "feature:connector_health" in call["tags"]
    assert db.calls("INSERT INTO connector_health_probes")[0][1][0] == "iceberg"

    broken = FakeTrino().when("information_schema.schemata", error="catalog is offline")
    bad = await service.probe_catalog(make_ctx(db=FakeDb(), trino=broken), "pg")
    assert bad["ok"] is False and bad["error"] == "catalog is offline"


async def test_probe_without_trino_records_failure():
    db = FakeDb()
    res = await service.probe_catalog(make_ctx(db=db, trino=None), "iceberg")
    assert res["ok"] is False and res["error"] == "trino client unavailable"


async def test_probe_targets_skip_system_jmx_and_opt_out():
    trino = FakeTrino().when(
        "SHOW CATALOGS",
        columns=["Catalog"],
        rows=[["system"], ["jmx"], ["iceberg"], ["pg"], ["optedout"]],
    )
    db = FakeDb().when("SELECT catalog FROM connector_health_optout", [{"catalog": "optedout"}])
    ctx = make_ctx(db=db, trino=trino)
    assert await service.probe_targets(ctx) == ["iceberg", "pg"]


async def test_tick_probes_each_target_and_survives_rollup_failure():
    trino = FakeTrino().when("SHOW CATALOGS", columns=["Catalog"], rows=[["system"], ["iceberg"], ["pg"]])
    db = FakeDb().when("core_watermarks", error=RuntimeError("db hiccup"))
    ctx = make_ctx(db=db, trino=trino)
    await tick(ctx)  # rollup raises; probes must still run
    probed = [c[1][0] for c in db.calls("INSERT INTO connector_health_probes")]
    assert probed == ["iceberg", "pg"]


async def test_service_error_rate_and_probe_via_registry():
    db = (
        FakeDb()
        .when("SUM\\(queries\\)", [{"queries": 10, "external_failures": 2, "user_failures": 3}])
        .when("percentile_cont", [{"p95": 4.5}])
    )
    ctx = make_ctx(db=db, trino=FakeTrino())
    svc = service.ConnectorHealthService(ctx)
    since = T0 - timedelta(hours=1)
    res = await svc.error_rate("Iceberg", since, T0)
    assert res["queries"] == 10 and res["external_failures"] == 2 and res["user_failures"] == 3
    assert res["rate"] == pytest.approx(0.2) and res["p95_wall_s"] == 4.5

    await service.startup(ctx)
    assert ctx.registry.get("service", "connector_health") is not None


async def test_api_catalogs_series_probe_and_optout_admin_guard():
    db = (
        FakeDb()
        .when(r"^SELECT catalog FROM connector_health_optout", [])
        .when(
            r"UNION SELECT catalog FROM connector_health_optout",
            [{"catalog": "iceberg"}, {"catalog": "pg"}, {"catalog": "system"}],
        )
        .when(
            r"DISTINCT ON \(catalog\)",
            [
                {"catalog": "iceberg", "ts": T0, "ok": True, "latency_ms": 12, "error": None},
                {"catalog": "pg", "ts": T0, "ok": False, "latency_ms": 10000, "error": "offline"},
            ],
        )
        .when(
            r"SUM\(queries\) AS queries",
            [{"catalog": "iceberg", "queries": 8, "external_failures": 2, "user_failures": 1}],
        )
        .when(r"unnest\(", [{"catalog": "iceberg", "p95": 3.0}])
        .when(
            r"FROM connector_health_stats\s+WHERE catalog",
            [
                {
                    "bucket_start": datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=2),
                    "queries": 7,
                    "failures_external": 1,
                    "failures_user": 0,
                    "p95_wall_s": 2.0,
                }
            ],
        )
    )
    trino = FakeTrino()
    async with app_client(["connector_health"], db=db, trino=trino, user="alice", admins="admin") as c:
        r = await c.get("/api/v1/connector_health/catalogs")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 2
        ice = next(i for i in body["items"] if i["catalog"] == "iceberg")
        assert ice["probe"]["ok"] is True and ice["window"]["queries"] == 8
        assert ice["window"]["rate"] == pytest.approx(0.25) and ice["window"]["p95_wall_s"] == 3.0
        pg = next(i for i in body["items"] if i["catalog"] == "pg")
        assert pg["probe"]["ok"] is False and pg["probe"]["error"] == "offline"

        s = (await c.get("/api/v1/connector_health/catalogs/iceberg/series", params={"minutes": 5})).json()
        assert len(s["items"]) == 5
        assert sum(i["queries"] for i in s["items"]) == 7

        assert (await c.get("/api/v1/connector_health/catalogs/bad%20name/series")).status_code == 400
        assert (await c.put("/api/v1/connector_health/catalogs/pg/optout", json={"opted_out": True})).status_code == 403

    async with app_client(["connector_health"], db=db, trino=trino, user="admin", admins="admin") as c:
        r = await c.put("/api/v1/connector_health/catalogs/pg/optout", json={"opted_out": True})
        assert r.status_code == 200 and r.json() == {"catalog": "pg", "opted_out": True}
        assert db.calls("INSERT INTO connector_health_optout")[0][1] == ("pg", "admin")

        probe = await c.post("/api/v1/connector_health/catalogs/pg/probe")
        assert probe.status_code == 200 and probe.json()["catalog"] == "pg"

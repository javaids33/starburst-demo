from __future__ import annotations

import importlib
from datetime import UTC, datetime, timedelta

import pytest

from console_api.core.db import Jsonb  # noqa: F401
from console_api.features.user_profile.recurring import build_item, is_daily
from console_api.testing import app_client

r = importlib.import_module("console_api.features.user_profile.router")

pytestmark = pytest.mark.pg_features("user_profile", "cost_model", "workload_classifier")

FP_DAILY = "fp_daily"
FP_SPARSE = "fp_sparse"


@pytest.fixture(autouse=True)
def _clear():
    r.clear_cache()


async def add(db, qid, user, *, at, fp="fpx", state="FINISHED", qtype="SELECT", wall=1.0, cpu=0.5,
              source="superset", tables=("iceberg.sales.orders",), err=None, queued=0.1, mem=1000):
    seq = await db.fetchval("SELECT nextval('query_events_completed_seq')")
    await db.execute(
        "INSERT INTO query_events (query_id, internal, state, query_type, user_name, source, sql, fingerprint, "
        "input_tables, tables, end_time, wall_s, cpu_s, queued_s, peak_user_memory_bytes, physical_input_bytes, "
        "error_code, failure_message, completed_seq) "
        "VALUES (%s, false, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 100, %s, %s, %s)",
        qid, state, qtype, user, source, f"select {fp}", fp, list(tables), list(tables), at, wall, cpu, queued,
        mem, err, "boom" if err else None, seq,
    )


def now_at(days_ago: int, hour: int = 9):
    d = (datetime.now(UTC) - timedelta(days=days_ago)).replace(hour=hour, minute=5, second=0, microsecond=0)
    return d


def test_is_daily_rule():
    today = datetime.now(UTC).date()
    six = {today - timedelta(days=i): 1 for i in range(6)}  # 6 of last 7
    assert is_daily(six, 7, today)
    five_of_30 = {today - timedelta(days=i): 1 for i in range(5)}
    assert not is_daily(five_of_30, 30, today)  # active < 0.6*30
    spread = {today - timedelta(days=i * 2): 1 for i in range(15)}  # 15/30 active, only 4 of last 7
    assert not is_daily(spread, 30, today)
    item = build_item(
        {"fingerprint": "f", "sample_sql": "s", "runs": 6, "last_run": None, "median_hour": 7,
         "avg_wall_s": 1, "cpu_s_total": 2}, six, 7, today)
    assert item["suggested_cron"] == "0 7 * * *" and item["daily"] and len(item["series"]) == 7


async def seed(db):
    # alice: 6 of the last 7 days at 09h daily query + weekdays sparse + failures
    for i in range(6):
        await add(db, f"d{i}", "alice", at=now_at(i), fp=FP_DAILY, wall=float(i + 1), cpu=1.0)
    await add(db, "s1", "alice", at=now_at(0, 14), fp=FP_SPARSE, state="FAILED", err="SYNTAX_ERROR", source="dbt")
    await add(db, "s2", "alice", at=now_at(3, 14), fp=FP_SPARSE, qtype="DATA_DEFINITION")
    await add(db, "b1", "bob", at=now_at(1), fp="bobfp")
    await db.execute(
        "INSERT INTO query_events (query_id, internal, state, user_name, end_time, completed_seq) "
        "VALUES ('int1', true, 'FINISHED', 'alice', now(), nextval('query_events_completed_seq'))"
    )


async def test_users_and_profile(pg_db):
    await seed(pg_db)
    async with app_client(["user_profile"], db=pg_db, user="admin", admins="admin") as c:
        users = (await c.get("/api/v1/user_profile/users")).json()
        by = {u["user"]: u for u in users["items"]}
        assert by["alice"]["queries"] == 8 and by["bob"]["queries"] == 1  # internal excluded
        assert by["alice"]["top_source"] == "superset"
        assert abs(by["alice"]["failure_rate"] - 1 / 8) < 1e-9
        found = (await c.get("/api/v1/user_profile/users", params={"q": "bo"})).json()["items"]
        assert [u["user"] for u in found] == ["bob"]
        p = (await c.get("/api/v1/user_profile/users/alice/profile")).json()
        assert p["totals"]["queries"] == 8
        assert sum(sum(row) for row in p["heatmap"]) == 8
        assert len(p["heatmap"]) == 7 and len(p["heatmap"][0]) == 24
        assert sum(d["queries"] for d in p["daily"]) == 8
        fp = {f["fingerprint"]: f for f in p["top_fingerprints"]}
        assert fp[FP_DAILY]["count"] == 6
        # wall values 1..6: p50 = 3.5, p95 = 5.75
        assert fp[FP_DAILY]["p50_wall_s"] == pytest.approx(3.5)
        assert fp[FP_DAILY]["p95_wall_s"] == pytest.approx(5.75)
        assert p["top_tables"][0] == {"fqn": "iceberg.sales.orders", "queries": 8}
        assert p["top_errors"][0]["error_code"] == "SYNTAX_ERROR"
        assert {s["source"]: s["queries"] for s in p["sources"]} == {"superset": 7, "dbt": 1}
        assert p["p95_peak_memory_bytes"] == 1000
        assert p["cost_usd"] is None  # no cost rows
        assert isinstance(p["workload_mix"], list)
        qs = (await c.get("/api/v1/user_profile/users/alice/queries", params={"fingerprint": FP_SPARSE})).json()
        assert qs["total"] == 2
        failed = await c.get("/api/v1/user_profile/users/alice/queries", params={"state": "failed"})
        assert failed.json()["total"] == 1


async def test_unknown_user_404_and_access(pg_db):
    await seed(pg_db)
    async with app_client(["user_profile"], db=pg_db, user="admin", admins="admin") as c:
        assert (await c.get("/api/v1/user_profile/users/nobody/profile")).status_code == 404
    async with app_client(["user_profile"], db=pg_db, user="bob", admins="admin") as c:
        assert (await c.get("/api/v1/user_profile/users/alice/profile")).status_code == 403
        assert (await c.get("/api/v1/user_profile/users/alice/recurring")).status_code == 403
        assert (await c.get("/api/v1/user_profile/users/bob/profile")).status_code == 200
        users = (await c.get("/api/v1/user_profile/users")).json()
        assert [u["user"] for u in users["items"]] == ["bob"]


async def test_recurring(pg_db):
    await seed(pg_db)
    async with app_client(["user_profile"], db=pg_db, user="alice", admins="admin") as c:
        rec = (await c.get("/api/v1/user_profile/me/recurring", params={"days": 7})).json()
        items = {i["fingerprint"]: i for i in rec["items"]}
        assert items[FP_DAILY]["daily"] is True  # 6 of 7 days
        assert items[FP_DAILY]["suggested_cron"] == "0 9 * * *"
        assert items[FP_DAILY]["runs"] == 6 and items[FP_DAILY]["active_days"] == 6
        assert sum(items[FP_DAILY]["series"]) == 6
        # sparse: one FINISHED DDL + one FAILED -> excluded (type / state)
        assert FP_SPARSE not in items
    async with app_client(["user_profile"], db=pg_db, user="admin", admins="admin") as c:
        rec = (await c.get("/api/v1/user_profile/users/alice/recurring", params={"days": 7})).json()
        assert rec["total"] == 1


async def test_cost_and_workload_when_present(pg_db):
    await seed(pg_db)
    await pg_db.execute(
        "INSERT INTO cost_model_query (query_id, end_time, user_name, cost_total_usd) "
        "VALUES ('d0', now(), 'alice', 1.5), "
        "('d1', now(), 'alice', 0.5)"
    )
    async with app_client(["user_profile"], db=pg_db, user="alice", admins="admin") as c:
        p = (await c.get("/api/v1/user_profile/users/alice/profile")).json()
        assert p["cost_usd"] == pytest.approx(2.0)
        assert sum(m["queries"] for m in p["workload_mix"]) == 8


async def test_cache_60s(pg_db):
    await add(pg_db, "c1", "carol", at=now_at(0))
    async with app_client(["user_profile"], db=pg_db, user="carol", admins="admin") as c:
        assert (await c.get("/api/v1/user_profile/users/carol/profile")).json()["totals"]["queries"] == 1
        await add(pg_db, "c2", "carol", at=now_at(0))
        assert (await c.get("/api/v1/user_profile/users/carol/profile")).json()["totals"]["queries"] == 1
        r.clear_cache()
        assert (await c.get("/api/v1/user_profile/users/carol/profile")).json()["totals"]["queries"] == 2


async def test_users_workload_type_and_filter(pg_db):
    await seed(pg_db)
    async with app_client(["user_profile"], db=pg_db, user="admin", admins="admin") as c:
        items = (await c.get("/api/v1/user_profile/users")).json()["items"]
        assert all("workload_type" in u for u in items)
        wt = next(u["workload_type"] for u in items if u["user"] == "alice")
        only = (await c.get("/api/v1/user_profile/users", params={"workload": wt or "unclassified"})).json()["items"]
        assert "alice" in [u["user"] for u in only]
        none = (await c.get("/api/v1/user_profile/users", params={"workload": "no_such_type"})).json()["items"]
        assert none == []

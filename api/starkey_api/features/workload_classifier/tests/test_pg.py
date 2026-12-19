"""Postgres tests: seeded rules, worker classification, breakdown counts, reclassify, /rules/test writes nothing.

Needs STARKEY_TEST_DATABASE_URL (skipped otherwise). pg_db creates a throwaway test_<task>_* schema.
"""

from __future__ import annotations

import os

import pytest

from starkey_api.features.workload_classifier.router import (
    RuleTest,
    affected,
    breakdown,
    reclassify,
    rule_test,
    sources,
)
from starkey_api.features.workload_classifier.worker import classify_once
from starkey_api.testing import make_ctx

pytestmark = [
    pytest.mark.skipif(not os.environ.get("STARKEY_TEST_DATABASE_URL"), reason="STARKEY_TEST_DATABASE_URL not set"),
    pytest.mark.pg_features("workload_classifier"),
]


async def _event(
    db, qid, *, source, tags=(), user="alice", client_info=None, internal=False, seq, tables=(), wall=1.0, cpu=0.5
):
    await db.execute(
        "INSERT INTO query_events (query_id, source, client_tags, user_name, client_info, internal, end_time, "
        "completed_seq, state, query_type, wall_s, cpu_s, tables) "
        "VALUES (%s, %s, %s, %s, %s, %s, now() - interval '1 hour', %s, 'FINISHED', 'SELECT', %s, %s, %s)",
        qid,
        source,
        list(tags),
        user,
        client_info,
        internal,
        seq,
        wall,
        cpu,
        list(tables),
    )


async def _classes(db):
    rows = await db.fetch("SELECT query_id, workload_type, app_name FROM workload_classifier_query_class")
    return {r["query_id"]: (r["workload_type"], r["app_name"]) for r in rows}


async def test_seed_rules_present(pg_db):
    rows = await pg_db.fetch("SELECT priority, workload_type FROM workload_classifier_rules ORDER BY priority")
    assert [r["priority"] for r in rows] == [10, 20, 30, 31, 32, 40, 50]


async def test_acceptance_cases_classified_by_worker(pg_db):
    await _event(pg_db, "q-superset", source="superset", seq=1)
    await _event(pg_db, "q-trino", source="trino-cli", seq=2)
    await _event(pg_db, "q-airflow-tag", source="trino-cli", tags=["airflow"], seq=3)
    await _event(pg_db, "q-starkey-jobs", source="starkey-jobs", seq=4)
    await _event(pg_db, "q-superset-prod", source="superset", tags=["prod"], seq=5)
    await _event(pg_db, "q-internal", source="trino-cli", internal=True, seq=6)
    ctx = make_ctx(db=pg_db, trino=None)
    assert await classify_once(ctx) == 5  # internal rows are excluded by the watermark
    got = await _classes(pg_db)
    assert got == {
        "q-superset": ("dashboard", "superset"),
        "q-trino": ("adhoc", "trino-cli"),
        "q-airflow-tag": ("workflow", "trino-cli"),
        "q-starkey-jobs": ("workflow", "starkey-jobs"),
        "q-superset-prod": ("prod_app", "superset"),
    }
    # second pass: nothing new, and replays are idempotent
    assert await classify_once(ctx) == 0


async def test_app_tag_gives_app_name(pg_db):
    await _event(pg_db, "q-app", source="jupyter", tags=["app:orders"], seq=1)
    await _event(pg_db, "q-json", source="jupyter", client_info='{"app": "notebook"}', seq=2)
    await classify_once(make_ctx(db=pg_db, trino=None))
    got = await _classes(pg_db)
    assert got["q-app"] == ("prod_app", "orders")
    assert got["q-json"] == ("adhoc", "notebook")


async def test_disabled_rule_and_priority_are_honoured(pg_db):
    await pg_db.execute("UPDATE workload_classifier_rules SET enabled = false WHERE priority = 50")
    await _event(pg_db, "q-trino", source="trino-cli", seq=1)
    await classify_once(make_ctx(db=pg_db, trino=None))
    assert (await _classes(pg_db))["q-trino"] == ("unknown", "trino-cli")


async def test_rules_test_writes_nothing(pg_db):
    ctx = make_ctx(db=pg_db, trino=None)
    before = await pg_db.fetchval("SELECT count(*) FROM workload_classifier_rules")
    out = await rule_test(RuleTest(source="superset", client_tags=["prod"]), ctx=ctx)
    assert out["workload_type"] == "prod_app" and out["criticality"] == "critical"
    assert await pg_db.fetchval("SELECT count(*) FROM workload_classifier_rules") == before
    assert await _classes(pg_db) == {}


async def test_breakdown_counts_by_type(pg_db):
    await _event(pg_db, "b1", source="superset", seq=1, wall=2.0, cpu=1.0)
    await _event(pg_db, "b2", source="superset", seq=2, wall=3.0, cpu=2.0)
    await _event(pg_db, "b3", source="trino-cli", seq=3, wall=5.0, cpu=4.0)
    await _event(pg_db, "b-int", source="trino-cli", seq=4, internal=True)
    ctx = make_ctx(db=pg_db, trino=None)
    await classify_once(ctx)
    out = await breakdown(group_by="type", since="30d", bucket="day", ctx=ctx)
    by_key = {r["key"]: r for r in out["items"]}
    assert by_key["dashboard"]["queries"] == 2
    assert float(by_key["dashboard"]["wall_s"]) == pytest.approx(5.0)
    assert float(by_key["dashboard"]["cpu_s"]) == pytest.approx(3.0)
    assert by_key["adhoc"]["queries"] == 1  # the internal row is excluded
    assert out["total"] == len(out["items"])


async def test_breakdown_by_user_and_app(pg_db):
    await _event(pg_db, "u1", source="trino-cli", user="bob", seq=1)
    await _event(pg_db, "u2", source="trino-cli", user="bob", seq=2, tags=["app:orders"])
    ctx = make_ctx(db=pg_db, trino=None)
    await classify_once(ctx)
    users = await breakdown(group_by="user", since="30d", bucket="hour", ctx=ctx)
    assert {r["key"]: r["queries"] for r in users["items"]} == {"bob": 2}
    apps = await breakdown(group_by="app", since="30d", bucket="hour", ctx=ctx)
    assert {r["key"]: r["queries"] for r in apps["items"]} == {"trino-cli": 1, "orders": 1}


async def test_reclassify_applies_current_rules(pg_db):
    await _event(pg_db, "r1", source="trino-cli", seq=1)
    ctx = make_ctx(db=pg_db, trino=None)
    await classify_once(ctx)
    assert (await _classes(pg_db))["r1"][0] == "adhoc"
    await pg_db.execute("UPDATE workload_classifier_rules SET workload_type = 'workflow' WHERE priority = 50")
    out = await reclassify(days=7, ctx=ctx)
    assert out == {"days": 7, "reclassified": 1}
    assert (await _classes(pg_db))["r1"][0] == "workflow"


async def test_sources_and_affected(pg_db):
    await _event(pg_db, "s1", source="metabase", seq=1, tables=["iceberg.sales.orders"])
    await _event(pg_db, "s2", source="mystery", seq=2, tables=["iceberg.sales.orders"])
    await _event(pg_db, "s3", source="trino-cli", seq=3, tables=["iceberg.sales.orders"])
    ctx = make_ctx(db=pg_db, trino=None)
    await classify_once(ctx)
    src = await sources(since="30d", ctx=ctx)
    by = {r["source"]: r for r in src["items"]}
    assert by["mystery"]["source_workload_type"] == "unknown"
    assert by["metabase"]["source_workload_type"] == "dashboard"
    aff = await affected(table="ICEBERG.Sales.Orders", days=7, ctx=ctx)
    assert aff["table"] == "iceberg.sales.orders"
    assert [(r["app_name"], r["workload_type"]) for r in aff["items"]] == [("metabase", "dashboard")]

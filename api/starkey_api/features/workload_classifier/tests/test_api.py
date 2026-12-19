"""HTTP tests against FakeDb (no database): admin guard, validation, /rules/test writes nothing."""

from __future__ import annotations

import pytest

from starkey_api.testing import FakeDb, app_client

RULE = {
    "id": 7,
    "priority": 50,
    "name": "adhoc",
    "workload_type": "adhoc",
    "match_field": "source",
    "match_op": "regex",
    "pattern": "^trino-cli",
    "enabled": True,
    "criticality": "normal",
}
BODY = {
    "priority": 60,
    "name": "x",
    "workload_type": "dashboard",
    "match_field": "source",
    "match_op": "prefix",
    "pattern": "sup",
}


def _db() -> FakeDb:
    return (
        FakeDb()
        .when(r"FROM workload_classifier_rules WHERE enabled", [RULE])
        .when(r"FROM workload_classifier_rules ORDER BY", [RULE])
        .when(r"FROM workload_classifier_rules WHERE id = %s", [RULE])
        .when(r"INSERT INTO workload_classifier_rules", [dict(RULE, id=8)])
        .when(r"DELETE FROM workload_classifier_rules", rowcount=1)
    )


async def test_rules_test_matches_and_writes_nothing():
    db = _db()
    async with app_client(["workload_classifier"], db=db, user="bob") as c:
        r = await c.post("/api/v1/workload_classifier/rules/test", json={"source": "trino-cli"})
    assert r.status_code == 200
    body = r.json()
    assert body["matched"] is True and body["workload_type"] == "adhoc" and body["rule"]["id"] == 7
    writes = [s for s, _ in db.executed if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]
    assert writes == []


async def test_rules_test_no_match_is_unknown():
    async with app_client(["workload_classifier"], db=_db(), user="bob") as c:
        r = await c.post("/api/v1/workload_classifier/rules/test", json={"source": "nope", "client_tags": ["prod"]})
    assert r.json()["matched"] is False and r.json()["workload_type"] == "unknown"


async def test_writes_require_admin():
    async with app_client(["workload_classifier"], db=_db(), user="bob") as c:
        r = await c.post("/api/v1/workload_classifier/rules", json=BODY)
        assert r.status_code == 403
        r = await c.delete("/api/v1/workload_classifier/rules/7")
        assert r.status_code == 403
        r = await c.post("/api/v1/workload_classifier/reclassify")
        assert r.status_code == 403


async def test_admin_can_create_rule():
    async with app_client(["workload_classifier"], db=_db(), user="alice", admins="alice") as c:
        r = await c.post("/api/v1/workload_classifier/rules", json=BODY)
    assert r.status_code == 201 and r.json()["id"] == 8


@pytest.mark.parametrize(
    "patch",
    [
        {"match_op": "regex", "pattern": "([bad"},
        {"workload_type": "bogus"},
        {"criticality": "meh"},
        {"match_field": "nope"},
        {"priority": "x"},
    ],
)
async def test_invalid_rule_is_422(patch):
    async with app_client(["workload_classifier"], db=_db(), user="alice", admins="alice") as c:
        r = await c.patch("/api/v1/workload_classifier/rules/7", json=patch)
    assert r.status_code == 422


async def test_create_invalid_regex_is_422():
    async with app_client(["workload_classifier"], db=_db(), user="alice", admins="alice") as c:
        r = await c.post("/api/v1/workload_classifier/rules", json={**BODY, "match_op": "regex", "pattern": "(("})
    assert r.status_code == 422


async def test_patch_unknown_rule_is_404():
    db = FakeDb()
    async with app_client(["workload_classifier"], db=db, user="alice", admins="alice") as c:
        r = await c.patch("/api/v1/workload_classifier/rules/999", json={"enabled": False})
    assert r.status_code == 404


async def test_delete_missing_rule_is_404():
    async with app_client(["workload_classifier"], db=FakeDb(), user="alice", admins="alice") as c:
        r = await c.delete("/api/v1/workload_classifier/rules/999")
    assert r.status_code == 404


async def test_list_rules_shape():
    async with app_client(["workload_classifier"], db=_db(), user="bob") as c:
        r = await c.get("/api/v1/workload_classifier/rules")
    assert r.json() == {"items": [RULE], "total": 1}


async def test_breakdown_validates_params():
    async with app_client(["workload_classifier"], db=FakeDb(), user="bob") as c:
        assert (await c.get("/api/v1/workload_classifier/breakdown?group_by=drop_table")).status_code == 422
        assert (await c.get("/api/v1/workload_classifier/breakdown?bucket=minute")).status_code == 422
        assert (await c.get("/api/v1/workload_classifier/breakdown?since=yesterday-ish")).status_code == 422
        ok = await c.get("/api/v1/workload_classifier/breakdown?group_by=app&since=1h&bucket=day")
    assert ok.status_code == 200 and ok.json() == {"items": [], "total": 0}


async def test_affected_canonicalises_table_and_rejects_bad_fqn():
    db = FakeDb()
    async with app_client(["workload_classifier"], db=db, user="bob") as c:
        bad = await c.get("/api/v1/workload_classifier/affected?table=onlytwo.parts")
        assert bad.status_code == 422
        r = await c.get("/api/v1/workload_classifier/affected?table=ICEBERG.Sales.Orders%24snapshots")
    assert r.status_code == 200 and r.json()["table"] == "iceberg.sales.orders"
    sql, args = db.calls("workload_classifier_v")[0]
    assert "iceberg.sales.orders" in args

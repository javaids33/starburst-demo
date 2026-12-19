"""HTTP tests against FakeDb/FakeTrino: admin guard, validation, selector test, status rollup."""

from __future__ import annotations

import pytest

from starkey_api.features.resource_groups.model import (
    GroupIn,
    SelectorTest,
    build_tree,
    group_paths,
    pick_selector,
    rollup_status,
    validate_tree,
)
from starkey_api.testing import FakeDb, FakeTrino, app_client


def _g(gid, name, hard, queued, parent=None, mem=None, policy=None):
    return {
        "resource_group_id": gid, "name": name, "soft_memory_limit": mem, "max_queued": queued,
        "soft_concurrency_limit": None, "hard_concurrency_limit": hard, "scheduling_policy": policy,
        "scheduling_weight": None, "jmx_export": None, "soft_cpu_limit": None, "hard_cpu_limit": None,
        "parent": parent,
    }  # fmt: skip


GROUPS = [
    _g(1, "adhoc", 10, 100, mem="30%", policy="fair"),
    _g(2, "dashboards", 8, 100, mem="25%"),
    _g(3, "heavy", 2, 5, 2),
]
SELS = [
    {"id": 10, "resource_group_id": 1, "priority": 1, "user_regex": None, "source_regex": None,
     "query_type": None, "client_tags": None},
    {"id": 11, "resource_group_id": 3, "priority": 300, "user_regex": None, "source_regex": "(?i).*superset.*",
     "query_type": None, "client_tags": None},
    {"id": 12, "resource_group_id": 1, "priority": 400, "user_regex": None, "source_regex": None,
     "query_type": "INSERT", "client_tags": '["prod", "etl"]'},
]  # fmt: skip


def _db() -> FakeDb:
    return (
        FakeDb()
        .when(r"FROM trino_rg\.resource_groups ORDER", GROUPS)
        .when(r"FROM trino_rg\.selectors ORDER", SELS)
    )


def test_tree_and_paths():
    tree = build_tree(GROUPS)
    assert [n["name"] for n in tree] == ["adhoc", "dashboards"]
    assert tree[1]["children"][0]["name"] == "heavy"
    assert group_paths(GROUPS)[3] == "dashboards.heavy"


def test_pick_selector_priority_and_semantics():
    from starkey_api.features.resource_groups.model import selector_row

    sels = [selector_row(r) for r in SELS]
    assert pick_selector(sels, SelectorTest(source="trino-cli"))["id"] == 10
    assert pick_selector(sels, SelectorTest(source="Superset-1"))["id"] == 11
    # regex must match the whole value, tags must all be present, query type must equal
    assert pick_selector(sels, SelectorTest(source="x-superset-y"))["id"] == 11
    assert pick_selector(sels, SelectorTest(client_tags=["prod"], query_type="INSERT"))["id"] == 10
    assert pick_selector(sels, SelectorTest(client_tags=["prod", "etl", "x"], query_type="insert"))["id"] == 12


def test_validate_tree():
    ok = GroupIn(name="a", hard_concurrency_limit=2, max_queued=1, soft_concurrency_limit=3)
    assert any("soft_concurrency" in e for e in validate_tree([ok]))
    dup = [GroupIn(name="a", hard_concurrency_limit=1, max_queued=1)] * 2
    assert any("duplicate" in e for e in validate_tree(dup))
    assert validate_tree([]) != []
    with pytest.raises(ValueError):
        GroupIn(name="a", hard_concurrency_limit=1, max_queued=1, soft_memory_limit="lots")
    with pytest.raises(ValueError):
        GroupIn(name="a", hard_concurrency_limit=1, max_queued=1, scheduling_policy="bogus")


def test_rollup_status():
    paths = group_paths(GROUPS)
    out = {i["path"]: i for i in rollup_status([["dashboards.heavy", 2, 3, 5], ["adhoc", 1, 0, 1]], paths)}
    assert out["dashboards"]["running"] == 2 and out["dashboards"]["queued"] == 3
    assert out["dashboards.heavy"]["group_id"] == 3 and out["adhoc"]["recent"] == 1


async def test_reads_open_writes_admin_only():
    async with app_client(["resource_groups"], db=_db(), user="bob", admins="alice") as c:
        assert (await c.get("/api/v1/resource_groups/groups")).status_code == 200
        assert (await c.get("/api/v1/resource_groups/selectors/")).json()["total"] == 3
        body = {"group_id": 1, "priority": 5}
        assert (await c.post("/api/v1/resource_groups/selectors", json=body)).status_code == 403
        assert (await c.delete("/api/v1/resource_groups/selectors/10")).status_code == 403
        assert (await c.put("/api/v1/resource_groups/groups", json={"groups": []})).status_code == 403


async def test_selector_create_validates_leaf_and_regex():
    db = _db().when(r"INSERT INTO trino_rg\.selectors", [dict(SELS[0], id=99)])
    async with app_client(["resource_groups"], db=db, user="alice", admins="alice") as c:
        r = await c.post("/api/v1/resource_groups/selectors", json={"group_id": 2, "priority": 5})
        assert r.status_code == 422 and "leaf" in r.text
        r = await c.post("/api/v1/resource_groups/selectors", json={"group_id": 1, "priority": 5, "source_regex": "("})
        assert r.status_code == 422
        r = await c.post("/api/v1/resource_groups/selectors", json={"group_id": 1, "priority": 5, "client_tags": ["a"]})
        assert r.status_code == 201 and r.json()["id"] == 99


async def test_selector_test_endpoint_writes_nothing():
    db = _db()
    async with app_client(["resource_groups"], db=db, user="bob") as c:
        r = await c.post("/api/v1/resource_groups/selectors/test", json={"source": "superset"})
    j = r.json()
    assert j["matched"] and j["group_path"] == "dashboards.heavy"
    assert not [s for s, _ in db.executed if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]


async def test_put_groups_validation_422():
    bad = {"groups": [{"name": "a", "hard_concurrency_limit": 1, "max_queued": 1, "soft_concurrency_limit": 5}]}
    async with app_client(["resource_groups"], db=_db(), user="alice", admins="alice") as c:
        r = await c.put("/api/v1/resource_groups/groups", json=bad)
    assert r.status_code == 422


async def test_put_groups_refuses_delete_with_selectors():
    db = (
        _db()
        .when(
            r"SELECT resource_group_id FROM trino_rg\.resource_groups$",
            [{"resource_group_id": 1}, {"resource_group_id": 2}],
        )
        .when(r"SELECT DISTINCT resource_group_id FROM trino_rg\.selectors WHERE", [{"resource_group_id": 2}])
        .when(r"UPDATE trino_rg\.resource_groups", rowcount=1)
    )
    body = {"groups": [{"id": 1, "name": "adhoc", "hard_concurrency_limit": 10, "max_queued": 100}]}
    async with app_client(["resource_groups"], db=db, user="alice", admins="alice") as c:
        r = await c.put("/api/v1/resource_groups/groups", json=body)
    assert r.status_code == 409


async def test_status_rolls_up_and_reports_active():
    tr = FakeTrino().when(
        r"system\.runtime\.queries", ["grp", "running", "queued", "recent"], [["dashboards.heavy", 1, 2, 3]]
    )
    async with app_client(["resource_groups"], db=_db(), trino=tr, user="bob") as c:
        j = (await c.get("/api/v1/resource_groups/status")).json()
    assert j["active"] is True
    by = {i["path"]: i for i in j["items"]}
    assert by["dashboards"]["queued"] == 2 and by["adhoc"]["running"] == 0
    assert tr.calls[0]["source"] == "starkey-internal"


async def test_status_inactive_when_global():
    tr = FakeTrino().when(r"system\.runtime\.queries", ["grp", "running", "queued", "recent"], [["global", 1, 0, 1]])
    async with app_client(["resource_groups"], db=_db(), trino=tr, user="bob") as c:
        assert (await c.get("/api/v1/resource_groups/status")).json()["active"] is False

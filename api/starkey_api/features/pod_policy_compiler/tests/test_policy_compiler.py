"""Unit tests: FakeDb + FakeTrino. Compile output, 422s, policy_version, admin guard, pii default deny."""

import json

from starkey_api.features.pod_policy_compiler.service import normalize_policy, version_of
from starkey_api.testing.db import FakeDb, app_client, make_ctx
from starkey_api.testing.trino import FakeTrino

P = "/api/v1/pod_policy_compiler"
COLS = [["id"], ["email"], ["ssn"], ["region"], ["amount"]]


def _trino():
    return FakeTrino().when(r"information_schema\.columns", ["column_name"], COLS)


def _row(**kw):
    base = {
        "id": 1, "tenant": "acme", "schema_name": "sales", "table_name": "orders",
        "row_filter_sql": "\"region\" = 'eu'", "deny_columns": ["ssn"],
        "mask_columns": {"email": "TO_HEX(SHA256(TO_UTF8(\"email\")))"}, "default_deny_pii": False, "updated_at": None,
    }
    return {**base, **kw}


BODY = {
    "tenant": "acme", "schema_name": "sales", "table_name": "orders", "row_filter_sql": "region = 'eu'",
    "deny_columns": ["ssn"], "mask_columns": {"email": "to_hex(sha256(to_utf8(email)))"},
}


async def test_compile_select_sql_and_version_changes():
    db = FakeDb().when(r"FROM pod_policy_compiler_policies WHERE tenant", [_row()])
    async with app_client(["gov_tags", "pod_policy_compiler"], db=db, trino=_trino()) as c:
        r = await c.post(f"{P}/compile", json={"tenant": "acme"})
        assert r.status_code == 200, r.text
        out = r.json()
        sel = out["tables"][0]["select_sql"]
        assert sel == (
            'SELECT "id", TO_HEX(SHA256(TO_UTF8("email"))) AS "email", "region", "amount" '
            "FROM iceberg.sales.orders WHERE \"region\" = 'eu'"
        )
        v1 = out["policy_version"]
        assert len(v1) == 64
        db.reset()
        db.when(r"FROM pod_policy_compiler_policies WHERE tenant", [_row(row_filter_sql="\"region\" = 'us'")])
        v2 = (await c.post(f"{P}/compile", json={"tenant": "acme"})).json()["policy_version"]
        assert v2 != v1
        db.reset()
        db.when(r"FROM pod_policy_compiler_policies WHERE tenant", [_row()])
        assert (await c.post(f"{P}/compile", json={"tenant": "acme"})).json()["policy_version"] == v1


async def test_default_deny_pii_adds_gov_tags_columns():
    db = (
        FakeDb()
        .when(r"FROM pod_policy_compiler_policies WHERE tenant",
              [_row(deny_columns=[], mask_columns={}, row_filter_sql=None, default_deny_pii=True)])
        .when(r"gov_tags_sensitive_columns", [{"column_name": "email"}, {"column_name": "*"}])
    )
    async with app_client(["gov_tags", "pod_policy_compiler"], db=db, trino=_trino()) as c:
        r = await c.post(f"{P}/compile", json={"tenant": "acme"})
        assert r.json()["tables"][0]["select_sql"] == (
            'SELECT "id", "ssn", "region", "amount" FROM iceberg.sales.orders'
        )


async def test_create_validates_dry_runs_and_stores():
    trino = _trino()
    db = FakeDb().when(r"INSERT INTO pod_policy_compiler_policies", [_row()])
    async with app_client(["gov_tags", "pod_policy_compiler"], db=db, trino=trino, user="admin") as c:
        r = await c.post(f"{P}/policies", json=BODY)
        assert r.status_code == 200, r.text
    assert any(call["sql"].startswith("EXPLAIN SELECT") for call in trino.calls)
    (_, args) = db.calls("INSERT INTO pod_policy_compiler_policies")[0]
    assert json.loads(args[5]) == {"email": "TO_HEX(SHA256(TO_UTF8(\"email\")))"}


async def test_disallowed_expressions_422():
    async with app_client(["gov_tags", "pod_policy_compiler"], db=FakeDb(), trino=_trino(), user="admin") as c:
        for bad in (
            {"row_filter_sql": "id IN (SELECT id FROM iceberg.sales.other)"},
            {"row_filter_sql": "random() < 0.5"},
            {"mask_columns": {"email": "md5(to_utf8(email))"}},
            {"mask_columns": {"email": "(SELECT 'x')"}},
            {"deny_columns": ["email"], "mask_columns": {"email": "lower(email)"}},
            {"deny_columns": ["nope"]},
        ):
            r = await c.post(f"{P}/policies", json={**BODY, "deny_columns": [], "mask_columns": {}, **bad})
            assert r.status_code == 422, (bad, r.text)


async def test_dry_run_failure_422():
    trino = _trino().when(r"^EXPLAIN", error="Column 'bogus' cannot be resolved")
    async with app_client(["gov_tags", "pod_policy_compiler"], db=FakeDb(), trino=trino, user="admin") as c:
        r = await c.post(f"{P}/policies", json={**BODY, "row_filter_sql": "bogus = 1"})
        assert r.status_code == 422 and "bogus" in r.text


async def test_crud_requires_admin_but_compile_does_not():
    db = FakeDb().when(r"FROM pod_policy_compiler_policies", [])
    async with app_client(["gov_tags", "pod_policy_compiler"], db=db, trino=_trino(), user="bob") as c:
        assert (await c.get(f"{P}/policies")).status_code == 403
        assert (await c.post(f"{P}/policies", json=BODY)).status_code == 403
        assert (await c.delete(f"{P}/policies/1")).status_code == 403
        assert (await c.post(f"{P}/compile", json={"tenant": "acme"})).status_code == 200


def test_version_is_order_independent_and_sensitive():
    a = {"schema": "s", "table": "a", "select_sql": "SELECT 1"}
    b = {"schema": "s", "table": "b", "select_sql": "SELECT 2"}
    assert version_of([a, b]) == version_of([b, a])
    assert version_of([a]) != version_of([{**a, "select_sql": "SELECT 3"}])


def test_normalize_policy_sorts_and_normalizes():
    n = normalize_policy(tenant="acme", schema_name="s", table_name="t", row_filter_sql=" Region = 'eu' ",
                         deny_columns=["b", "a", "a"], mask_columns={"c": "LOWER(c)"})
    assert n["deny_columns"] == ["a", "b"] and n["row_filter_sql"] == "\"region\" = 'eu'"
    assert make_ctx() is not None

"""RBAC + k-anonymity + privacy against real Postgres (needs CONSOLE_TEST_DATABASE_URL, else skipped)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from console_api.core import watermark
from console_api.features.usage_insights import store, worker
from console_api.testing import make_ctx

pytestmark = pytest.mark.pg_features("usage_insights")

ORD, CUS, SEC = "iceberg.m.orders", "iceberg.m.customer", "iceberg.hr.salaries"
JOIN_SQL = "SELECT * FROM iceberg.m.orders o JOIN iceberg.m.customer c ON o.custkey = c.custkey WHERE o.status = 'F'"
SECRET_SQL = (
    "SELECT * FROM iceberg.m.orders o JOIN iceberg.m.customer c ON o.custkey = c.custkey "
    "JOIN iceberg.hr.salaries s ON s.id = o.custkey WHERE o.status = 'F'"
)


def ev(user, sql, seq, inputs, source="superset"):
    return {
        "query_id": f"q{seq}", "user_name": user, "sql": sql, "state": "FINISHED", "source": source,
        "catalog": "iceberg", "schema_name": "m", "completed_seq": seq, "end_time": datetime.now(UTC),
        "input_tables": inputs, "tables": inputs,
    }


class FakeTeams:
    def __init__(self, members):  # {team: [users]}
        self.m = members

    def list_members(self, team=None, user=None):
        rows = [{"team": t, "user_name": u, "role": "viewer"} for t, us in self.m.items() for u in us]
        if team:
            rows = [r for r in rows if r["team"] == team]
        if user:
            rows = [r for r in rows if r["user_name"] == user]
        return rows


class FakeRbac:
    def __init__(self, grants):
        self.g = grants

    def list_grants(self, team=None):
        return [g for g in self.g if g["team"] == team]


async def seed(db):
    seq = 0
    rows = []
    for u in ("u1", "u2", "u3", "u4"):  # four people join orders+customer
        seq += 1
        rows.append(ev(u, JOIN_SQL, seq, [ORD, CUS]))
    for u in ("u1", "u2"):  # only two people also touch the HR table: below k, and RBAC-protected
        seq += 1
        rows.append(ev(u, SECRET_SQL, seq, [ORD, CUS, SEC]))
    for u in ("u1", "u2", "u3"):  # three people use salaries alone
        seq += 1
        rows.append(ev(u, "SELECT * FROM iceberg.hr.salaries s WHERE s.band = 3", seq, [SEC]))
    agg = worker.aggregate(rows)
    async with db.transaction() as tx:
        await worker.write(tx, agg)


async def test_admin_sees_k_anonymous_patterns_only(pg_db):
    await seed(pg_db)
    ctx = make_ctx(db=pg_db, admins="root")
    v = await store.viewer_scope(ctx, "root")
    ins = await store.table_insights(ctx, v, ORD)
    assert ins["k"] == 3 and not ins["restricted"]
    (p,) = ins["partners"]
    assert p["partner"] == CUS and p["users"] == 4  # the 2-user HR join is suppressed, not merged in
    assert p["conditions"][0]["condition"] == "custkey = custkey"
    assert ins["filters"][0]["predicate"] == "status = ?" and ins["filters"][0]["users"] == 4
    assert {s["tool"] for s in ins["tools"]} == {"superset"}
    assert "F" not in str(ins["filters"]) and ins["shapes"][0]["example"]
    assert ins["summary"]["users"] == 4
    # admins may lower k to debug
    low = await store.table_insights(ctx, v, ORD, k=2)
    assert {p["partner"] for p in low["partners"]} == {CUS, SEC}


async def test_viewer_only_sees_patterns_whose_inputs_they_can_read(pg_db):
    await seed(pg_db)
    ctx = make_ctx(db=pg_db, admins="root")
    # outsider has read nothing: restricted
    v = await store.viewer_scope(ctx, "outsider")
    assert (await store.table_insights(ctx, v, ORD))["restricted"] is True
    # u3 has read orders+customer (and salaries); the 4-user join is visible, the SECRET join never is
    v3 = await store.viewer_scope(ctx, "u3")
    ins = await store.table_insights(ctx, v3, ORD)
    assert ins["partners"][0]["partner"] == CUS
    # u4 never touched salaries: queries involving them are hidden even if k were low
    v4 = await store.viewer_scope(ctx, "u4")
    low = await store.table_insights(ctx, v4, ORD, k=1)
    assert {p["partner"] for p in low["partners"]} == {CUS}
    assert SEC not in str(low)


async def test_grants_open_schemas_to_a_team(pg_db, monkeypatch):
    await seed(pg_db)
    ctx = make_ctx(db=pg_db, admins="root")
    ctx.registry.register("service", "teams", FakeTeams({"Finance": ["newbie"]}))
    grant = {"team": "Finance", "catalog": "iceberg", "schema_name": "m"}
    ctx.registry.register("service", "workflow_rbac", FakeRbac([grant]))
    v = await store.viewer_scope(ctx, "newbie")
    assert "iceberg.m" in v.schemas and v.teams == {"Finance"}
    ins = await store.table_insights(ctx, v, ORD)
    assert not ins["restricted"] and ins["partners"][0]["partner"] == CUS
    # but the HR schema is still closed to them
    assert (await store.table_insights(ctx, v, SEC))["restricted"] is True
    monkeypatch.setenv("CONSOLE_USAGE_INSIGHTS_OPEN_SCHEMAS", "iceberg.hr")
    v2 = await store.viewer_scope(ctx, "newbie")
    assert not (await store.table_insights(ctx, v2, SEC))["restricted"]


async def test_names_and_raw_sql_only_for_admin_or_teammates(pg_db):
    await seed(pg_db)
    ctx = make_ctx(db=pg_db, admins="root")
    ctx.registry.register("service", "teams", FakeTeams({"Data": ["u1", "u3"], "Other": ["u2"]}))
    admin = await store.table_insights(ctx, await store.viewer_scope(ctx, "root"), ORD)
    assert sorted(admin["partners"][0]["team_users"]) == ["u1", "u2", "u3", "u4"]
    assert "status = 'F'" in admin["shapes"][0]["example_raw"]
    mate = await store.table_insights(ctx, await store.viewer_scope(ctx, "u1"), ORD)
    assert sorted(mate["partners"][0]["team_users"]) == ["u1", "u3"]  # u2/u4 are never named
    assert mate["shapes"][0]["example_user"] in {"u1", "u3"}
    stranger = await store.table_insights(ctx, await store.viewer_scope(ctx, "u4"), ORD)
    assert stranger["partners"][0]["team_users"] == ["u4"]  # only themselves
    assert stranger["shapes"][0].get("example_user") in (None, "u4")


async def test_join_suggestions_orientation_and_restriction(pg_db):
    await seed(pg_db)
    ctx = make_ctx(db=pg_db, admins="root")
    v = await store.viewer_scope(ctx, "u1")
    (s,) = await store.join_suggestions(ctx, v, ORD, CUS)
    assert (s["left_column"], s["right_column"], s["users"]) == ("custkey", "custkey", 4)
    out = await store.join_suggestions(ctx, await store.viewer_scope(ctx, "outsider"), ORD, CUS)
    assert out == []


async def test_ingest_once_reads_query_events_incrementally(pg_db):
    seq = await pg_db.fetchval("SELECT nextval('query_events_completed_seq')")
    await pg_db.execute(
        "INSERT INTO query_events (query_id, internal, state, user_name, sql, catalog, schema_name, tables, "
        "input_tables, source, end_time, completed_seq) VALUES ('qa', false, 'FINISHED', 'zed', %s, 'iceberg', 'm', "
        "%s, %s, 'dbt', now(), %s)", JOIN_SQL, [ORD, CUS], [ORD, CUS], seq,
    )
    ctx = make_ctx(db=pg_db)
    assert await worker.ingest_once(ctx) == 1
    assert await worker.ingest_once(ctx) == 0  # watermark advanced with the facts
    assert await watermark.get(ctx, worker.CONSUMER) == seq
    n = await pg_db.fetchval("SELECT count(*) FROM usage_insights_facts WHERE user_name = 'zed' AND kind = 'join'")
    assert n == 2

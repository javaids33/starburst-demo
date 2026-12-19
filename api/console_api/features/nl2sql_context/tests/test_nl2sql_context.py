import pytest

from console_api.features.nl2sql_context.builder import CHARS_PER_TOKEN, build_context, rank
from console_api.features.nl2sql_context.worker import process_once
from console_api.testing import FakeDb, FakeTrino, app_client, make_ctx

COLS_T = [{"name": "id", "type": "bigint", "comment": "row id"}, {"name": "amount", "type": "double", "comment": None}]


def _row(fqn, cols=None, comment=None, pop=0, sample=None):
    return {"fqn": fqn, "comment": comment, "columns": cols or COLS_T, "popularity": pop, "sample_rows": sample}


ROWS = [
    _row("iceberg.demo.t", comment="demo table", pop=3),
    _row("iceberg.sales.orders", [{"name": "order_id", "type": "bigint", "comment": "order key"}], pop=50),
    _row("iceberg.hr.employees", [{"name": "emp", "type": "varchar", "comment": None}], pop=1000),
]


def test_context_has_columns_and_comments():
    ctx, tables = build_context(ROWS, [], "rows in demo t", 6000)
    assert "CREATE TABLE iceberg.demo.t (" in ctx
    assert "id bigint" in ctx and "-- row id" in ctx and "-- demo table" in ctx
    assert set(tables) == {r["fqn"] for r in ROWS}


def test_most_relevant_first():
    ranked = rank(ROWS, "total order amount by orders")
    assert ranked[0]["fqn"] == "iceberg.sales.orders"
    ctx, tables = build_context(ROWS, [], "how many orders", 6000)
    assert tables[0] == "iceberg.sales.orders"
    assert ctx.index("iceberg.sales.orders") < ctx.index("iceberg.hr.employees")


@pytest.mark.parametrize("budget", [1, 10, 40, 100, 300])
def test_never_exceeds_budget(budget):
    many = [_row(f"c.s.t{i}", sample=[{"id": i}] * 3, comment="x" * 200) for i in range(40)]
    ctx, tables = build_context(many, [{"a": "c.s.t0", "b": "c.s.t1", "count": 5}], "t1", budget)
    assert len(ctx) <= budget * CHARS_PER_TOKEN
    assert len(tables) <= 40


def test_join_hints_for_included_only():
    joins = [
        {"a": "iceberg.demo.t", "b": "iceberg.sales.orders", "count": 4},
        {"a": "iceberg.demo.t", "b": "x.y.z", "count": 9},
    ]
    ctx, _ = build_context(ROWS, joins, "orders", 6000)
    assert "iceberg.demo.t <-> iceberg.sales.orders (4" in ctx and "x.y.z" not in ctx


def _trino(sensitive_cols=False):
    t = FakeTrino()
    t.when(r"SHOW CATALOGS", ["Catalog"], [["iceberg"], ["system"], ["broken"], ["jmx"]])
    t.when(r'FROM "broken"\.information_schema', error="boom")
    t.when(
        r'FROM "iceberg"\.information_schema\.columns',
        ["s", "t", "c", "d", "m"],
        [["demo", "t", "id", "bigint", "pk"], ["demo", "t", "ssn", "varchar", None], ["demo", "p", "x", "int", None]],
    )
    t.when(r"table_comments", ["s", "t", "c"], [["demo", "t", "demo table"]])
    t.when(r'FROM "iceberg"\."demo"\."t" LIMIT 3', ["id"], [[1], [2]])
    t.when(r'FROM "iceberg"\."demo"\."p" LIMIT 3', ["x"], [[7]])
    return t


async def test_worker_crawl_pii_and_failing_catalog():
    db = FakeDb()
    db.when(r"to_regclass", [{"to_regclass": "console_public.gov_tags_sensitive_columns"}])
    db.when(
        r"gov_tags_sensitive_columns",
        [
            {"catalog": "iceberg", "schema_name": "demo", "table_name": "t", "column_name": "ssn"},
            {"catalog": "iceberg", "schema_name": "demo", "table_name": "p", "column_name": "*"},
        ],
    )
    db.when(r"FROM usage_popularity", [{"fqn": "iceberg.demo.t", "reads_30d": 7}])
    db.when(r"unnest", [{"a": "iceberg.demo.p", "b": "iceberg.demo.t", "count": 2}])
    trino = _trino()
    res = await process_once(make_ctx(db=db, trino=trino))
    assert res["catalogs"] == ["iceberg"] and res["skipped"] == ["broken"] and res["tables"] == 2
    sqls = [c["sql"] for c in trino.calls]
    assert not any("information_schema" in s and ('"system"' in s or '"jmx"' in s) for s in sqls)
    sample_sqls = [s for s in sqls if s.endswith("LIMIT 3")]
    assert len(sample_sqls) == 1 and "ssn" not in sample_sqls[0]  # pii col omitted; sensitive table not sampled
    ups = db.calls("INSERT INTO nl2sql_context_tables")
    assert len(ups) == 2
    by_fqn = {a[0]: a for _, a in ups}
    assert '"ssn"' not in by_fqn["iceberg.demo.t"][2] and by_fqn["iceberg.demo.t"][3] == 7
    assert by_fqn["iceberg.demo.p"][4] is None
    assert len(db.calls("INSERT INTO nl2sql_context_joins")) == 1


async def test_worker_without_sensitive_view():
    db = FakeDb()
    res = await process_once(make_ctx(db=db, trino=_trino()))
    assert res["catalogs"] == ["iceberg"]


async def test_prompt_endpoint_and_service():
    db = FakeDb().when(r"FROM nl2sql_context_tables", ROWS).when(r"FROM nl2sql_context_joins", [])
    async with app_client(["nl2sql_context"], db=db) as c:
        for path in ("/api/v1/nl2sql_context/prompt", "/api/v1/nl2sql_context/prompt/"):
            r = await c.get(path, params={"question": "orders", "budget_tokens": 500})
            assert r.status_code == 200
            j = r.json()
            assert j["tables"][0] == "iceberg.sales.orders" and len(j["context"]) <= 2000
        svc = c.ctx.registry.service("nl2sql_context")
        out = await svc.prompt("demo", catalog="iceberg", schema="demo")
        assert "tables" in out
        assert (await c.get("/api/v1/nl2sql_context/prompt?budget_tokens=0")).status_code == 422
        assert (await c.post("/api/v1/nl2sql_context/refresh")).status_code in (200, 403)

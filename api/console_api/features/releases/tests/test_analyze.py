from console_api.features.releases import ddl
from console_api.features.releases.catalog import Catalog
from console_api.features.releases.planner import analyze_steps


def live():
    c = Catalog("iceberg")
    s = c.schema("sales")
    s.tables["orders"] = [("id", "bigint"), ("amount", "double")]
    s.views["v_orders"] = "SELECT id FROM iceberg.sales.orders"
    return {"iceberg": c}


def run(*sqls):
    parsed = [ddl.classify(q, "iceberg") for q in sqls]
    return analyze_steps(parsed, live())


def errors(a):
    return [f["message"] for f in a["findings"] if f["severity"] == "error"]


def test_add_column_ok_with_before_after():
    (a,) = run("ALTER TABLE iceberg.sales.orders ADD COLUMN region varchar")
    assert not errors(a) and a["exists"]
    assert a["before"] == "id bigint\namount double"
    assert a["after"].endswith("region varchar")


def test_existing_and_missing_things_are_errors():
    a, b, c, d = run(
        "ALTER TABLE iceberg.sales.orders ADD COLUMN id bigint",
        "ALTER TABLE iceberg.sales.nope ADD COLUMN x int",
        "ALTER TABLE iceberg.sales.orders DROP COLUMN ghost",
        "CREATE TABLE iceberg.sales.orders (a int)",
    )
    assert "already exists" in errors(a)[0]
    assert "does not exist" in errors(b)[0]
    assert "ghost" in errors(c)[0]
    assert "already exists" in errors(d)[0]


def test_if_exists_variants_are_clean():
    steps = run(
        "ALTER TABLE iceberg.sales.orders ADD COLUMN IF NOT EXISTS id bigint",
        "DROP TABLE IF EXISTS iceberg.sales.nope",
        "CREATE TABLE IF NOT EXISTS iceberg.sales.orders (a int)",
    )
    assert all(not errors(a) for a in steps)


def test_later_steps_see_earlier_creates_and_drops():
    a, b, c, d = run(
        "CREATE SCHEMA iceberg.fresh",
        "CREATE TABLE iceberg.fresh.t (a bigint)",
        "ALTER TABLE iceberg.fresh.t ADD COLUMN b int",
        "DROP TABLE iceberg.sales.orders",
    )
    assert not errors(a) and a["new"]
    assert not errors(b) and b["new"]
    assert not errors(c) and c["exists"]
    assert any("cannot be restored" in f["message"] for f in d["findings"])
    e = analyze_steps([ddl.classify("INSERT INTO iceberg.sales.orders VALUES (1, 2)", "iceberg")],
                      {"iceberg": Catalog("iceberg")})
    assert "does not exist" in errors(e[0])[0]


def test_view_replace_shows_old_definition_and_kind_mismatch():
    a, b = run(
        "CREATE OR REPLACE VIEW iceberg.sales.v_orders AS SELECT id, amount FROM iceberg.sales.orders",
        "DROP VIEW iceberg.sales.orders",
    )
    assert a["before"].startswith("SELECT id FROM") and a["after"].startswith("SELECT id, amount")
    assert not errors(a)
    assert "is a table" in errors(b)[0]


def test_unqualified_and_unknown_statements():
    (a,) = analyze_steps([ddl.classify("DROP TABLE orders", "iceberg")], live())
    assert "not fully qualified" in errors(a)[0]
    (g,) = run("GRANT SELECT ON iceberg.sales.orders TO bob")
    assert g["findings"][0]["severity"] == "warning"


def test_rename_column_then_use_new_name():
    a, b = run(
        "ALTER TABLE iceberg.sales.orders RENAME COLUMN amount TO total",
        "ALTER TABLE iceberg.sales.orders DROP COLUMN amount",
    )
    assert not errors(a)
    assert "amount" in errors(b)[0]

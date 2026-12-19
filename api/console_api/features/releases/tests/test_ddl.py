import pytest

from console_api.features.releases import ddl


@pytest.mark.parametrize(
    "sql, kind, obj",
    [
        ("CREATE SCHEMA IF NOT EXISTS iceberg.sales", "create_schema", "iceberg.sales"),
        ("create table iceberg.sales.t (a bigint)", "create_table", "iceberg.sales.t"),
        ('CREATE TABLE "iceberg"."sales"."T" AS SELECT 1 x', "create_table", "iceberg.sales.t"),
        ("CREATE VIEW sales.v AS SELECT 1", "create_view", "iceberg.sales.v"),
        ("CREATE OR REPLACE VIEW iceberg.sales.v AS SELECT 2", "replace_view", "iceberg.sales.v"),
        ("CREATE OR REPLACE MATERIALIZED VIEW iceberg.s.m AS SELECT 2", "replace_mv", "iceberg.s.m"),
        ("CREATE MATERIALIZED VIEW iceberg.s.m AS SELECT 2", "create_mv", "iceberg.s.m"),
        ("DROP TABLE IF EXISTS iceberg.s.t", "drop_table", "iceberg.s.t"),
        ("DROP VIEW iceberg.s.v", "drop_view", "iceberg.s.v"),
        ("DROP MATERIALIZED VIEW iceberg.s.m", "drop_mv", "iceberg.s.m"),
        ("DROP SCHEMA iceberg.s", "drop_schema", "iceberg.s"),
        ("ALTER TABLE iceberg.s.t ADD COLUMN c varchar", "add_column", "iceberg.s.t"),
        ("ALTER TABLE iceberg.s.t RENAME COLUMN a TO b", "rename_column", "iceberg.s.t"),
        ("ALTER TABLE iceberg.s.t DROP COLUMN a", "drop_column", "iceberg.s.t"),
        ("ALTER TABLE iceberg.s.t ALTER COLUMN a SET DATA TYPE bigint", "alter_column_type", "iceberg.s.t"),
        ("ALTER TABLE iceberg.s.t RENAME TO iceberg.s.u", "rename_table", "iceberg.s.t"),
        ("ALTER TABLE iceberg.s.t EXECUTE optimize", "alter_table", "iceberg.s.t"),
        ("INSERT INTO iceberg.s.t VALUES (1)", "insert", "iceberg.s.t"),
        ("DELETE FROM iceberg.s.t WHERE a = 1", "delete", "iceberg.s.t"),
        ("TRUNCATE TABLE iceberg.s.t", "truncate", "iceberg.s.t"),
        ("COMMENT ON TABLE iceberg.s.t IS 'x'", "comment", "iceberg.s.t"),
        ("GRANT SELECT ON iceberg.s.t TO x", "other", None),
    ],
)
def test_classify(sql, kind, obj):
    p = ddl.classify(sql, "iceberg")
    assert p.kind == kind
    assert p.object == obj


def test_column_details():
    p = ddl.classify("ALTER TABLE iceberg.s.t ADD COLUMN IF NOT EXISTS Foo array(varchar)", "iceberg")
    assert (p.column, p.column_type, p.if_exists) == ("foo", "array(varchar)", True)
    r = ddl.classify('ALTER TABLE iceberg.s.t RENAME COLUMN "A" TO b', "iceberg")
    assert (r.column, r.new_column) == ("a", "b")
    assert ddl.inverse_rename(r) == 'ALTER TABLE "iceberg"."s"."t" RENAME COLUMN "b" TO "a"'
    rt = ddl.classify("ALTER TABLE iceberg.s.t RENAME TO iceberg.s.u", "iceberg")
    assert rt.new_name == "iceberg.s.u"
    assert ddl.inverse_rename(rt) == 'ALTER TABLE "iceberg"."s"."u" RENAME TO "iceberg"."s"."t"'


def test_body_extraction():
    p = ddl.classify("CREATE VIEW iceberg.s.v COMMENT 'a AS b' AS\nSELECT x FROM t", "iceberg")
    assert p.body == "SELECT x FROM t"
    c = ddl.classify("CREATE TABLE iceberg.s.t (a bigint) WITH (format = 'PARQUET') AS SELECT 1 a", "iceberg")
    assert c.body == "SELECT 1 a"
    assert ddl.classify("CREATE TABLE iceberg.s.t (a bigint)", "iceberg").body is None
    assert ddl.classify("CREATE OR REPLACE VIEW iceberg.s.v AS SELECT 1", "iceberg").or_replace


def test_split_and_comments():
    text = "-- header\nCREATE SCHEMA a.b;\n/* c */ INSERT INTO a.b.t VALUES ('x;y');\n\n;"
    out = ddl.split_statements(text)
    assert len(out) == 2
    assert "'x;y'" in out[1]
    assert ddl.strip_comments("-- c\n/* d */ SELECT 1;") == "SELECT 1"


def test_unqualified_names_use_default_catalog_only_when_two_part():
    assert ddl.classify("DROP TABLE s.t", "hive").object == "hive.s.t"
    assert ddl.classify("DROP TABLE t", "hive").object == "t"  # left unresolved; planning reports it

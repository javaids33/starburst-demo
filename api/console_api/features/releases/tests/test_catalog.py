# ruff: noqa: E501
import pytest

from console_api.features.releases import catalog as c


def doc(**schemas):
    return {"catalog": "iceberg", "schemas": schemas}


def test_normalize_nested_and_flat_agree():
    nested = c.normalize(doc(s={"tables": {"t": {"columns": [{"name": "A", "type": "BIGINT"}]}},
                               "views": {"v": {"sql": "SELECT 1;"}}}))
    flat = c.normalize({"catalog": "iceberg", "objects": [
        {"fqn": "iceberg.s.t", "kind": "table", "columns": [{"name": "a", "type": "bigint"}]},
        {"fqn": "iceberg.s.v", "kind": "view", "sql": "SELECT 1"},
    ]})
    assert c.to_json(nested) == c.to_json(flat)
    assert c.to_json(nested)["format"] == c.FORMAT


@pytest.mark.parametrize("bad", [[], {"schemas": {}}, {"catalog": "x", "objects": [{"fqn": "a.b"}]},
                                  {"catalog": "x", "objects": [{"fqn": "y.b.c"}]},
                                  doc(s={"views": {"v": {}}})])
def test_normalize_rejects(bad):
    with pytest.raises(c.CatalogError):
        c.normalize(bad)


def test_diff_orders_and_scopes():
    cur = c.normalize(doc(s={"tables": {"t": {"columns": [{"name": "a", "type": "bigint"}]}},
                             "views": {"v1": {"sql": "SELECT a FROM t"}}, "old": {}}))
    tgt = c.normalize(doc(
        s={"tables": {"t": {"columns": [{"name": "a", "type": "bigint"}, {"name": "b", "type": "varchar"}]},
                      "n": {"columns": [{"name": "x", "type": "integer"}]}},
           "views": {"v1": {"sql": "SELECT a, b FROM t"}, "v2": {"sql": "SELECT * FROM v1"}}},
        fresh={"tables": {"z": {"columns": [{"name": "q", "type": "date"}]}}},
    ))
    out = c.diff(cur, tgt)
    kinds = [s.split(" (")[0].split(" AS")[0] for s in out]
    assert out[0] == 'CREATE SCHEMA "iceberg"."fresh"'
    assert out.index('ALTER TABLE "iceberg"."s"."t" ADD COLUMN "b" varchar') > out.index(
        'CREATE SCHEMA "iceberg"."fresh"')
    assert any(s.startswith('CREATE TABLE "iceberg"."s"."n"') for s in out)
    replace = next(i for i, s in enumerate(out) if s.startswith('CREATE OR REPLACE VIEW "iceberg"."s"."v1"'))
    create = next(i for i, s in enumerate(out) if s.startswith('CREATE VIEW "iceberg"."s"."v2"'))
    assert replace < create  # v2 reads v1
    assert not any("DROP" in s for s in out)
    assert kinds  # smoke


def test_diff_drops_only_when_allowed_and_no_op_when_equal():
    cur = c.normalize(doc(s={"tables": {"t": {"columns": [{"name": "a", "type": "bigint"}, {"name": "b", "type": "int"}]},
                             "gone": {"columns": []}}, "views": {"v": {"sql": "SELECT 1"}}}))
    tgt = c.normalize(doc(s={"tables": {"t": {"columns": [{"name": "a", "type": "bigint"}]}}}))
    assert c.diff(cur, tgt) == []
    out = c.diff(cur, tgt, allow_drops=True)
    assert out == ['DROP VIEW "iceberg"."s"."v"', 'ALTER TABLE "iceberg"."s"."t" DROP COLUMN "b"',
                   'DROP TABLE "iceberg"."s"."gone"']
    same = c.normalize(doc(s={"views": {"v": {"sql": "select   1 ;"}}}))
    assert c.diff(cur, same) == []  # whitespace/case differences are not changes


def test_type_change_and_catalog_mismatch():
    cur = c.normalize(doc(s={"tables": {"t": {"columns": [{"name": "a", "type": "integer"}]}}}))
    tgt = c.normalize(doc(s={"tables": {"t": {"columns": [{"name": "a", "type": "bigint"}]}}}))
    assert c.diff(cur, tgt) == ['ALTER TABLE "iceberg"."s"."t" ALTER COLUMN "a" SET DATA TYPE bigint']
    with pytest.raises(c.CatalogError):
        c.diff(cur, c.Catalog("other"))

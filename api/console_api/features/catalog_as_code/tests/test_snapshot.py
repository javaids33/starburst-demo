from __future__ import annotations

from console_api.features.catalog_as_code import snapshot as snap
from console_api.features.catalog_as_code.service import describe

CREATE_T = (
    "CREATE TABLE iceberg.demo.t (\n"
    "   id bigint,\n"
    "   name varchar\n"
    ")\n"
    "WITH (\n"
    "   format = 'PARQUET',\n"
    "   format_version = 2,\n"
    "   location = 's3://warehouse/demo/t-abc',\n"
    "   partitioning = ARRAY['month(ts)','bucket(id, 4)'],\n"
    "   sorted_by = ARRAY['id']\n"
    ")"
)


def test_parse_properties_lifts_arrays_and_numbers():
    from console_api.features.bundle_export.providers import clean_ddl

    props = snap.parse_properties(clean_ddl(CREATE_T))
    assert props == {"format": "PARQUET", "format_version": 2, "partitioning": ["month(ts)", "bucket(id, 4)"],
                     "sorted_by": ["id"]}  # location stripped by clean_ddl


def test_parse_view_body_and_security():
    v = snap.parse_view("CREATE VIEW iceberg.demo.v SECURITY DEFINER AS\nSELECT id FROM iceberg.demo.t;\n")
    assert v == {"sql": "SELECT id FROM iceberg.demo.t", "security": "DEFINER"}
    assert snap.parse_view("CREATE OR REPLACE VIEW a.b.c COMMENT 'x' AS SELECT 1")["sql"] == "SELECT 1"


def test_scope_normalisation_and_merge():
    s = snap.normalize_scope({"catalogs": ["Iceberg"], "schemas": ["iceberg.a", "hive.b"]})
    assert s == {"catalogs": ["iceberg"], "schemas": ["hive.b"]}
    assert snap.merge_covered(["iceberg.a", "iceberg.b"], {"catalogs": ["iceberg"], "schemas": []}) == ["iceberg"]
    assert snap.merge_covered(["iceberg"], {"catalogs": [], "schemas": ["iceberg.a"]}) == ["iceberg"]
    assert snap.merge_covered(["iceberg.a"], {"catalogs": [], "schemas": ["iceberg.b"]}) == ["iceberg.a", "iceberg.b"]
    assert snap.path_prefixes(s) == ["iceberg/", "hive/b/"]


def test_describe_paths():
    assert describe("iceberg/s/t.table.json") == {"name": "iceberg.s.t", "kind": "table"}
    assert describe("iceberg/s/v.view.json")["kind"] == "view"
    assert describe("iceberg/s/m.mv.json")["kind"] == "mv"
    assert describe("iceberg/s/_schema.json") == {"name": "iceberg.s", "kind": "schema"}

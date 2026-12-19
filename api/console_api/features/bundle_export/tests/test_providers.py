import pytest

from console_api.features.bundle_export.providers import (
    CommentsProvider,
    DdlProvider,
    SchemasProvider,
    clean_ddl,
)

from .conftest import SHOW_CREATE_T, SHOW_CREATE_V

SEL = {"catalogs": [], "schemas": ["iceberg.demo"]}


def test_clean_ddl_strips_location_tails_and_secrets():
    out = clean_ddl(SHOW_CREATE_T)
    assert "location" not in out and "s3://" not in out and "console:" not in out
    assert "COMMENT 'Orders'" in out and "COMMENT 'plain'" in out
    assert "format = 'PARQUET'," in out and out.rstrip().endswith("partitioning = ARRAY['id']\n);".strip("\n"))
    assert out.endswith(";\n")


def test_clean_ddl_drops_empty_with_and_secret_props():
    sql = "CREATE TABLE a.b.c (\n   x int\n)\nWITH (\n   location = 's3://x',\n   s3_secret_key = 'XXX'\n)"
    assert clean_ddl(sql) == "CREATE TABLE a.b.c (\n   x int\n);\n"
    assert "XXX" not in clean_ddl(sql.replace("   location = 's3://x',\n", "   format = 'ORC',\n"))


def test_clean_ddl_view_untouched_and_empty_comment_removed():
    assert clean_ddl(SHOW_CREATE_V) == SHOW_CREATE_V + ";\n"
    out = clean_ddl("CREATE TABLE a.b.c (\n   x int COMMENT '[console:{\"a\":1}]'\n)")
    assert "COMMENT" not in out


async def test_schemas_ddl_comments_export(ctx):
    s = await SchemasProvider().export(ctx, SEL)
    assert [(f.path, f.content) for f in s] == [
        ("schemas/iceberg/demo.sql", b"CREATE SCHEMA IF NOT EXISTS iceberg.demo;\n")
    ]
    d = {f.path: f.content.decode() for f in await DdlProvider().export(ctx, SEL)}
    # managed_mv objects and $-metadata tables are excluded
    assert sorted(d) == ["ddl/iceberg/demo/t.sql", "ddl/iceberg/demo/v.sql"]
    assert "s3://" not in d["ddl/iceberg/demo/t.sql"]
    c = {f.path: f.content.decode() for f in await CommentsProvider().export(ctx, SEL)}
    assert list(c) == ["comments/iceberg/demo/t.sql"]
    assert c["comments/iceberg/demo/t.sql"] == (
        "COMMENT ON TABLE iceberg.demo.t IS 'Orders';\n"
        "COMMENT ON COLUMN iceberg.demo.t.\"id\" IS 'the id';\n"
        "COMMENT ON COLUMN iceberg.demo.t.\"name\" IS 'it''s plain';\n"
    )


async def test_catalog_selection_expands_schemas(ctx):
    files = await SchemasProvider().export(ctx, {"catalogs": ["iceberg"]})
    assert [f.path for f in files] == ["schemas/iceberg/demo.sql"]


async def test_bad_schema_ref(ctx):
    with pytest.raises(ValueError):
        await SchemasProvider().export(ctx, {"schemas": ["nodot"]})


async def test_include_schemas_false_limits_catalogs_to_definitions(ctx):
    from console_api.features.bundle_export import service

    sel = service._clean_selection({"catalogs": ["iceberg"], "include_schemas": False,
                                    "objects": {"jobs": ["nightly"]}})
    assert sel["catalogs"] == ["iceberg"] and sel["jobs"] == ["nightly"] and "objects" not in sel
    assert await DdlProvider().export(ctx, service._selection_for("ddl", sel)) == []
    assert service._selection_for("catalogs", sel)["catalogs"] == ["iceberg"]
    full = service._clean_selection({"catalogs": ["iceberg"]})
    assert [f.path for f in await SchemasProvider().export(ctx, service._selection_for("schemas", full))]

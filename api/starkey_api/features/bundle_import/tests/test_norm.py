# ruff: noqa: E501
from starkey_api.features.bundle_import.norm import normalize_ddl, parse_comment


def test_normalize_ignores_case_whitespace_location_and_tails():
    a = "CREATE TABLE a.b.t (\n   id bigint COMMENT 'x [starkey:{\"pii\":\"no\"}]'\n)\nWITH (\n   format = 'PARQUET',\n   location = 's3://w/t-1'\n)"
    b = "create table a.b.t (id BIGINT comment 'x')  with (format = 'PARQUET');"
    assert normalize_ddl(a) == normalize_ddl(b)
    assert normalize_ddl("select 'A'") != normalize_ddl("select 'a'")  # literals stay case sensitive


def test_parse_comment():
    assert parse_comment("COMMENT ON TABLE a.b.t IS 'it''s'") == ("table", ["a", "b", "t"], "it's")
    assert parse_comment("COMMENT ON COLUMN a.b.t.\"Id\" IS 'x'") == ("column", ["a", "b", "t", "id"], "x")
    assert parse_comment("CREATE TABLE x") is None

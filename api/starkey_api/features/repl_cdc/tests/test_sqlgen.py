from __future__ import annotations

import pytest

from starkey_api.features.repl_cdc import connect, sqlgen

from .conftest import JOB, TOPIC, TOPIC_REF

WINDOW = ("(_partition_id = 0 AND _partition_offset > 4 AND _partition_offset <= 9) OR "
          "(_partition_id = 1 AND _partition_offset > -1 AND _partition_offset <= 2)")

EXPECTED_MERGE = (
    'MERGE INTO "iceberg"."cdc"."orders" t USING (SELECT "__pk0" AS "order_id", CAST(coalesce(json_extract_scalar('
    '"__row", \'$["status"]\'), json_format(json_extract("__row", \'$["status"]\'))) AS varchar) AS "status", '
    '"__op" AS "__op" FROM (SELECT k.*, row_number() OVER (PARTITION BY "__pk0" ORDER BY "__offset" DESC, '
    '"__partition" DESC) AS "__rn" FROM (SELECT e.*, CAST(coalesce(json_extract_scalar("__row", \'$["order_id"]\'), '
    'json_extract_scalar("__key", \'$["order_id"]\')) AS integer) AS "__pk0" FROM (SELECT "__partition", '
    '"__offset", "__key", json_extract_scalar("__env", \'$.op\') AS "__op", CASE WHEN json_extract_scalar("__env", '
    '\'$.op\') = \'d\' THEN json_extract("__env", \'$.before\') ELSE json_extract("__env", \'$.after\') END AS '
    '"__row" FROM (SELECT _partition_id AS "__partition", _partition_offset AS "__offset", coalesce(json_extract('
    '_message, \'$.payload\'), json_extract(_message, \'$\')) AS "__env", coalesce(json_extract(_key, '
    '\'$.payload\'), json_extract(_key, \'$\')) AS "__key" FROM "repl_cdc"."default"."shop.public.orders" WHERE '
    + WINDOW + ') r) e WHERE "__op" IN (\'c\', \'r\', \'u\', \'d\')) k WHERE "__pk0" IS NOT NULL) d WHERE '
    '"__rn" = 1) s ON t."order_id" = s."order_id" WHEN MATCHED AND s."__op" = \'d\' THEN DELETE '
    'WHEN MATCHED THEN UPDATE SET "status" = s."status" WHEN NOT MATCHED AND s."__op" <> \'d\' THEN INSERT '
    '("order_id", "status") VALUES (s."order_id", s."status")'
)


def test_topic_table_naming() -> None:
    assert sqlgen.topic_table_parts("shop.public.orders") == ("default", "shop.public.orders")
    assert sqlgen.topic_table_parts("plain") == ("default", "plain")
    assert sqlgen.topic_table_parts("probe.single") == ("probe", "single")
    assert sqlgen.topic_ref("repl_cdc", TOPIC) == TOPIC_REF
    assert sqlgen.quote_name('a"b') == '"a""b"'
    assert sqlgen.TOPIC_RE.match("shop.public.orders") and not sqlgen.TOPIC_RE.match("Bad Topic")


def test_offset_predicates() -> None:
    assert sqlgen.pending_predicate({}) == "TRUE"
    assert sqlgen.pending_predicate({1: 7, 0: 4}) == (
        "(_partition_id = 0 AND _partition_offset > 4) OR (_partition_id = 1 AND _partition_offset > 7) "
        "OR _partition_id NOT IN (0, 1)")
    assert sqlgen.window_predicate({0: 4}, {0: 9, 1: 2}) == WINDOW
    assert sqlgen.window_predicate({0: 4}, {}) == "FALSE"
    assert sqlgen.probe_sql(TOPIC, "repl_cdc", {0: 4}) == (
        "SELECT _partition_id, max(_partition_offset), min(_partition_offset), count(*), min(_timestamp) "
        f"FROM {TOPIC_REF} WHERE (_partition_id = 0 AND _partition_offset > 4) OR _partition_id NOT IN (0) "
        "GROUP BY _partition_id ORDER BY _partition_id")


def test_batch_upper_caps() -> None:
    rows = [[0, 500, 11, 490, None], [1, 30, 20, 11, None]]
    assert sqlgen.batch_upper({0: 10}, rows, 100000) == {0: 500, 1: 30}
    # capped: partition 0 from stored 10, partition 1 (never seen) from its first pending offset 20
    assert sqlgen.batch_upper({0: 10}, rows, 5) == {0: 15, 1: 24}


def test_merge_sql_exact() -> None:
    sql = sqlgen.merge_sql(sqlgen.target_ref("iceberg.cdc.orders"), TOPIC, "repl_cdc",
                           [("order_id", "integer"), ("status", "varchar")], ["order_id"],
                           sqlgen.window_predicate({0: 4}, {0: 9, 1: 2}))
    assert sql == EXPECTED_MERGE


def test_merge_sql_composite_key_only_pk_columns() -> None:
    sql = sqlgen.merge_sql('"i"."s"."t"', "t1", "c", [("a", "bigint"), ("b", "varchar")], ["a", "b"], "TRUE")
    assert 'PARTITION BY "__pk0", "__pk1"' in sql
    assert 'ON t."a" = s."a" AND t."b" = s."b"' in sql
    assert "WHEN MATCHED THEN UPDATE" not in sql  # nothing to update when every column is a key
    assert 'WHEN MATCHED AND s."__op" = \'d\' THEN DELETE WHEN NOT MATCHED' in sql
    with pytest.raises(ValueError):
        sqlgen.merge_sql('"i"."s"."t"', "t1", "c", [("a", "bigint")], ["missing"], "TRUE")


@pytest.mark.parametrize(("dtype", "needle"), [
    ("integer", "CAST(v AS integer)"),
    ("decimal(10,2)", "CAST(v AS decimal(10,2))"),
    ("boolean", "CAST(v AS boolean)"),
    ("varchar(20)", "CAST(coalesce(v, json_format(j)) AS varchar(20))"),
    ("date", "date_add('day', CAST(v AS bigint), DATE '1970-01-01')"),
    ("timestamp(6) with time zone", "from_iso8601_timestamp_nanos(v)"),
    ("timestamp(6)", "AT TIME ZONE 'UTC' AS timestamp(6)"),
    ("time(3)", "date_add('millisecond', CAST(v AS bigint), TIME '00:00:00.000')"),
    ("varbinary", "from_base64(v)"),
    ("uuid", "CAST(v AS uuid)"),
    ("json", "coalesce(try(json_parse(v)), j)"),
    ("array(integer)", "CAST(j AS array(integer))"),
])
def test_decode_types(dtype: str, needle: str) -> None:
    assert needle in sqlgen.decode_expr("v", "j", dtype)


def test_decode_rejects_odd_types_and_columns() -> None:
    with pytest.raises(ValueError):
        sqlgen.decode_expr("v", "j", "varchar'); DROP TABLE x; --")
    with pytest.raises(ValueError):
        sqlgen.merge_sql('"i"."s"."t"', "t1", "c", [("a", "bigint"), ('b"]', "varchar")], ["a"], "TRUE")


def test_target_and_create_sql() -> None:
    assert sqlgen.target_ref("Iceberg.CDC.orders") == '"iceberg"."cdc"."orders"'
    with pytest.raises(ValueError):
        sqlgen.target_ref("cdc.orders")
    assert sqlgen.create_target_sql("iceberg.cdc.orders", "src_pg.public.orders") == (
        'CREATE TABLE "iceberg"."cdc"."orders" WITH (format_version = 2) AS SELECT * FROM '
        '"src_pg"."public"."orders" WITH NO DATA')
    assert sqlgen.topic_exists_sql("repl_cdc", TOPIC) == (
        "SELECT 1 FROM \"repl_cdc\".information_schema.tables WHERE table_schema = 'default' "
        "AND table_name = 'shop.public.orders'")


def test_connector_config(cfg: object) -> None:
    job = {**JOB, "id": 7, "connector_config": {"snapshot.mode": "never", "database.password": "x"}}
    c = connect.build_config(job, cfg)  # type: ignore[arg-type]
    assert c["topic.prefix"] == "shop" and c["table.include.list"] == "public.orders"
    assert c["slot.name"] == c["publication.name"] == "starkey_cdc_7"
    assert c["snapshot.mode"] == "never"  # override applied
    assert c["database.password"] == "starkey"  # secret overrides ignored, env/default wins
    assert c["decimal.handling.mode"] == "string" and c["time.precision.mode"] == "connect"
    assert "transforms" not in c
    routed = connect.build_config({**job, "topic": "orders_changes"}, cfg)  # type: ignore[arg-type]
    assert routed["transforms.route.replacement"] == "orders_changes"
    assert routed["transforms.route.regex"] == r"starkey_cdc_7\.public\.orders"
    assert connect.produces_topic({"topic.prefix": "shop", "table.include.list": "public.customers,public.orders"},
                                  TOPIC)
    assert not connect.produces_topic({"topic.prefix": "other", "table.include.list": "public.orders"}, TOPIC)
    assert connect.produces_topic(routed, "orders_changes")
    with pytest.raises(connect.ConnectError):
        connect.build_config({**job, "source_table": None}, cfg)  # type: ignore[arg-type]

import json

import pytest

from starkey_api.core.event_mapping import map_event, parse_output_table
from starkey_api.testing.events import FIXTURE_NAMES, load_fixture, make_trino_event
from tests_events.evhelpers import make_settings

S = make_settings()


@pytest.mark.parametrize("name", FIXTURE_NAMES)
def test_every_fixture_maps(name):
    body = load_fixture(name)
    ev = map_event(body, S)
    assert ev is not None
    row = ev.row
    assert ev.kind == ("completed" if "statistics" in body else "created")
    assert row["query_id"] == body["metadata"]["queryId"]
    assert row["fingerprint"] and row["env"] == "dev" and row["user_name"]
    assert row["create_time"] is not None
    json.dumps({k: v for k, v in row.items() if not k.endswith("_time")})  # jsonable


def test_select_fixture_values():
    ev = map_event(load_fixture("completed_select"), S)
    assert ev.row["state"] == "FINISHED" and ev.row["wall_s"] > 0 and ev.row["end_time"] > ev.row["create_time"]
    assert ev.row["tables"] == ["tpch.tiny.nation"] and ev.row["catalogs"] == ["tpch"]
    assert ev.plan and ev.plan["plan"]
    created = map_event(load_fixture("created_select"), S)
    assert created.row["state"] == "QUEUED" and created.row["wall_s"] is None and created.plan is None


def test_insert_fixture_io_and_lineage():
    row = map_event(load_fixture("completed_insert"), S).row
    assert row["output_table"] == "iceberg.scratch_api_events.t2" and row["output_table_source"] == "io"
    assert row["io_inputs"][0]["snapshotId"] == 8363876249244161380
    assert row["input_tables"] == ["iceberg.scratch_api_events.t"]
    cols = {c["column"]: c["sources"] for c in row["column_lineage"]["columns"]}
    assert cols["id"] == [{"table": "iceberg.scratch_api_events.t", "column": "id"}]
    assert row["written_rows"] == 1


def test_failed_analysis_parses_output_table():
    row = map_event(load_fixture("completed_failed_analysis"), S).row
    assert row["state"] == "FAILED" and row["error_type"] == "USER_ERROR" and row["error_code"] == "COLUMN_NOT_FOUND"
    assert row["output_table"] == "iceberg.scratch_api_events.t2" and row["output_table_source"] == "parsed"
    assert row["tables"] == [] and "nosuchcol" in row["failure_message"]


def test_failed_runtime_keeps_io_output():
    row = map_event(load_fixture("completed_failed_runtime"), S).row
    assert row["error_code"] == "DIVISION_BY_ZERO"
    assert row["output_table"] == "iceberg.scratch_api_events.t2" and row["output_table_source"] == "io"


def test_meta_read_strips_suffix():
    row = map_event(load_fixture("completed_meta_read"), S).row
    assert row["tables"] == ["iceberg.scratch_api_events.t"]
    assert row["meta_tables"] == ["iceberg.scratch_api_events.t$snapshots"]
    assert row["input_tables"] == ["iceberg.scratch_api_events.t"]


def test_drop_and_internal_sources():
    assert map_event(make_trino_event(source="starkey-healthcheck"), S) is None
    assert map_event(make_trino_event(source="starkey-internal-crawl"), S).row["internal"] is True
    assert map_event(make_trino_event(source="starkey-jobs"), S).row["internal"] is False
    assert map_event(make_trino_event(source=None), S).row["internal"] is False


def test_env_mapping_and_header():
    prod = make_trino_event(environment="starkey_prod")
    assert map_event(prod, S).row["env"] == "prod"
    assert map_event(prod, S, env_header="staging").row["env"] == "staging"
    assert map_event(make_trino_event(environment="mystery"), S).row["env"] == "dev"


@pytest.mark.parametrize(
    "sql,qt,expected",
    [
        ("INSERT INTO t1 SELECT 1", "INSERT", "iceberg.demo.t1"),
        ("insert into x.y.t (a) values (1)", "INSERT", "x.y.t"),
        ("CREATE TABLE s2.t AS SELECT 1", "DATA_DEFINITION", "iceberg.s2.t"),
        ("MERGE INTO m USING s ON m.a = s.a WHEN MATCHED THEN DELETE", "MERGE", "iceberg.demo.m"),
        ("UPDATE u SET a = 1", "UPDATE", "iceberg.demo.u"),
        ("DELETE FROM d WHERE a = 1", "DELETE", "iceberg.demo.d"),
        ("SELECT 1", "SELECT", None),
    ],
)
def test_parse_output_table(sql, qt, expected):
    ev = map_event(make_trino_event(sql=sql, query_type=qt, failure=("X", "USER_ERROR", "m")), S)
    assert ev.row["output_table"] == expected
    assert parse_output_table(sql, "iceberg", "demo") == (expected if qt != "SELECT" else None)


def test_plan_storage_threshold_and_flag():
    ev = make_trino_event(wall_s=0.5)
    assert map_event(ev, make_settings(store_plans=False)).plan is None
    assert map_event(ev, make_settings(store_plans_min_wall_s=1.0)).plan is None
    assert map_event(ev, make_settings(store_plans_min_wall_s=0.1)).plan is not None


def test_plan_truncated_to_2mb():
    ev = make_trino_event(plan="x" * (3 * 1024 * 1024))
    assert len(map_event(ev, S).plan["plan"]) == 2 * 1024 * 1024


def test_mapping_uses_settings_drop_list():
    s = make_settings(ingest_drop_sources="a, b")
    assert map_event(make_trino_event(source="b"), s) is None

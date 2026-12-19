"""Unit tests for direct-connection pushdown detection (recorded Trino 484 EXPLAIN outputs) and the load rollup."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from console_api.features.connector_health import direct
from console_api.testing import FakeDb, FakeTrino, app_client, make_ctx

FIX = Path(__file__).parent / "fixtures"


def plan(name: str) -> str:
    return (FIX / f"{name}.txt").read_text(encoding="utf-8")


def scan(name: str, catalog: str = "postgres") -> dict:
    res = direct.analyze_plan(plan(name), catalog)
    assert len(res["scans"]) >= 1, res
    return res


def test_pushed_filter_has_constraint_in_table_handle():
    r = scan("filter_pushed")
    assert r["scans"][0]["filter"] == "pushed"
    assert r["status"] == "pushed" and r["issues"] == []


def test_residual_filter_is_scanfilter_predicate():
    r = scan("filter_residual")
    assert r["scans"][0]["filter"] == "residual"
    assert r["status"] == "unpushed_filter"
    assert "incidents_incidents" in r["scans"][0]["table"]


def test_aggregation_above_scan_is_unpushed():
    r = scan("agg_unpushed_groupby")
    assert r["scans"][0]["aggregation"] == "residual"
    assert r["status"] == "unpushed_aggregation"


def test_aggregation_inside_table_handle_is_pushed():
    for name in ("agg_pushed_global", "filter_agg_pushed"):
        r = scan(name)
        assert r["scans"][0]["aggregation"] == "pushed", name
        assert r["status"] == "pushed", name
    # the WHERE travelled inside the generated source query as well
    assert scan("filter_agg_pushed")["scans"][0]["filter"] == "pushed"


def test_no_predicate_is_full_scan():
    r = scan("full_scan")
    assert r["scans"][0]["filter"] == "none" and r["status"] == "full_scan"


def test_limit_and_topn_pushdown_are_not_full_scans():
    assert scan("limit_pushed")["scans"][0]["limit"] == "pushed"
    assert scan("limit_pushed")["status"] == "pushed"
    t = scan("topn")["scans"][0]
    assert t["limit"] == "pushed"


def test_dynamic_filter_alone_does_not_count_as_a_filter_or_a_pushdown():
    r = direct.analyze_plan(plan("join_unpushed"), "postgres")
    assert len(r["scans"]) == 2
    assert all(s["filter"] == "none" for s in r["scans"])
    assert "unpushed_join" in r["issues"] and "unpushed_aggregation" in r["issues"]
    assert r["status"] == "unpushed_aggregation" or r["status"] == "unpushed_join"


def test_other_catalogs_and_metadata_scans_are_ignored():
    assert direct.analyze_plan(plan("filter_residual"), "iceberg")["status"] == "no_scan"
    # information_schema scans of the connector itself are not source-data scans
    assert direct.analyze_plan(plan("iceberg_scan"), "iceberg")["status"] == "no_scan"


def test_partial_pushdown_when_a_conjunct_stays_in_trino():
    text = (
        "Fragment 0 [SOURCE]\n"
        "    Output[columnNames = [a]]\n"
        "    └─ ScanFilter[table = pg:s.t s.s.t constraint on [region], filterPredicate = (lower(note) = 'x')]\n"
        "           Layout: [a:bigint]\n"
    )
    r = direct.analyze_plan(text, "pg")
    assert r["scans"][0]["filter"] == "partial" and r["status"] == "unpushed_filter"


def test_filter_node_above_scan_is_residual():
    text = (
        "Fragment 0 [SOURCE]\n"
        "    Output[columnNames = [a]]\n"
        "    └─ FilterProject[filterPredicate = (a > 1)]\n"
        "       └─ TableScan[table = pg:s.t s.s.t]\n"
        "              Layout: [a:bigint]\n"
    )
    r = direct.analyze_plan(text, "pg")
    assert r["scans"][0]["filter"] == "residual"


def test_suggestions_are_plain_language_per_issue():
    heavy = [
        {
            "rows": 5_000_000,
            "shape_rows": 5_000_000,
            "repeats": 1,
            "pushdown": direct.analyze_plan(plan("filter_residual"), "postgres"),
        },
        {
            "rows": 200_000,
            "shape_rows": 1_200_000,
            "repeats": 6,
            "pushdown": direct.analyze_plan(plan("full_scan"), "postgres"),
        },
        {
            "rows": 10,
            "shape_rows": 10,
            "repeats": 1,
            "pushdown": direct.analyze_plan(plan("agg_unpushed_groupby"), "postgres"),
        },
    ]
    teams = [{"team": "marketing", "rows": 7_000_000, "queries": 9}, {"team": "x", "rows": 100, "queries": 1}]
    out = direct.suggest(
        "postgres", {"queries": 10, "rows": 7_000_100}, heavy, teams, [{"tool": "superset", "rows": 7_000_000}]
    )
    kinds = [s["kind"] for s in out]
    assert kinds[:3] == ["unpushed_filter", "full_scan", "unpushed_aggregation"]
    assert {"repeated", "team_dominant", "tool_dominant"} <= set(kinds)
    text = " ".join(s["text"] for s in out)
    assert "indexed column" in text and "Iceberg" in text and "resource group" in text


def test_suggestions_ok_and_idle():
    ok = direct.suggest(
        "pg",
        {"queries": 3, "rows": 30},
        [{"rows": 10, "repeats": 1, "pushdown": direct.analyze_plan(plan("filter_pushed"), "postgres")}],
        [],
        [],
    )
    assert ok[0]["kind"] == "ok"
    assert direct.suggest("pg", {"queries": 0, "rows": 0}, [], [], [])[0]["kind"] == "idle"


def test_tool_of_prefers_source_then_user_agent():
    assert direct.tool_of("tableau", None) == "tableau"
    assert direct.tool_of("", "Trino JDBC/484") == "Trino JDBC"
    assert direct.tool_of(None, None) == "unknown"


def test_fold_load_groups_by_team_and_tool():
    rows = [
        {
            "cat": "pg",
            "user_name": "a",
            "source": "tableau",
            "client_tags": ["team:fin"],
            "queries": 2,
            "rows": 100,
            "bytes": 10,
        },
        {
            "cat": "pg",
            "user_name": "b",
            "source": "tableau",
            "client_tags": ["team:fin"],
            "queries": 1,
            "rows": 50,
            "bytes": 5,
        },
        {"cat": "pg", "user_name": "c", "source": "dbt", "client_tags": [], "queries": 4, "rows": 1000, "bytes": 99},
    ]
    res = direct.fold_load(rows, lambda **kw: "fin" if "team:fin" in kw["client_tags"] else "Unassigned")["pg"]
    assert [(t["team"], t["rows"], t["queries"]) for t in res["teams"]] == [("Unassigned", 1000, 4), ("fin", 150, 3)]
    assert [(t["tool"], t["rows"]) for t in res["tools"]] == [("dbt", 1000), ("tableau", 150)]


def test_explainable_skips_metadata_and_oversized_statements():
    assert direct.explainable({"sql": "select 1", "query_type": "SELECT"})
    assert not direct.explainable({"sql": "SHOW SCHEMAS FROM pg", "query_type": "DESCRIBE"})
    assert not direct.explainable({"sql": "select " + "x" * 5000, "query_type": "SELECT"})


@pytest.mark.asyncio
async def test_pushdown_for_explains_once_and_caches():
    direct._mem_cache.clear()
    trino = FakeTrino().when(r"^EXPLAIN", columns=["Query Plan"], rows=[[plan("filter_residual")]])
    ctx = make_ctx(db=FakeDb(), trino=trino)
    a = await direct.pushdown_for(ctx, "postgres", "select * from t where lower(x)='a'", None, None)
    b = await direct.pushdown_for(ctx, "postgres", "select * from t where lower(x)='a'", None, None)
    assert a["status"] == "unpushed_filter" and b["cached"] is True
    explains = [c for c in trino.calls if c["sql"].startswith("EXPLAIN")]
    assert len(explains) == 1 and explains[0]["source"] == "console-internal"


@pytest.mark.asyncio
async def test_pushdown_for_failure_is_unavailable_not_cached():
    direct._mem_cache.clear()
    trino = FakeTrino().when(r"^EXPLAIN", error="Table 'postgres.s.gone' does not exist")
    ctx = make_ctx(db=FakeDb(), trino=trino)
    r = await direct.pushdown_for(ctx, "postgres", "select * from gone", None, None)
    assert r["status"] == "unavailable" and "does not exist" in r["error"]
    assert not direct._mem_cache


@pytest.mark.asyncio
async def test_direct_api_end_to_end_with_fakes():
    direct._mem_cache.clear()
    direct._catalog_cache = None
    now = datetime.now(UTC)
    db = FakeDb()
    db.when(
        r"SELECT cat, count\(DISTINCT query_id\) AS queries, sum\(rows\)",
        [{"cat": "postgres", "queries": 3, "rows": 400_000, "bytes": 9_000}],
    )
    db.when(
        r"GROUP BY cat, user_name, source",
        [
            {
                "cat": "postgres",
                "user_name": "alice",
                "source": "tableau",
                "user_agent": None,
                "client_tags": [],
                "client_info": None,
                "groups": [],
                "queries": 3,
                "rows": 400_000,
                "bytes": 9_000,
            }
        ],
    )
    db.when(
        r"WITH x AS .*per_q AS",
        [
            {
                "cat": "postgres",
                "query_id": "q1",
                "user_name": "alice",
                "source": "tableau",
                "user_agent": None,
                "client_tags": [],
                "groups": [],
                "client_info": None,
                "sql": "select * from postgres.s.t where lower(a)='x'",
                "query_type": "SELECT",
                "fingerprint": "f1",
                "session_catalog": None,
                "schema_name": None,
                "wall_s": 2.0,
                "output_rows": 10,
                "end_time": now,
                "rows": 400_000,
                "bytes": 9_000,
                "rn": 1,
                "repeats": 3,
                "shape_rows": 400_000,
            }
        ],
    )
    trino = (
        FakeTrino()
        .when(
            r"system\.metadata\.catalogs",
            columns=["catalog_name", "connector_name"],
            rows=[["postgres", "postgresql"], ["iceberg", "iceberg"], ["src_mysql", "mysql"]],
        )
        .when(r"^EXPLAIN", columns=["Query Plan"], rows=[[plan("filter_residual")]])
    )
    async with app_client(["connector_health"], db=db, trino=trino, user="alice") as c:
        r = await c.get("/api/v1/connector_health/direct", params={"minutes": 60})
        assert r.status_code == 200
        body = r.json()
        assert [i["catalog"] for i in body["items"]] == ["postgres", "src_mysql"]  # iceberg is not JDBC
        pg = body["items"][0]
        assert pg["rows"] == 400_000 and pg["queries"] == 3
        assert pg["tools"][0]["tool"] == "tableau" and pg["teams"][0]["team"] == "Unassigned"
        assert pg["heaviest"][0]["pushdown"]["status"] == "unpushed_filter"
        assert pg["pushdown_summary"]["unpushed"] == 1
        assert pg["suggestions"][0]["kind"] == "unpushed_filter"
        mysql = body["items"][1]
        assert mysql["queries"] == 0 and mysql["suggestions"][0]["kind"] == "idle"

        one = await c.get("/api/v1/connector_health/direct/postgres")
        assert one.status_code == 200 and one.json()["catalog"] == "postgres"
        assert (await c.get("/api/v1/connector_health/direct/iceberg")).status_code == 404

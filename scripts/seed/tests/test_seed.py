"""Unit tests (no Trino needed) and integration tests (shared stack) for the demo seeders.

Run unit tests:        python -m pytest -q -m "not integration"   (from scripts/seed/tests or with this path)
Run integration tests: python -m pytest -q -m integration         (needs trino-console-trino-1 up)
"""

from __future__ import annotations

import json

import common
import httpx
import pytest
import reset
import seed_graph
import seed_warehouse
from common import Trino, TrinoError, fqn, quote_literal, split_statements

GRAPH_DIR = common.GRAPH_DIR


# ---------------------------------------------------------------- common.py


def test_fqn_is_lowercase_dot_joined_and_rejects_non_identifiers():
    assert fqn("iceberg", "stg", "stg_orders") == "iceberg.stg.stg_orders"
    assert fqn("iceberg", "marts") == "iceberg.marts"
    with pytest.raises(ValueError):
        fqn("iceberg", "Stg", "x")
    with pytest.raises(ValueError):
        fqn("iceberg", "stg", "x; drop")


def test_quote_literal_doubles_single_quotes():
    assert quote_literal("it's") == "'it''s'"


def test_split_statements_keeps_directives_and_ignores_semicolons_in_literals():
    text = (
        "-- refresh: 0 2 * * *\n"
        "CREATE TABLE a.b.c__v1 AS SELECT 'x;y' AS v FROM t;\n"
        "-- a plain comment with an apostrophe: don't split\n"
        "COMMENT ON VIEW a.b.c IS 'one; two';\n"
    )
    stmts = split_statements(text)
    assert len(stmts) == 2
    assert stmts[0].comments == ("refresh: 0 2 * * *",)
    assert "'x;y'" in stmts[0].sql
    assert stmts[1].sql.endswith("'one; two'")
    assert stmts[1].comments == ("a plain comment with an apostrophe: don't split",)


def test_split_statements_rejects_unterminated_statement():
    with pytest.raises(ValueError):
        split_statements("SELECT 1")


def _mock_trino(handler) -> Trino:
    client = httpx.Client(
        base_url="http://trino.test", transport=httpx.MockTransport(handler)
    )
    return Trino(client=client)


def test_trino_client_follows_nexturi_and_sends_seed_identity():
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "columns": [{"name": "n"}],
                    "data": [[1]],
                    "nextUri": "http://trino.test/v1/statement/next/1",
                },
            )
        if request.url.path.endswith("/next/1"):
            return httpx.Response(
                200,
                json={
                    "data": [[2]],
                    "nextUri": "http://trino.test/v1/statement/next/2",
                },
            )
        return httpx.Response(200, json={"data": [[3]]})

    with _mock_trino(handler) as trino:
        res = trino.execute("SELECT n FROM t")
    assert res.columns == ["n"]
    assert res.rows == [[1], [2], [3]]
    assert seen_headers[0]["x-trino-user"] == "seed"
    assert seen_headers[0]["x-trino-source"] == "console-internal"


def test_trino_client_raises_on_query_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "error": {"message": "Table not found", "errorName": "TABLE_NOT_FOUND"}
            },
        )

    with (
        _mock_trino(handler) as trino,
        pytest.raises(TrinoError, match="TABLE_NOT_FOUND"),
    ):
        trino.execute("SELECT * FROM nope")


def test_trino_client_retries_gateway_errors(monkeypatch):
    monkeypatch.setattr(common.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"columns": [{"name": "x"}], "data": [[7]]})

    with _mock_trino(handler) as trino:
        assert trino.scalar("SELECT 7") == 7
    assert calls["n"] == 2


# ---------------------------------------------------------------- seed_warehouse.py


def _full_state(scale: str = "tiny") -> seed_warehouse.State:
    """A state where every warehouse object exists with its desired comments."""
    state = seed_warehouse.State(schemas={"tpch_raw", "tpcds_raw"})
    state.tables = {
        "tpch_raw": {
            t: "BASE TABLE"
            for t in seed_warehouse.TPCH_TABLES + (seed_warehouse.EVENTS_TABLE,)
        },
        "tpcds_raw": {t: "BASE TABLE" for t in seed_warehouse.TPCDS_TABLES},
    }
    for (schema, table), text in seed_warehouse.TABLE_COMMENTS.items():
        state.table_comments[(schema, table)] = text.replace("<scale>", scale)
    for key, cols in seed_warehouse.COLUMN_COMMENTS.items():
        state.column_comments[key] = dict(cols)
    return state


def test_warehouse_plan_is_empty_when_everything_is_seeded():
    assert seed_warehouse.plan_warehouse(_full_state(), "tiny") == []


def test_warehouse_plan_from_empty_creates_every_object_and_three_event_batches():
    steps = seed_warehouse.plan_warehouse(seed_warehouse.State(), "tiny")
    sqls = [s.sql for s in steps]
    assert (
        sum(
            s.startswith("CREATE TABLE iceberg.tpch_raw.")
            and " AS SELECT * FROM tpch.tiny." in s
            for s in sqls
        )
        == 8
    )
    assert (
        sum(
            s.startswith("CREATE TABLE iceberg.tpcds_raw.")
            and " AS SELECT * FROM tpcds.tiny." in s
            for s in sqls
        )
        == 5
    )
    assert (
        sum(s.startswith("INSERT INTO iceberg.tpch_raw.orders_events") for s in sqls)
        == 3
    )
    assert (
        "CREATE SCHEMA iceberg.tpch_raw" in sqls
        and "CREATE SCHEMA iceberg.tpcds_raw" in sqls
    )
    assert "ALTER TABLE iceberg.tpch_raw.lineitem EXECUTE optimize" in sqls
    assert any(
        s.startswith("COMMENT ON TABLE iceberg.tpch_raw.orders IS") for s in sqls
    )


def test_warehouse_plan_only_creates_what_is_missing():
    state = _full_state()
    del state.tables["tpch_raw"]["region"]
    steps = seed_warehouse.plan_warehouse(state, "tiny")
    creates = [s.sql for s in steps if s.sql.startswith("CREATE TABLE")]
    assert creates == [
        "CREATE TABLE iceberg.tpch_raw.region AS SELECT * FROM tpch.tiny.region"
    ]
    assert not any(s.startswith("ALTER TABLE") for s in (s.sql for s in steps))


def test_warehouse_plan_reapplies_stale_comment_only():
    state = _full_state()
    state.table_comments[("tpch_raw", "orders")] = "stale"
    sqls = [s.sql for s in seed_warehouse.plan_warehouse(state, "tiny")]
    assert len(sqls) == 1 and sqls[0].startswith(
        "COMMENT ON TABLE iceberg.tpch_raw.orders IS"
    )


def test_warehouse_rejects_unknown_scale():
    with pytest.raises(ValueError):
        seed_warehouse.plan_warehouse(seed_warehouse.State(), "sf1000")


def test_warehouse_comments_use_the_real_scale_not_a_placeholder():
    steps = seed_warehouse.plan_warehouse(seed_warehouse.State(), "sf1")
    comment = next(
        s.sql
        for s in steps
        if s.sql.startswith("COMMENT ON TABLE iceberg.tpch_raw.customer")
    )
    assert "<scale>" not in comment and "tpch.sf1.customer" in comment


# ---------------------------------------------------------------- reset.py


def test_reset_plan_drops_views_before_tables_and_dependents_before_raw():
    existing = {"tpch_raw", "stg", "marts", "kpi", "demo"}
    tables = {
        "tpch_raw": {"orders": "BASE TABLE"},
        "stg": {"stg_orders": "VIEW"},
        "marts": {"mart_daily_revenue": "VIEW", "mart_daily_revenue__v1": "BASE TABLE"},
        "kpi": {"kpi_exec_summary": "VIEW"},
    }
    stmts = reset.plan_reset(existing, tables)
    assert stmts.index(
        "DROP VIEW IF EXISTS iceberg.kpi.kpi_exec_summary"
    ) < stmts.index("DROP SCHEMA IF EXISTS iceberg.kpi")
    assert stmts.index("DROP SCHEMA IF EXISTS iceberg.stg") < stmts.index(
        "DROP SCHEMA IF EXISTS iceberg.tpch_raw"
    )
    assert stmts.index(
        "DROP VIEW IF EXISTS iceberg.marts.mart_daily_revenue"
    ) < stmts.index("DROP TABLE IF EXISTS iceberg.marts.mart_daily_revenue__v1")
    assert "DROP TABLE IF EXISTS iceberg.marts.mart_daily_revenue__v1" in stmts
    assert not any("demo" in s for s in stmts)


def test_reset_plan_is_empty_when_nothing_is_seeded():
    assert reset.plan_reset({"demo"}, {}) == []


# ---------------------------------------------------------------- seed_graph.py


def _registry_from_files() -> list[dict]:
    return seed_graph.build_registry(common.load_graph_statements(GRAPH_DIR))


def test_registry_lists_every_expected_graph_object():
    reg = {e["fqn"]: e for e in _registry_from_files()}
    assert set(reg) == {
        "iceberg.stg.stg_orders",
        "iceberg.stg.stg_customers",
        "iceberg.stg.stg_lineitem",
        "iceberg.marts.mart_daily_revenue",
        "iceberg.marts.mart_customer_ltv",
        "iceberg.marts.mart_supplier_perf",
        "iceberg.marts.mart_slow",
        "iceberg.kpi.kpi_revenue_by_region",
        "iceberg.kpi.kpi_top_customers",
        "iceberg.kpi.kpi_exec_summary",
    }
    for name in (
        "mart_daily_revenue",
        "mart_customer_ltv",
        "mart_supplier_perf",
        "mart_slow",
    ):
        entry = reg[f"iceberg.marts.{name}"]
        assert entry["kind"] == "mv"
        assert entry["physical_fqn"] == f"iceberg.marts.{name}__v1"
        assert entry["refresh_cron"]
    assert reg["iceberg.stg.stg_orders"]["kind"] == "view"
    assert "physical_fqn" not in reg["iceberg.stg.stg_orders"]


def test_registry_depends_on_is_complete_for_every_object():
    import re

    ref = re.compile(r"\biceberg\.[a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*\b")
    for entry in _registry_from_files():
        own = {entry["fqn"], entry.get("physical_fqn", entry["fqn"])}
        referenced = {r for r in ref.findall(entry["sql"]) if r not in own}
        assert referenced <= set(entry["depends_on"]), entry["fqn"]


def test_registry_diamond_and_fanout_edges():
    reg = {e["fqn"]: e for e in _registry_from_files()}
    assert set(reg["iceberg.kpi.kpi_exec_summary"]["depends_on"]) == {
        "iceberg.stg.stg_orders",
        "iceberg.marts.mart_customer_ltv",
    }
    assert (
        "iceberg.marts.mart_customer_ltv"
        in reg["iceberg.kpi.kpi_top_customers"]["depends_on"]
    )
    assert "iceberg.tpch_raw.lineitem" in reg["iceberg.stg.stg_lineitem"]["depends_on"]


def test_every_view_has_a_comment():
    for entry in _registry_from_files():
        assert entry["description"], entry["fqn"]


def test_committed_registry_json_matches_the_sql_files():
    committed = json.loads((GRAPH_DIR / "registry.json").read_text(encoding="utf-8"))
    assert committed == _registry_from_files()


def test_build_registry_rejects_view_that_skips_its_physical_table():
    bad = split_statements(
        "-- refresh: 0 1 * * *\n"
        "CREATE TABLE iceberg.marts.x__v1 AS SELECT 1 AS a;\n"
        "CREATE OR REPLACE VIEW iceberg.marts.x AS SELECT * FROM iceberg.marts.other;\n"
    )
    with pytest.raises(ValueError, match="physical table"):
        seed_graph.build_registry(bad)


def test_build_registry_rejects_unknown_statement():
    with pytest.raises(ValueError):
        seed_graph.build_registry(split_statements("DROP VIEW iceberg.stg.stg_orders;"))


def test_graph_classify_recognises_each_statement_kind():
    assert seed_graph.classify("CREATE TABLE iceberg.marts.a__v1 AS SELECT 1") == (
        "table",
        "iceberg.marts.a__v1",
    )
    assert seed_graph.classify("CREATE OR REPLACE VIEW iceberg.stg.s AS SELECT 1") == (
        "view",
        "iceberg.stg.s",
    )
    assert seed_graph.classify("COMMENT ON VIEW iceberg.stg.s IS 'x'") == (
        "comment",
        "iceberg.stg.s",
    )


# ---------------------------------------------------------------- integration (shared stack)


@pytest.fixture(scope="module")
def live():
    trino = Trino()
    try:
        trino.scalar("SELECT 1")
    except (TrinoError, httpx.HTTPError) as exc:  # stack not running
        trino.close()
        pytest.skip(f"Trino not reachable: {exc}")
    yield trino
    trino.close()


@pytest.mark.integration
def test_live_warehouse_counts_match_tiny(live):
    assert seed_warehouse.verify(live, "tiny") == []


@pytest.mark.integration
def test_live_events_table_has_at_least_three_snapshots(live):
    snaps = live.scalar(
        'SELECT count(*) FROM iceberg.tpch_raw."orders_events$snapshots"'
    )
    assert snaps >= 3


@pytest.mark.integration
def test_live_comments_are_visible_in_metadata(live):
    comments = common.table_comments(live, "iceberg", "tpch_raw")
    assert comments["orders"].startswith("TPC-H orders")
    assert (
        common.column_comments(live, "iceberg", "tpch_raw", "orders")["orderkey"]
        == "Primary key of the order"
    )


@pytest.mark.integration
def test_live_rerun_plans_no_ddl(live):
    assert seed_warehouse.plan_warehouse(seed_warehouse.read_state(live), "tiny") == []


@pytest.mark.integration
def test_live_every_graph_object_is_selectable(live):
    assert seed_graph.check(live, _registry_from_files()) == 0


@pytest.mark.integration
def test_live_break_fails_dependents_and_fix_restores(live):
    try:
        seed_graph.break_stg_orders(live)
        for dependent in (
            "iceberg.kpi.kpi_revenue_by_region",
            "iceberg.kpi.kpi_exec_summary",
        ):
            with pytest.raises(TrinoError):
                live.execute(f"SELECT * FROM {dependent} LIMIT 0")
        assert (
            live.execute("SELECT * FROM iceberg.kpi.kpi_top_customers LIMIT 0")
            is not None
        )
    finally:
        seed_graph.fix_stg_orders(live, common.load_graph_statements(GRAPH_DIR))
    assert seed_graph.check(live, _registry_from_files()) == 0

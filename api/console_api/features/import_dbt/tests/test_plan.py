"""Planner unit tests (pure)."""

from __future__ import annotations

import pytest
import sqlglot

from console_api.features.import_dbt.plan import PlanError, build_plan

from .fixtures import build, legacy_compiled_sql


def _depends_edges(m: dict) -> set[tuple[str, str]]:
    nodes = m["nodes"]
    out = set()
    for n in nodes.values():
        for d in n["depends_on"]["nodes"]:
            if d in nodes:
                out.add((nodes[d]["name"], n["name"]))
    return out


@pytest.mark.parametrize("version", ["v10", "v12"])
def test_edges_equal_depends_on(version: str) -> None:
    m = build(version)
    plan = build_plan(m)
    assert plan.schema_version == version
    assert {(e["from"], e["to"]) for e in plan.edges} == _depends_edges(m)
    assert len(plan.edges) == len(_depends_edges(m))


def test_legacy_compiled_sql_field() -> None:
    plan = build_plan(legacy_compiled_sql(build("v10")))
    assert {n["key"] for n in plan.nodes} >= {"customers", "stg_orders"}


def test_uncompiled_is_422_run_dbt_compile() -> None:
    with pytest.raises(PlanError, match="run `dbt compile`"):
        build_plan(build("v12", compiled=False))
    with pytest.raises(PlanError):
        build_plan({"nodes": "x"})


def test_each_materialization_maps() -> None:
    plan = build_plan(build())
    by = {n["key"]: n for n in plan.nodes}
    assert by["raw_customers"]["action"] == "seed"
    assert by["stg_orders"]["action"] == "job" and by["customers"]["action"] == "mv"
    assert by["int_order_totals"]["action"] == "inline"
    assert by["daily_orders"]["action"] == "mv" and by["daily_orders"]["best_effort"]
    mvs = {m["name"]: m for m in plan.mvs}
    assert mvs["customers"]["refresh_mode"] == "replace"
    assert mvs["daily_orders"]["refresh_mode"] == "append_incremental"
    assert mvs["daily_orders"]["incremental_key"] == "order_date"
    assert not mvs["orders"]["definition_sql"].endswith(";")
    views = [j for j in plan.jobs if j["name"] == "dbt.jaffle.stg_orders"]
    assert views[0]["statements"][0]["sql"].startswith('CREATE OR REPLACE VIEW "iceberg"."analytics"."stg_orders" AS')
    assert by["customers"]["job_name"] == "mv.iceberg.analytics.customers"


def test_dag_collapses_ephemeral_and_seeds_and_blocks_downstream() -> None:
    plan = build_plan(build())
    keys = {n["key"] for n in plan.dag_nodes}
    assert "int_order_totals" not in keys and "raw_orders" not in keys
    edges = {(e["from"], e["to"]) for e in plan.dag_edges}
    assert ("stg_orders", "customers") in edges  # through the ephemeral model
    # error test on customers blocks customers' children (orders is an ancestor-of/sibling in the test: skipped)
    assert ("not_null_customers_customer_id", "customers") not in edges
    # warn test never blocks
    assert not any(a == "unique_orders_order_id" and b != "unique_orders_order_id" for a, b in edges)
    # error test on orders blocks daily_orders
    assert ("relationships_orders_customer_id", "daily_orders") in edges


def test_failing_test_job_sql_fails_node() -> None:
    plan = build_plan(build())
    chk = {j["name"]: j for j in plan.jobs}["dbt.jaffle.test.not_null_customers_customer_id"]
    sql = chk["statements"][0]["sql"]
    assert "fail(" in sql and "count(*)" in sql
    sqlglot.parse_one(sql, read="trino")
    warn = {j["name"]: j for j in plan.jobs}["dbt.jaffle.test.unique_orders_order_id"]["statements"][0]["sql"]
    assert "fail(" not in warn


def test_overrides_rewrite_references() -> None:
    plan = build_plan(build(), {"overrides": {"analytics": "lake.marts"}, "dag_name": "jaffle_dag"})
    assert plan.dag_name == "jaffle_dag"
    assert {m["catalog"] for m in plan.mvs} == {"lake"} and {m["schema_name"] for m in plan.mvs} == {"marts"}
    o = {m["name"]: m for m in plan.mvs}["orders"]["definition_sql"]
    assert "lake.marts.stg_orders" in o.replace('"', "")
    assert "iceberg" not in o
    plan2 = build_plan(build(), {"overrides": {"iceberg.analytics": "x.y"}})
    assert plan2.mvs[0]["catalog"] == "x"


def test_options_and_errors() -> None:
    plan = build_plan(build(), {"include_tests": False})
    assert not any(n["resource_type"] == "test" for n in plan.nodes)
    m = build()
    m["nodes"]["model.jaffle.orders"]["config"]["materialized"] = "snapshot"
    with pytest.raises(PlanError, match="unsupported materialization"):
        build_plan(m)
    m = build()
    m["nodes"]["model.jaffle.customers"]["compiled_code"] = "insert into x values (1)"
    with pytest.raises(PlanError, match="single SELECT"):
        build_plan(m)
    m = build()
    m["nodes"]["model.jaffle.customers"]["schema"] = "bad-schema"
    with pytest.raises(PlanError):
        build_plan(m)


def test_disabled_and_incremental_fallbacks() -> None:
    m = build()
    m["nodes"]["test.jaffle.unique_orders_order_id"]["config"]["enabled"] = False
    m["nodes"]["model.jaffle.daily_orders"]["config"]["unique_key"] = ["a", "b"]
    plan = build_plan(m)
    assert "unique_orders_order_id" not in {n["key"] for n in plan.nodes}
    d = {x["name"]: x for x in plan.mvs}["daily_orders"]
    assert d["incremental_key"] == "a"
    m["nodes"]["model.jaffle.daily_orders"]["config"].pop("unique_key")
    d = {x["name"]: x for x in build_plan(m).mvs}["daily_orders"]
    assert d["refresh_mode"] == "replace"

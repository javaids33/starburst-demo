"""jaffle-shop-style manifests for the importer tests (schema v10 and v12 shapes, built in code)."""

from __future__ import annotations

import copy
from typing import Any

P = "jaffle"


def _n(rt: str, name: str, deps: list[str], sql: str | None, mat: str | None = None, schema: str = "analytics",
       **cfg: Any) -> tuple[str, dict[str, Any]]:
    uid = f"{rt}.{P}.{name}"
    node: dict[str, Any] = {
        "unique_id": uid, "resource_type": rt, "name": name, "package_name": P, "database": "iceberg",
        "schema": schema, "alias": name, "language": "sql",
        "config": {"enabled": True, **({"materialized": mat} if mat else {}), **cfg},
        "depends_on": {"nodes": deps, "macros": []},
    }
    if sql is not None:
        node["compiled_code"] = sql
        node["compiled"] = True
    return uid, node


def build(version: str = "v12", compiled: bool = True) -> dict[str, Any]:
    nodes: dict[str, Any] = {}

    def add(t: tuple[str, dict[str, Any]]) -> str:
        nodes[t[0]] = t[1]
        return t[0]

    raw_c = add(_n("seed", "raw_customers", [], None, "seed"))
    raw_o = add(_n("seed", "raw_orders", [], None, "seed"))
    stg_c = add(_n("model", "stg_customers", [raw_c],
                   'select id as customer_id, name from "iceberg"."analytics"."raw_customers"', "view"))
    stg_o = add(_n("model", "stg_orders", [raw_o],
                   'select id as order_id, user_id as customer_id, order_date, amount '
                   'from "iceberg"."analytics"."raw_orders"', "view"))
    eph = add(_n("model", "int_order_totals", [stg_o],
                 'select customer_id, sum(amount) as total from "iceberg"."analytics"."stg_orders" group by 1',
                 "ephemeral"))
    cust = add(_n("model", "customers", [stg_c, eph],
                  'with __dbt__cte__int_order_totals as (select customer_id, sum(amount) as total '
                  'from "iceberg"."analytics"."stg_orders" group by 1) select c.customer_id, c.name, t.total '
                  'from "iceberg"."analytics"."stg_customers" c left join __dbt__cte__int_order_totals t '
                  'on c.customer_id = t.customer_id', "table"))
    orders = add(_n("model", "orders", [stg_o, stg_c],
                    'select o.order_id, o.customer_id, o.order_date, o.amount '
                    'from "iceberg"."analytics"."stg_orders" o join "iceberg"."analytics"."stg_customers" c '
                    'on o.customer_id = c.customer_id;', "table"))
    daily = add(_n("model", "daily_orders", [orders],
                   'select order_date, count(*) as n from "iceberg"."analytics"."orders" group by 1',
                   "incremental", unique_key="order_date"))
    add(_n("test", "not_null_customers_customer_id", [cust],
           "select customer_id from \"iceberg\".\"analytics\".\"customers\" where customer_id is null",
           severity="error"))
    add(_n("test", "unique_orders_order_id", [orders],
           'select order_id from "iceberg"."analytics"."orders" group by 1 having count(*) > 1', severity="warn"))
    add(_n("test", "relationships_orders_customer_id", [orders, cust],
           'select o.customer_id from "iceberg"."analytics"."orders" o left join "iceberg"."analytics"."customers" c '
           'on o.customer_id = c.customer_id where c.customer_id is null', severity="error"))
    _ = daily
    manifest: dict[str, Any] = {
        "metadata": {"dbt_schema_version": f"https://schemas.getdbt.com/dbt/manifest/{version}.json",
                     "project_name": P},
        "nodes": nodes,
        "sources": {},
    }
    if version == "v12":
        for n in nodes.values():
            if n["resource_type"] == "test":
                n["test_metadata"] = {"name": n["name"].split("_")[0], "kwargs": {}}
                n["config"]["error_if"] = "!= 0"
    if not compiled:
        for n in nodes.values():
            n.pop("compiled_code", None)
            n["compiled"] = False
    return manifest


def legacy_compiled_sql(manifest: dict[str, Any]) -> dict[str, Any]:
    m = copy.deepcopy(manifest)
    for n in m["nodes"].values():
        if "compiled_code" in n:
            n["compiled_sql"] = n.pop("compiled_code")
    return m

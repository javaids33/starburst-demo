#!/usr/bin/env python3
"""Idempotent shared-catalog seeder: a 1000+ object ETL'd catalog plus 90 days of realistic usage.

Models the persona "one platform engineer, one Trino, many client teams": domain x layer schemas in iceberg
(`<domain>_raw|_stg|_mart`), ~70% tables / ~25% views, 10 managed MVs with their own cron schedules, a dbt project
imported through import_dbt, optional federated views over src_pg / src_mysql (profile `sources`), owner/team/contact
metadata in gov_tags, and a power-law 90-day usage backfill (~40 users, 12 teams, 16 client tools) posted to
POST /api/v1/events/trino with parseable SQL (joins on real keys, date/status filters, GROUP BYs).

Everything is matched by name and skipped when present, so a second run only re-applies metadata. Not named seed_*:
tc.sh runs it after demo_workflows.py in `seed --demo`.

Usage:
    python scripts/seed/shared_catalog.py [--api URL] [--queries 20000] [--skip-events] [--skip-mvs] [--dry-run]

Pure generators (build_catalog, build_dbt_manifest, generate_events) are unit-tested in tests/test_shared_catalog.py.
Event retention: the core purges query_events older than CONSOLE_EVENT_RETENTION_DAYS (default 30) hourly; set it to
200+ on the api container or the 90-day history disappears.
"""
# ruff: noqa: C408, SIM905
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import random
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "traffic"))  # vendored make_trino_event (events.py)

from common import Trino, TrinoError
from demo_config import Api, ApiError
from events import make_trino_event

CAT = "iceberg"
SEED_TAG = "seed:shared_catalog"
PER_SCHEMA = 42
LAYERS = ("raw", "stg", "mart")
DOMAINS = ("sales", "finance", "marketing", "supply", "product", "hr", "support", "logistics")
DBT_SCHEMA = "dbt_shared"
DBT_PROJECT = "shared_dbt"

# domain -> entities (tpch tables) it carries; marts are built per (entity, variant)
DOMAIN_ENTITIES: dict[str, tuple[str, ...]] = {
    "sales": ("orders", "customer", "lineitem"),
    "finance": ("orders", "lineitem", "customer"),
    "marketing": ("customer", "orders", "nation"),
    "supply": ("supplier", "partsupp", "part", "lineitem"),
    "product": ("part", "partsupp", "lineitem"),
    "hr": ("supplier", "customer", "nation"),
    "support": ("orders", "customer"),
    "logistics": ("lineitem", "supplier", "orders"),
}
VARIANTS = (
    "na emea apac latam daily hourly weekly snapshot archive legacy v2 backfill stream adhoc "
    "q1 q2 q3 q4 eu_west us_east us_west"
).split()
# who owns what: raw+stg belong to data-eng, marts to the domain's business team
DOMAIN_TEAM = {
    "sales": "sales-ops", "finance": "finance", "marketing": "marketing", "supply": "supply-chain",
    "product": "product", "hr": "hr-analytics", "support": "support-ops", "logistics": "supply-chain",
}

# ------------------------------------------------------------------ entities (tpch.tiny shapes)


@dataclass(frozen=True)
class Entity:
    name: str
    raw_cols: tuple[str, ...]
    stg_cols: tuple[str, ...]
    key: str  # slicing key
    slices: int  # raw variants take rows with mod(key, slices) = k (1 = whole table)
    rows: int  # tpch.tiny row count
    date: str | None = None
    status: tuple[str, tuple[str, ...]] | None = None
    cats: tuple[tuple[str, tuple[str, ...]], ...] = ()  # categorical group/filter columns and values
    measures: tuple[str, ...] = ()
    nums: tuple[tuple[str, int, int], ...] = ()  # numeric filter columns with a (lo, hi) literal range
    stg_filter: str = "TRUE"


ENTITIES: dict[str, Entity] = {
    "orders": Entity(
        "orders", ("orderkey", "custkey", "orderstatus", "totalprice", "orderdate", "orderpriority", "clerk", "shippriority"),
        ("orderkey", "custkey", "orderstatus", "totalprice", "orderdate", "orderpriority"), "orderkey", 40, 15000,
        date="orderdate", status=("orderstatus", ("F", "O", "P")),
        cats=(("orderpriority", ("1-URGENT", "2-HIGH", "3-MEDIUM", "4-NOT SPECIFIED", "5-LOW")),),
        measures=("totalprice",), nums=(("totalprice", 50000, 400000),), stg_filter="totalprice > 0"),
    "customer": Entity(
        "customer", ("custkey", "name", "address", "nationkey", "phone", "acctbal", "mktsegment"),
        ("custkey", "name", "nationkey", "acctbal", "mktsegment"), "custkey", 10, 1500,
        cats=(("mktsegment", ("BUILDING", "AUTOMOBILE", "MACHINERY", "HOUSEHOLD", "FURNITURE")),),
        measures=("acctbal",), nums=(("acctbal", 0, 9000),), stg_filter="acctbal IS NOT NULL"),
    "lineitem": Entity(
        "lineitem", ("orderkey", "partkey", "suppkey", "linenumber", "quantity", "extendedprice", "discount", "tax", "returnflag",
                     "linestatus", "shipdate", "commitdate", "receiptdate", "shipinstruct", "shipmode"),
        ("orderkey", "partkey", "suppkey", "linenumber", "quantity", "extendedprice", "discount", "returnflag", "linestatus",
         "shipdate", "shipmode"), "orderkey", 40, 60175,
        date="shipdate", status=("returnflag", ("R", "A", "N")),
        cats=(("shipmode", ("AIR", "MAIL", "SHIP", "TRUCK", "RAIL", "FOB", "REG AIR")),),
        measures=("extendedprice", "quantity"), nums=(("quantity", 5, 45),), stg_filter="quantity > 0"),
    "part": Entity(
        "part", ("partkey", "name", "mfgr", "brand", "type", "size", "container", "retailprice"),
        ("partkey", "name", "mfgr", "brand", "type", "size", "retailprice"), "partkey", 10, 2000,
        cats=(("mfgr", ("Manufacturer#1", "Manufacturer#2", "Manufacturer#3")), ("brand", ("Brand#13", "Brand#23", "Brand#34"))),
        measures=("retailprice",), nums=(("size", 5, 45),), stg_filter="size > 0"),
    "supplier": Entity(
        "supplier", ("suppkey", "name", "address", "nationkey", "phone", "acctbal"), ("suppkey", "name", "nationkey", "acctbal"),
        "suppkey", 2, 100, measures=("acctbal",), nums=(("acctbal", 0, 9000),), stg_filter="acctbal IS NOT NULL"),
    "partsupp": Entity(
        "partsupp", ("partkey", "suppkey", "availqty", "supplycost"), ("partkey", "suppkey", "availqty", "supplycost"),
        "partkey", 40, 8000, measures=("supplycost", "availqty"), nums=(("availqty", 100, 9000),), stg_filter="availqty >= 0"),
    "nation": Entity("nation", ("nationkey", "name", "regionkey"), ("nationkey", "name", "regionkey"), "nationkey", 1, 25,
                     stg_filter="TRUE"),
}
# left entity, left col, right entity, right col (real tpch foreign keys)
JOINS: tuple[tuple[str, str, str, str], ...] = (
    ("orders", "custkey", "customer", "custkey"),
    ("lineitem", "orderkey", "orders", "orderkey"),
    ("lineitem", "partkey", "part", "partkey"),
    ("lineitem", "suppkey", "supplier", "suppkey"),
    ("partsupp", "partkey", "part", "partkey"),
    ("partsupp", "suppkey", "supplier", "suppkey"),
    ("customer", "nationkey", "nation", "nationkey"),
    ("supplier", "nationkey", "nation", "nationkey"),
)
# mart templates: (suffix, entity, group exprs [(sql, alias, kind)], measures [(sql, alias)], join-key column or None)
# kind: date | cat | num
MartTpl = tuple[str, str, tuple[tuple[str, str, str], ...], tuple[tuple[str, str], ...], str | None]
MART_TEMPLATES: tuple[MartTpl, ...] = (
    ("revenue_by_day", "orders", (("orderdate", "orderdate", "date"),), (("count(*)", "orders"), ("sum(totalprice)", "revenue")), None),
    ("status_summary", "orders", (("orderstatus", "orderstatus", "cat"),), (("count(*)", "orders"), ("avg(totalprice)", "avg_value")), None),
    ("priority_mix", "orders", (("orderpriority", "orderpriority", "cat"), ("orderstatus", "orderstatus", "cat")),
     (("count(*)", "orders"), ("sum(totalprice)", "revenue")), None),
    ("monthly_trend", "orders", (("date_trunc('month', orderdate)", "order_month", "date"),),
     (("count(*)", "orders"), ("sum(totalprice)", "revenue")), None),
    ("customer_orders", "orders", (("custkey", "custkey", "num"),), (("count(*)", "orders"), ("sum(totalprice)", "ltv")), "custkey"),
    ("segment_summary", "customer", (("mktsegment", "mktsegment", "cat"),), (("count(*)", "customers"), ("sum(acctbal)", "balance")), None),
    ("nation_balances", "customer", (("nationkey", "nationkey", "num"),), (("count(*)", "customers"), ("sum(acctbal)", "balance")), "nationkey"),
    ("balance_buckets", "customer", (("floor(acctbal / 1000) * 1000", "balance_bucket", "num"),), (("count(*)", "customers"),), None),
    ("shipmode_mix", "lineitem", (("shipmode", "shipmode", "cat"),), (("count(*)", "lines"), ("sum(extendedprice)", "revenue")), None),
    ("daily_shipments", "lineitem", (("shipdate", "shipdate", "date"),), (("count(*)", "lines"), ("sum(quantity)", "units")), None),
    ("returns_by_flag", "lineitem", (("returnflag", "returnflag", "cat"), ("linestatus", "linestatus", "cat")),
     (("count(*)", "lines"), ("sum(extendedprice)", "revenue")), None),
    ("discount_summary", "lineitem", (("discount", "discount", "num"),), (("count(*)", "lines"), ("avg(extendedprice)", "avg_price")), None),
    ("part_sales", "lineitem", (("partkey", "partkey", "num"),), (("sum(quantity)", "units"), ("sum(extendedprice)", "revenue")), "partkey"),
    ("supplier_sales", "lineitem", (("suppkey", "suppkey", "num"),), (("sum(quantity)", "units"), ("sum(extendedprice)", "revenue")), "suppkey"),
    ("brand_summary", "part", (("brand", "brand", "cat"),), (("count(*)", "parts"), ("avg(retailprice)", "avg_price")), None),
    ("type_summary", "part", (("type", "type", "cat"),), (("count(*)", "parts"),), None),
    ("size_hist", "part", (("size", "size", "num"),), (("count(*)", "parts"),), None),
    ("nation_suppliers", "supplier", (("nationkey", "nationkey", "num"),), (("count(*)", "suppliers"), ("sum(acctbal)", "balance")), "nationkey"),
    ("balance_summary", "supplier", (("floor(acctbal / 2000) * 2000", "balance_bucket", "num"),), (("count(*)", "suppliers"),), None),
    ("cost_summary", "partsupp", (("partkey", "partkey", "num"),), (("avg(supplycost)", "avg_cost"), ("sum(availqty)", "stock")), "partkey"),
    ("supplier_stock", "partsupp", (("suppkey", "suppkey", "num"),), (("sum(availqty)", "stock"),), "suppkey"),
    ("region_nations", "nation", (("regionkey", "regionkey", "num"),), (("count(*)", "nations"),), None),
)
CAT_VALUES = {c: v for e in ENTITIES.values() for c, v in e.cats}
CAT_VALUES.update({"orderstatus": ("F", "O", "P"), "returnflag": ("R", "A", "N"), "linestatus": ("O", "F"), "type": ("STANDARD", "PROMO", "ECONOMY")})


# ------------------------------------------------------------------ people and tools

# team -> (users, tools, domain affinity, layer affinity, share of traffic)
TEAMS: dict[str, dict[str, Any]] = {
    "analytics": dict(users="ana.lyst ben.bi cara.cube dev.dash".split(), tools="superset tableau jupyter".split(), share=14,
                      domains={d: 1 for d in DOMAINS}, layers={"raw": 0.3, "stg": 0.8, "mart": 3}),
    "finance": dict(users="fin.fox gina.ledger hal.books ivy.audit".split(), tools="tableau powerbi excel-odbc".split(), share=10,
                    domains={"finance": 8, "sales": 2}, layers={"raw": 0.1, "stg": 0.5, "mart": 4}),
    "marketing": dict(users="mia.mkt noah.ads olga.reach pia.seo".split(), tools="looker superset metabase".split(), share=9,
                      domains={"marketing": 8, "sales": 2, "support": 1}, layers={"raw": 0.1, "stg": 0.5, "mart": 4}),
    "data-eng": dict(users="dan.pipe eve.etl finn.dbt gus.spark hana.orch".split(), tools="dbt airflow dagster trino-cli".split(), share=16,
                     domains={d: 1 for d in DOMAINS}, layers={"raw": 4, "stg": 4, "mart": 0.6}),
    "product": dict(users="pat.prod quinn.ux ravi.app".split(), tools="metabase prod-app jupyter".split(), share=7,
                    domains={"product": 8, "support": 2, "supply": 1}, layers={"raw": 0.3, "stg": 1, "mart": 3}),
    "supply-chain": dict(users="sam.supply tess.stock uma.freight".split(), tools="tableau superset".split(), share=6,
                         domains={"supply": 8, "logistics": 5, "product": 1}, layers={"raw": 0.2, "stg": 0.8, "mart": 3}),
    "hr-analytics": dict(users="hugh.people ida.talent".split(), tools=["powerbi"], share=2,
                         domains={"hr": 10}, layers={"raw": 0.2, "stg": 1, "mart": 3}),
    "support-ops": dict(users="jo.help kai.queue lena.tier".split(), tools="metabase looker prod-app".split(), share=6,
                        domains={"support": 8, "sales": 1}, layers={"raw": 0.1, "stg": 0.6, "mart": 3}),
    "sales-ops": dict(users="max.pipe nina.quota omar.territory pia.forecast".split(), tools="tableau looker grafana".split(), share=9,
                      domains={"sales": 8, "marketing": 2, "finance": 1}, layers={"raw": 0.1, "stg": 0.5, "mart": 4}),
    "data-science": dict(users="rae.ml sid.model tara.feat uri.exp".split(), tools="jupyter python-trino datagrip".split(), share=10,
                         domains={d: 1 for d in DOMAINS}, layers={"raw": 3, "stg": 3, "mart": 1}),
    "exec-reporting": dict(users="vic.ceo wren.cfo".split(), tools="tableau powerbi".split(), share=3,
                           domains={"finance": 4, "sales": 4, "supply": 2}, layers={"raw": 0, "stg": 0, "mart": 5}),
    "platform": dict(users="xan.sre yara.dba zed.infra".split(), tools="trino-cli datagrip dbeaver grafana".split(), share=3,
                     domains={d: 1 for d in DOMAINS}, layers={"raw": 1, "stg": 1, "mart": 1}),
}
TOOLS = ("superset tableau looker powerbi metabase dbt airflow dagster jupyter python-trino trino-cli datagrip dbeaver prod-app "
         "grafana excel-odbc").split()
# tool -> template weights (point, agg, join, kpi, topn)
TOOL_MIX = {
    "superset": (5, 40, 20, 30, 5), "tableau": (5, 45, 20, 25, 5), "looker": (5, 45, 25, 20, 5), "powerbi": (5, 45, 20, 25, 5),
    "metabase": (10, 40, 20, 25, 5), "dbt": (2, 35, 55, 5, 3), "airflow": (3, 40, 40, 15, 2), "dagster": (3, 40, 40, 15, 2),
    "jupyter": (25, 25, 30, 5, 15), "python-trino": (25, 25, 30, 5, 15), "trino-cli": (35, 20, 25, 5, 15),
    "datagrip": (35, 20, 25, 5, 15), "dbeaver": (35, 20, 25, 5, 15), "prod-app": (85, 5, 5, 5, 0), "grafana": (5, 20, 0, 75, 0),
    "excel-odbc": (30, 50, 5, 10, 5),
}
BATCH_TOOLS = {"dbt", "airflow", "dagster"}
HOUR_WEIGHTS = (1, 1, 1, 1, 1, 2, 3, 6, 10, 14, 15, 14, 11, 13, 15, 14, 11, 8, 5, 3, 2, 2, 1, 1)


def all_users() -> list[tuple[str, str]]:
    return [(u, t) for t, spec in TEAMS.items() for u in spec["users"]]


def user_tools(user: str, team: str) -> list[str]:
    tools = TEAMS[team]["tools"]
    h = int(hashlib.sha1(user.encode()).hexdigest()[:6], 16)
    n = 1 + h % min(3, len(tools))
    start = h % len(tools)
    return [tools[(start + i) % len(tools)] for i in range(n)]


# ------------------------------------------------------------------ catalog model


@dataclass
class Obj:
    fqn: str
    domain: str
    layer: str
    kind: str  # table | view
    entity: str
    variant: str
    cols: list[str]
    create_sql: str
    deps: list[str] = field(default_factory=list)  # direct upstream fqns
    phys: list[str] = field(default_factory=list)  # physical tables behind it (self when a table)
    src_cols: list[str] = field(default_factory=list)  # columns of the source entity this object reads (for inputs)
    team: str = ""
    owner: str = ""
    tier: str = ""
    rows: int = 0
    role: str = "normal"  # normal | hot | abandoned | cold | huge_cold | cooling | new
    mart: MartTpl | None = None
    gcols: list[tuple[str, str]] = field(default_factory=list)  # (column, kind) usable for group/filter
    mcols: list[str] = field(default_factory=list)  # measure columns
    join_col: str | None = None
    skip_meta: bool = False  # leaves the object without per-object contacts (inherits the schema's)

    @property
    def schema(self) -> str:
        return self.fqn.split(".")[1]

    @property
    def name(self) -> str:
        return self.fqn.split(".")[2]


def _h(*parts: object) -> int:
    return int(hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:10], 16)


def schema_name(domain: str, layer: str) -> str:
    return f"{domain}_{layer}"


def _slice_sql(e: Entity, k: int) -> str:
    cols = ", ".join(e.raw_cols)
    where = f" WHERE mod({e.key}, {e.slices}) = {k % e.slices}" if e.slices > 1 else ""
    return f"SELECT {cols} FROM tpch.tiny.{e.name}{where}"


def _owner(team: str, seed_key: str) -> str:
    users = TEAMS[team]["users"]
    return users[_h(seed_key) % len(users)]


def build_catalog(seed: int = 7) -> list[Obj]:
    """Deterministic list of ~1000 base objects (raw -> stg -> mart per domain) plus 3 huge-but-cold tables."""
    objs: list[Obj] = []
    for domain in DOMAINS:
        ents = DOMAIN_ENTITIES[domain]
        nvar = math.ceil(PER_SCHEMA / len(ents))
        pairs = [(e, v) for v in VARIANTS[:nvar] for e in ents][:PER_SCHEMA]
        raw_s, stg_s, mart_s = (schema_name(domain, layer) for layer in LAYERS)
        eng = "data-eng"
        by_pair: dict[tuple[str, str], tuple[Obj, Obj]] = {}
        for e, v in pairs:
            ent = ENTITIES[e]
            vi = VARIANTS.index(v)
            name = f"{e}_{v}"
            raw = Obj(f"{CAT}.{raw_s}.{name}", domain, "raw", "table", e, v, list(ent.raw_cols),
                      f"CREATE TABLE IF NOT EXISTS {CAT}.{raw_s}.{name} AS {_slice_sql(ent, vi)}",
                      deps=[], team=eng, owner=_owner(eng, f"{domain}{name}raw"), tier="bronze",
                      rows=max(ent.rows // ent.slices, 1), src_cols=list(ent.raw_cols))
            raw.phys = [raw.fqn]
            is_table = (_h(seed, domain, name, "stg") % 100) < 45
            sel = f"SELECT {', '.join(ent.stg_cols)} FROM {raw.fqn} WHERE {ent.stg_filter}"
            if is_table:
                sql = f"CREATE TABLE IF NOT EXISTS {CAT}.{stg_s}.{name} AS {sel}"
            else:
                sql = f"CREATE OR REPLACE VIEW {CAT}.{stg_s}.{name} AS {sel}"
            stg = Obj(f"{CAT}.{stg_s}.{name}", domain, "stg", "table" if is_table else "view", e, v, list(ent.stg_cols), sql,
                      deps=[raw.fqn], phys=[raw.fqn] if not is_table else [f"{CAT}.{stg_s}.{name}"], team=eng,
                      owner=_owner(eng, f"{domain}{name}stg"), tier="silver", rows=raw.rows, src_cols=list(ent.stg_cols))
            by_pair[(e, v)] = (raw, stg)
            objs += [raw, stg]
        # marts: (entity, template, variant) combos over the stg pairs, a deterministic shuffle, first PER_SCHEMA
        combos = [(t, v) for (e, v) in pairs for t in MART_TEMPLATES if t[1] == e and v != "legacy"]  # nothing is built on abandoned data
        rng = random.Random(_h(seed, domain))
        rng.shuffle(combos)
        team = DOMAIN_TEAM[domain]
        for tpl, v in combos[:PER_SCHEMA]:
            suffix, e, groups, measures, jcol = tpl
            raw, stg = by_pair[(e, v)]
            name = f"{e}_{suffix}_{v}"
            is_table = (_h(seed, domain, name, "mart") % 100) < 72
            sel = (f"SELECT {', '.join(f'{g[0]} AS {g[1]}' if g[0] != g[1] else g[0] for g in groups)}, "
                   f"{', '.join(f'{m[0]} AS {m[1]}' for m in measures)} FROM {stg.fqn} "
                   f"GROUP BY {', '.join(str(i + 1) for i in range(len(groups)))}")
            sql = (f"CREATE TABLE IF NOT EXISTS {CAT}.{mart_s}.{name} AS {sel}" if is_table
                   else f"CREATE OR REPLACE VIEW {CAT}.{mart_s}.{name} AS {sel}")
            used = sorted({c for c in ENTITIES[e].stg_cols if any(c in g[0] for g in groups + tuple((m[0], "", "") for m in measures))})
            m = Obj(f"{CAT}.{mart_s}.{name}", domain, "mart", "table" if is_table else "view", e, v,
                    [g[1] for g in groups] + [x[1] for x in measures], sql, deps=[stg.fqn],
                    phys=[f"{CAT}.{mart_s}.{name}"] if is_table else list(stg.phys), team=team,
                    owner=_owner(team, f"{domain}{name}"), tier="gold", rows=max(stg.rows // 6, 10), src_cols=used or list(ENTITIES[e].stg_cols[:2]),
                    mart=tpl, gcols=[(g[1], g[2]) for g in groups], mcols=[x[1] for x in measures], join_col=jcol)
            objs.append(m)
    # huge but cold: ~1.2M-row history tables nobody reads
    for domain in ("finance", "supply", "logistics"):
        e = ENTITIES["lineitem"]
        name = "lineitem_history_xl"
        sql = (f"CREATE TABLE IF NOT EXISTS {CAT}.{schema_name(domain, 'raw')}.{name} AS SELECT {', '.join(e.raw_cols)} "
               f"FROM tpch.tiny.lineitem CROSS JOIN UNNEST(sequence(1, 20)) AS t(n)")
        x = Obj(f"{CAT}.{schema_name(domain, 'raw')}.{name}", domain, "raw", "table", "lineitem", "history_xl", list(e.raw_cols), sql,
                team="data-eng", owner=_owner("data-eng", name + domain), tier="bronze", rows=60175 * 20, src_cols=list(e.raw_cols),
                role="huge_cold")
        x.phys = [x.fqn]
        objs.append(x)
    _assign_roles(objs, seed)
    return objs


def _assign_roles(objs: list[Obj], seed: int) -> None:
    rng = random.Random(seed)
    for o in objs:
        o.skip_meta = (_h(seed, o.fqn, "meta") % 100) < 14  # ~14% inherit contacts from the schema only
        if o.role == "huge_cold":
            continue
        if o.variant == "legacy" and o.layer in ("raw", "stg"):
            o.role = "abandoned"
        elif o.variant == "legacy":
            o.role = "cold"
    live = [o for o in objs if o.role == "normal"]
    marts = [o for o in live if o.layer == "mart" and o.entity in ("orders", "lineitem")]
    rng.shuffle(marts)
    for o in marts[:14]:
        o.role = "hot"
    others = [o for o in live if o.role == "normal"]
    rng.shuffle(others)
    for o in others[: int(len(others) * 0.08)]:
        o.role = "cooling"
    for o in others[int(len(others) * 0.08): int(len(others) * 0.20)]:
        o.role = "new"


def summarize(objs: list[Obj]) -> dict[str, int]:
    return {
        "schemas": len({o.schema for o in objs}), "objects": len(objs),
        "tables": sum(o.kind == "table" for o in objs), "views": sum(o.kind == "view" for o in objs),
        "abandoned": sum(o.role == "abandoned" for o in objs), "huge_cold": sum(o.role == "huge_cold" for o in objs),
        "hot": sum(o.role == "hot" for o in objs),
    }


# ------------------------------------------------------------------ managed MVs

MV_SPECS: list[dict[str, Any]] = [
    dict(schema="finance_mart", name="mv_revenue_15m", team="finance", owner="fin.fox", cron="*/15 * * * *",
         sql="SELECT orderdate, count(*) AS orders, round(sum(totalprice), 2) AS revenue FROM iceberg.finance_stg.orders_na GROUP BY 1",
         description="Revenue per order date, refreshed every 15 minutes for the finance ops board."),
    dict(schema="sales_mart", name="mv_pipeline_hourly", team="sales-ops", owner="max.pipe", cron="0 * * * *",
         sql="SELECT c.mktsegment, count(*) AS orders, round(sum(o.totalprice), 2) AS pipeline FROM iceberg.sales_stg.orders_na o "
             "JOIN iceberg.sales_stg.customer_na c ON o.custkey = c.custkey GROUP BY 1",
         description="Open pipeline by market segment, hourly."),
    dict(schema="marketing_mart", name="mv_segment_ltv_daily", team="marketing", owner="mia.mkt", cron="0 6 * * *",
         sql="SELECT c.mktsegment, count(DISTINCT o.custkey) AS customers, round(sum(o.totalprice), 2) AS ltv "
             "FROM iceberg.marketing_stg.orders_na o JOIN iceberg.marketing_stg.customer_na c ON o.custkey = c.custkey GROUP BY 1",
         description="Lifetime value by segment, daily at 06:00."),
    dict(schema="supply_mart", name="mv_supplier_scorecard", team="supply-chain", owner="sam.supply", cron="30 2 * * *",
         sql="SELECT s.suppkey, s.nationkey, sum(ps.availqty) AS stock, round(avg(ps.supplycost), 2) AS avg_cost "
             "FROM iceberg.supply_stg.partsupp_na ps JOIN iceberg.supply_stg.supplier_na s ON ps.suppkey = s.suppkey GROUP BY 1, 2",
         description="Supplier stock and cost scorecard, nightly."),
    dict(schema="product_mart", name="mv_part_demand", team="product", owner="pat.prod", cron="0 */4 * * *",
         sql="SELECT p.brand, p.mfgr, sum(l.quantity) AS units, round(sum(l.extendedprice), 2) AS revenue "
             "FROM iceberg.product_stg.lineitem_na l JOIN iceberg.product_stg.part_na p ON l.partkey = p.partkey GROUP BY 1, 2",
         description="Part demand by brand, every 4 hours."),
    dict(schema="support_mart", name="mv_order_status_10m", team="support-ops", owner="jo.help", cron="*/10 * * * *",
         sql="SELECT orderstatus, orderpriority, count(*) AS orders FROM iceberg.support_stg.orders_na GROUP BY 1, 2",
         description="Order status by priority for the support queue, every 10 minutes."),
    dict(schema="logistics_mart", name="mv_shipmode_daily", team="supply-chain", owner="uma.freight", cron="15 3 * * *",
         sql="SELECT shipmode, shipdate, count(*) AS lines, sum(quantity) AS units FROM iceberg.logistics_stg.lineitem_na GROUP BY 1, 2",
         description="Shipments by mode and date, nightly."),
    dict(schema="hr_mart", name="mv_headcount_weekly", team="hr-analytics", owner="hugh.people", cron="0 7 * * 1",
         sql="SELECT nationkey, count(*) AS headcount, round(avg(acctbal), 2) AS avg_cost FROM iceberg.hr_stg.supplier_na GROUP BY 1",
         description="Headcount proxy by location, Mondays 07:00."),
    dict(schema="finance_mart", name="mv_ar_aging", team="finance", owner="gina.ledger", cron=None,
         sql="SELECT orderstatus, count(*) AS invoices, round(sum(totalprice), 2) AS open_amount "
             "FROM iceberg.finance_stg.orders_emea GROUP BY 1",
         description="Receivables aging snapshot, refreshed on demand."),
    dict(schema="sales_mart", name="mv_top_accounts", team="sales-ops", owner="nina.quota", cron=None,
         sql="SELECT o.custkey, count(*) AS orders, round(sum(o.totalprice), 2) AS revenue FROM iceberg.sales_stg.orders_emea o "
             "GROUP BY 1 ORDER BY 3 DESC LIMIT 100",
         description="Top 100 accounts by revenue, on demand."),
]


# ------------------------------------------------------------------ dbt project


def build_dbt_manifest() -> dict[str, Any]:
    """A small compiled dbt manifest (schema v12 shape): staging views, an ephemeral model, marts, incremental, tests."""
    P = DBT_PROJECT
    nodes: dict[str, Any] = {}

    def node(rt: str, name: str, deps: list[str], sql: str, mat: str | None = None, **cfg: Any) -> str:
        uid = f"{rt}.{P}.{name}"
        n: dict[str, Any] = {
            "unique_id": uid, "resource_type": rt, "name": name, "package_name": P, "database": CAT, "schema": DBT_SCHEMA,
            "alias": name, "language": "sql", "compiled": True, "compiled_code": sql,
            "config": {"enabled": True, **({"materialized": mat} if mat else {}), **cfg},
            "depends_on": {"nodes": deps, "macros": []},
        }
        if rt == "test":
            n["test_metadata"] = {"name": name.split("_")[0], "kwargs": {}}
            n["config"]["error_if"] = "!= 0"
        nodes[uid] = n
        return uid

    d = f'"{CAT}"."{DBT_SCHEMA}"'
    s_orders = node("model", "stg_orders", [], "select orderkey, custkey, orderstatus, totalprice, orderdate "
                    f'from "{CAT}"."sales_stg"."orders_na"', "view")
    s_cust = node("model", "stg_customers", [], "select custkey, name, nationkey, mktsegment, acctbal "
                  f'from "{CAT}"."sales_stg"."customer_na"', "view")
    s_line = node("model", "stg_lineitem", [], "select orderkey, partkey, suppkey, quantity, extendedprice, discount, shipdate, shipmode "
                  f'from "{CAT}"."sales_stg"."lineitem_na"', "view")
    eph = node("model", "int_order_lines", [s_orders, s_line],
               f"select o.orderkey, o.custkey, o.orderdate, l.partkey, l.quantity, l.extendedprice from {d}.\"stg_orders\" o "
               f"join {d}.\"stg_lineitem\" l on o.orderkey = l.orderkey", "ephemeral")
    inl = ("with __dbt__cte__int_order_lines as (select o.orderkey, o.custkey, o.orderdate, l.partkey, l.quantity, l.extendedprice "
           f"from {d}.\"stg_orders\" o join {d}.\"stg_lineitem\" l on o.orderkey = l.orderkey) ")
    fct_orders = node("model", "fct_orders", [s_orders, s_cust],
                      f"select o.orderkey, o.custkey, c.mktsegment, o.orderstatus, o.totalprice, o.orderdate from {d}.\"stg_orders\" o "
                      f"join {d}.\"stg_customers\" c on o.custkey = c.custkey", "table")
    dim_c = node("model", "dim_customers", [s_cust, eph],
                 inl + f"select c.custkey, c.name, c.mktsegment, sum(l.extendedprice) as lifetime_revenue from {d}.\"stg_customers\" c "
                 "left join __dbt__cte__int_order_lines l on c.custkey = l.custkey group by 1, 2, 3", "table")
    rev = node("model", "fct_revenue_daily", [fct_orders],
               f"select orderdate, mktsegment, count(*) as orders, sum(totalprice) as revenue from {d}.\"fct_orders\" group by 1, 2", "table")
    ship = node("model", "fct_ship_modes", [s_line],
                f"select shipmode, count(*) as lines, sum(quantity) as units, sum(extendedprice) as revenue from {d}.\"stg_lineitem\" group by 1",
                "table")
    inc = node("model", "daily_orders_inc", [fct_orders],
               f"select orderdate, count(*) as orders from {d}.\"fct_orders\" group by 1", "incremental", unique_key="orderdate")
    seg = node("model", "rpt_segment_revenue", [rev],
               f"select mktsegment, sum(orders) as orders, sum(revenue) as revenue from {d}.\"fct_revenue_daily\" group by 1", "table")
    top = node("model", "rpt_top_customers", [dim_c],
               f"select custkey, name, lifetime_revenue from {d}.\"dim_customers\" order by lifetime_revenue desc limit 50", "table")
    node("test", "not_null_fct_orders_orderkey", [fct_orders], f"select orderkey from {d}.\"fct_orders\" where orderkey is null")
    node("test", "unique_fct_orders_orderkey", [fct_orders], f"select orderkey from {d}.\"fct_orders\" group by 1 having count(*) > 1",
         severity="warn")
    node("test", "not_null_dim_customers_custkey", [dim_c], f"select custkey from {d}.\"dim_customers\" where custkey is null")
    node("test", "relationships_fct_orders_custkey", [fct_orders, dim_c],
         f"select o.custkey from {d}.\"fct_orders\" o left join {d}.\"dim_customers\" c on o.custkey = c.custkey where c.custkey is null")
    node("test", "accepted_values_fct_orders_status", [fct_orders],
         f"select orderstatus from {d}.\"fct_orders\" where orderstatus not in ('F', 'O', 'P')")
    _ = (ship, inc, seg, top)
    return {
        "metadata": {"dbt_schema_version": "https://schemas.getdbt.com/dbt/manifest/v12.json", "project_name": P},
        "nodes": nodes, "sources": {},
    }


# ------------------------------------------------------------------ usage generation


def _filters(rng: random.Random, o: Obj, alias: str, n: int = 2) -> list[str]:
    """WHERE predicates on columns that exist in `o` (real columns and plausible literals)."""
    out: list[str] = []
    p = f"{alias}." if alias else ""
    if o.layer == "mart":
        for col, kind in o.gcols:
            if kind == "date":
                y = rng.choice((1993, 1994, 1995, 1996, 1997))
                out.append(f"{p}{col} >= DATE '{y}-{rng.choice(('01', '04', '07', '10'))}-01'")
            elif kind == "cat" and col in CAT_VALUES:
                out.append(f"{p}{col} = '{rng.choice(CAT_VALUES[col])}'")
            elif kind == "num":
                out.append(f"{p}{col} > {rng.choice((10, 100, 500, 1000))}")
        return out[:n]
    ent = ENTITIES[o.entity]
    have = set(o.cols)
    cand: list[str] = []
    if ent.date and ent.date in have:
        y = rng.choice((1993, 1994, 1995, 1996, 1997))
        q = rng.choice((1, 4, 7, 10))
        cand.append(f"{p}{ent.date} >= DATE '{y}-{q:02d}-01' AND {p}{ent.date} < DATE '{y}-{q + 3 if q < 10 else 12:02d}-28'")
    if ent.status and ent.status[0] in have:
        cand.append(f"{p}{ent.status[0]} = '{rng.choice(ent.status[1])}'")
    for c, vals in ent.cats:
        if c in have:
            cand.append(f"{p}{c} = '{rng.choice(vals)}'")
    for c, lo, hi in ent.nums:
        if c in have:
            cand.append(f"{p}{c} > {rng.randint(lo, hi)}")
    rng.shuffle(cand)
    return cand[:n]


def _group_col(rng: random.Random, o: Obj, alias: str) -> tuple[str, str] | None:
    p = f"{alias}." if alias else ""
    if o.layer == "mart":
        c = rng.choice(o.gcols)
        return f"{p}{c[0]}", c[0]
    ent = ENTITIES[o.entity]
    cands = [ent.status[0]] if ent.status else []
    cands += [c for c, _ in ent.cats] + [c for c in ("nationkey", "regionkey", "custkey", "suppkey", "partkey") if c in ent.raw_cols]
    cands = [c for c in cands if c in o.cols]
    if ent.date and ent.date in o.cols and rng.random() < 0.3:
        return f"date_trunc('month', {p}{ent.date})", ent.date
    if not cands:
        return None
    c = rng.choice(cands)
    return f"{p}{c}", c


def _measure(rng: random.Random, o: Obj, alias: str) -> tuple[str, str]:
    p = f"{alias}." if alias else ""
    if o.layer == "mart":
        m = rng.choice(o.mcols)
        return f"sum({p}{m})", m
    ent = ENTITIES[o.entity]
    ms = [m for m in ent.measures if m in o.cols]
    if not ms:
        return "count(*)", ""
    m = rng.choice(ms)
    return f"{rng.choice(('sum', 'avg', 'max'))}({p}{m})", m


def _select_cols(rng: random.Random, o: Obj) -> list[str]:
    cols = o.cols
    k = min(len(cols), rng.randint(2, 5))
    return rng.sample(cols, k)


@dataclass
class Built:
    sql: str
    parts: list[tuple[Obj, list[str]]]  # (object, columns read)
    kind: str
    out_rows: int = 100


class Catalog:
    """Index over the objects for the usage generator."""

    def __init__(self, objs: list[Obj]) -> None:
        self.objs = objs
        self.by_fqn = {o.fqn: o for o in objs}
        self.by_dom_ent: dict[tuple[str, str], list[Obj]] = {}
        for o in objs:
            self.by_dom_ent.setdefault((o.domain, o.entity), []).append(o)

    def partner(self, rng: random.Random, o: Obj, ent: str) -> Obj | None:
        pool = self.by_dom_ent.get((o.domain, ent)) or [x for (d, e), xs in self.by_dom_ent.items() if e == ent for x in xs]
        pool = [x for x in pool if x.role not in ("abandoned", "huge_cold")]
        same_layer = [x for x in pool if x.layer == o.layer and x.layer != "mart"]
        pool = same_layer or [x for x in pool if x.layer != "mart"] or pool
        return rng.choice(pool) if pool else None

    def expand(self, o: Obj) -> tuple[list[str], list[str]]:
        """(every object in the dependency chain, physical tables)"""
        chain, seen, stack = [], set(), [o.fqn]
        while stack:
            f = stack.pop()
            if f in seen:
                continue
            seen.add(f)
            chain.append(f)
            x = self.by_fqn.get(f)
            if x and x.kind == "view":
                stack.extend(x.deps)
        phys = list(dict.fromkeys(p for f in chain for p in (self.by_fqn[f].phys if f in self.by_fqn else [f]) if not self._is_view(p)))
        return chain, phys

    def _is_view(self, fqn: str) -> bool:
        x = self.by_fqn.get(fqn)
        return bool(x and x.kind == "view")


def build_query(rng: random.Random, cat: Catalog, o: Obj, kind: str) -> Built:
    """One realistic SELECT over object `o` of shape `kind` (point | agg | join | kpi | topn)."""
    if kind == "join":
        j = [x for x in JOINS if x[0] == o.entity] if o.layer != "mart" else []
        if o.layer == "mart" and o.join_col:
            j = [x for x in JOINS if x[0] == o.entity and x[1] == o.join_col]
            j = j or [(o.entity, o.join_col, {"custkey": "customer", "partkey": "part", "suppkey": "supplier", "nationkey": "nation"}.get(o.join_col, "nation"), o.join_col)]
        pj = None
        if j:
            pick = rng.choice(j)
            if o.layer != "mart" and pick[1] not in o.cols:
                pick = None
            if pick:
                p = cat.partner(rng, o, pick[2])
                if p is not None and pick[3] in p.cols:
                    pj = (pick, p)
        if pj is None:
            kind = "agg"
        else:
            (_le, lc, _re, rc), p = pj
            lf = _filters(rng, o, "l", 1)
            rf = _filters(rng, p, "r", 1)
            gcol = _group_col(rng, p, "r")
            meas, _ = _measure(rng, o, "l")
            where = " AND ".join(lf + rf)
            g = gcol[0] if gcol else f"r.{rc}"
            sql = (f"SELECT {g} AS grp, count(*) AS n, {meas} AS total FROM {o.fqn} l JOIN {p.fqn} r ON l.{lc} = r.{rc}"
                   + (f" WHERE {where}" if where else "") + f" GROUP BY {g} ORDER BY total DESC LIMIT {rng.choice((10, 25, 50))}")
            return Built(sql, [(o, [lc] + [c for c in o.src_cols[:3]]), (p, [rc] + [c for c in p.cols[:2]])], "join", 25)
    if kind == "point":
        cols = _select_cols(rng, o)
        f = _filters(rng, o, "", 2)
        lim = rng.choice((10, 100, 1000))
        key = (o.gcols[0][0] if o.layer == "mart" else ENTITIES[o.entity].key)
        if o.layer != "mart" and rng.random() < 0.4 and key in o.cols:
            f = [f"{key} = {rng.randint(1, ENTITIES[o.entity].rows)}"]
            lim = 10
        sql = f"SELECT {', '.join(cols)} FROM {o.fqn}" + (f" WHERE {' AND '.join(f)}" if f else "") + f" LIMIT {lim}"
        return Built(sql, [(o, cols)], "point", lim)
    if kind == "kpi":
        meas, mc = _measure(rng, o, "")
        f = _filters(rng, o, "", 2)
        sql = f"SELECT {meas} AS kpi, count(*) AS n FROM {o.fqn}" + (f" WHERE {' AND '.join(f)}" if f else "")
        return Built(sql, [(o, [mc] if mc else o.cols[:1])], "kpi", 1)
    gcol = _group_col(rng, o, "")
    meas, mc = _measure(rng, o, "")
    f = _filters(rng, o, "", 2)
    where = f" WHERE {' AND '.join(f)}" if f else ""
    if gcol is None:
        sql = f"SELECT {meas} AS total FROM {o.fqn}{where}"
        return Built(sql, [(o, o.cols[:1])], "kpi", 1)
    top = f" ORDER BY total DESC LIMIT {rng.choice((10, 20, 100))}" if kind == "topn" else " ORDER BY 1"
    sql = f"SELECT {gcol[0]} AS grp, count(*) AS n, {meas} AS total FROM {o.fqn}{where} GROUP BY {gcol[0]}{top}"
    return Built(sql, [(o, [c for c in (gcol[1], mc) if c] or o.cols[:1])], kind, 50)


def _zipf_order(objs: list[Obj], rng: random.Random) -> list[float]:
    """Popularity weight per object index: Zipf over a layer-biased shuffled rank (marts rank higher)."""
    mult = {"mart": 4.0, "stg": 1.0, "raw": 0.5}
    keyed = sorted(range(len(objs)), key=lambda i: -(rng.random() ** 0.5) * mult[objs[i].layer] * (3 if objs[i].role == "hot" else 1))
    w = [0.0] * len(objs)
    for rank, i in enumerate(keyed):
        w[i] = 1.0 / (rank + 1) ** 1.15
    return w


def _template_kind(rng: random.Random, tool: str) -> str:
    return rng.choices(("point", "agg", "join", "kpi", "topn"), weights=TOOL_MIX[tool])[0]


def _window(o: Obj, rng: random.Random, days: int) -> tuple[int, int]:
    """Allowed 'days ago' range (lo..hi) in which reads of this object occur."""
    if o.role == "cooling":
        return rng.randint(30, 85), days
    if o.role == "new":
        return 0, rng.randint(10, 60)
    if o.role == "cold":
        return 20, days
    return 0, days


def _snapshot(fqn: str) -> int:
    return 4_000_000_000_000_000_000 + _h(fqn) % 10**12 * 1000 + 7919


def make_event(n: int, seed: int, start: datetime, wall: float, user: str, team: str, tool: str, b: Built, cat: Catalog,
               rng: random.Random, failed: tuple[str, str, str] | None = None) -> dict[str, Any]:
    chain: list[str] = []
    phys: list[str] = []
    cols_of: dict[str, list[str]] = {}
    rows = 1
    for o, cols in b.parts:
        c, p = cat.expand(o)
        chain += c
        phys += p
        rows += max(o.rows, 1)
        for tbl in p:
            cols_of.setdefault(tbl, [])
            cols_of[tbl] += [x for x in (cols if tbl == o.fqn else (o.src_cols or cols)) if x not in cols_of[tbl]]
    chain = list(dict.fromkeys(chain))
    phys = list(dict.fromkeys(phys))
    qid = f"{start:%Y%m%d_%H%M%S}_{n % 100000:05d}_{hashlib_5(seed, n)}"
    end = start + timedelta(seconds=wall)
    inputs = [(t, cols_of.get(t) or ["c"], _snapshot(t), cat.by_fqn[t].rows if t in cat.by_fqn else 1000) for t in phys]
    cpu = wall * rng.uniform(0.4, 0.9)
    stats = dict(physicalInputRows=rows, processedInputRows=rows, physicalInputBytes=rows * 64, processedInputBytes=rows * 64,
                 outputRows=b.out_rows if not failed else 0, outputBytes=b.out_rows * 40)
    first = b.parts[0][0]
    return make_trino_event(
        kind="completed", query_id=qid, sql=b.sql, user=user, source=tool,
        client_tags=[f"team:{team}", f"app:{tool}", "prod", SEED_TAG], query_type="SELECT", inputs=inputs if not failed else (),
        failure=failed, wall_s=wall, cpu_s=cpu, end_time=end, catalog=CAT, schema=first.schema,
        client_info=json.dumps({"app": tool, "group": team}, separators=(",", ":")), tables=chain, **stats,
    )


def hashlib_5(seed: int, n: int) -> str:
    return hashlib.sha1(f"{seed}:{n}".encode()).hexdigest()[:5]


def generate_events(objs: list[Obj], n_queries: int, anchor: datetime, seed: int = 7, days: int = 90) -> list[dict[str, Any]]:
    """Deterministic completed-event bodies for `n_queries` reads over `days` days plus tails for abandoned/huge-cold tables."""
    rng = random.Random(seed)
    cat = Catalog(objs)
    pop = _zipf_order(objs, rng)
    active = [i for i, o in enumerate(objs) if o.role not in ("abandoned", "huge_cold")]
    windows = {i: _window(objs[i], rng, days) for i in active}
    team_names = list(TEAMS)
    # per-team cumulative object weights (domain x layer affinity x popularity)
    cum: dict[str, list[float]] = {}
    for t in team_names:
        spec = TEAMS[t]
        tot, acc = 0.0, []
        for i in active:
            o = objs[i]
            w = pop[i] * spec["domains"].get(o.domain, 0.15) * spec["layers"][o.layer]
            tot += w
            acc.append(tot)
        cum[t] = acc
    users_by_team = {t: TEAMS[t]["users"] for t in team_names}
    tw = [TEAMS[t]["share"] for t in team_names]
    events: list[dict[str, Any]] = []
    for n in range(n_queries):
        team = rng.choices(team_names, weights=tw)[0]
        user = rng.choice(users_by_team[team])
        tool = rng.choice(user_tools(user, team))
        acc = cum[team]
        if acc[-1] <= 0:
            continue
        idx = active[min(bisect.bisect_left(acc, rng.random() * acc[-1]), len(active) - 1)]
        o = objs[idx]
        lo, hi = windows[idx]
        hi = max(hi, lo)
        for _ in range(8):
            d = rng.uniform(lo, hi)
            ts = anchor - timedelta(days=d)
            wk = 1.0 if ts.weekday() < 5 else 0.25
            if rng.random() * 1.5 < wk * (1 + 0.5 * (1 - d / days)):
                break
        hours = (0, 1, 2, 3, 4, 5) if tool in BATCH_TOOLS else range(24)
        hw = [1] * 6 if tool in BATCH_TOOLS else HOUR_WEIGHTS
        hour = rng.choices(list(hours), weights=hw)[0]
        start = ts.replace(hour=hour, minute=rng.randrange(60), second=rng.randrange(60), microsecond=0)
        if start > anchor:
            start -= timedelta(days=1)
        b = build_query(rng, cat, o, _template_kind(rng, tool))
        wall = max(0.05, rng.lognormvariate(math.log(0.8), 0.7) * (1 + math.log10(max(o.rows, 10)) / 3) * (1.5 if b.kind == "join" else 1))
        failed = None
        if rng.random() < 0.02:
            failed = ("COLUMN_NOT_FOUND", "USER_ERROR", f"line 1:8: Column '{rng.choice(('revenue_usd', 'cust_id', 'amount'))}' cannot be resolved")
            b = Built(f"SELECT revenue_usd FROM {o.fqn} LIMIT 10", [(o, o.cols[:1])], "point", 0)
        events.append(make_event(n, seed, start, wall, user, team, tool, b, cat, rng, failed))
    # tails: abandoned tables were last read 125-175 days ago; huge-cold tables once, ~70 days ago
    k = n_queries
    for o in objs:
        if o.role == "abandoned":
            reads, lo, hi = rng.randint(1, 3), 125, 175
        elif o.role == "huge_cold":
            reads, lo, hi = 1, 62, 80
        else:
            continue
        for _ in range(reads):
            k += 1
            team = rng.choice(("data-eng", "data-science", "analytics"))
            user = rng.choice(users_by_team[team])
            tool = rng.choice(user_tools(user, team))
            start = (anchor - timedelta(days=rng.uniform(lo, hi))).replace(microsecond=0)
            b = build_query(rng, cat, o, rng.choice(("agg", "kpi", "point")))
            events.append(make_event(k, seed, start, rng.uniform(0.5, 6.0), user, team, tool, b, cat, rng))
    return events


# ------------------------------------------------------------------ executors


def items(res: Any) -> list[dict[str, Any]]:
    return list(res.get("items", []) if isinstance(res, dict) else res or [])


class Pool:
    """Thread pool with one Trino client per thread."""

    def __init__(self, workers: int, url: str | None = None) -> None:
        self.ex = ThreadPoolExecutor(max_workers=workers)
        self.local = threading.local()
        self.url = url

    def trino(self) -> Trino:
        t = getattr(self.local, "t", None)
        if t is None:
            t = self.local.t = Trino(self.url) if self.url else Trino()
        return t

    def run_sql(self, stmts: list[str]) -> list[tuple[str, str]]:
        def one(s: str) -> tuple[str, str] | None:
            try:
                self.trino().execute(s)
            except TrinoError as e:
                return (s[:120], str(e)[:200])
            return None
        return [r for r in self.ex.map(one, stmts) if r]

    def map(self, fn: Callable[[Any], Any], xs: list[Any]) -> list[Any]:
        return list(self.ex.map(fn, xs))


def existing_objects(trino: Trino, schemas: set[str]) -> dict[str, str]:
    rows = trino.rows(
        f"SELECT table_schema, table_name, table_type FROM {CAT}.information_schema.tables "
        f"WHERE table_schema IN ({', '.join(repr(s) for s in sorted(schemas))})")
    return {f"{CAT}.{r[0]}.{r[1]}": r[2] for r in rows}


def apply_catalog(pool: Pool, objs: list[Obj], log: Callable[[str], None]) -> dict[str, int]:
    tr = pool.trino()
    schemas = sorted({o.schema for o in objs})
    for s in schemas:
        tr.execute(f"CREATE SCHEMA IF NOT EXISTS {CAT}.{s}")
    have = existing_objects(tr, set(schemas))
    created = 0
    failures: list[tuple[str, str]] = []
    for layer in LAYERS:
        todo = [o for o in objs if o.layer == layer and o.fqn not in have]
        # stg/mart views over views: order is fine because every layer only reads the previous one
        failures += pool.run_sql([o.create_sql for o in todo])
        created += len(todo)
        log(f"  layer {layer}: created {len(todo)} object(s)")
    if failures:
        for s, e in failures[:10]:
            log(f"  FAILED {s}: {e}")
    return {"created": created - len(failures), "failed": len(failures), "existing": len(have)}


def setup_federated(pool: Pool, log: Callable[[str], None]) -> list[str]:
    """Views over the source DB catalogs (pushdown) when the `sources` profile is up; returns created fqns."""
    tr = pool.trino()
    cats = {r[0] for r in tr.rows("SHOW CATALOGS")}
    made: list[str] = []
    wanted = [("src_pg", "public", "customers"), ("src_pg", "public", "orders"), ("src_pg", "public", "order_items"),
              ("src_mysql", "shop", "customers"), ("src_mysql", "shop", "orders"), ("src_mysql", "shop", "order_items")]
    avail = [w for w in wanted if w[0] in cats]
    if not avail:
        log("  federated: src_pg / src_mysql catalogs not present (profile 'sources' is down); skipping direct-connection views")
        return made
    tr.execute(f"CREATE SCHEMA IF NOT EXISTS {CAT}.federated")
    for c, s, t in avail:
        name = f"{c.replace('src_', '')}_{t}"
        try:
            # Iceberg views reject timestamp(0) columns (MySQL DATETIME/TIMESTAMP): widen them to precision 6.
            cols = [
                f'CAST("{col}" AS timestamp(6){" with time zone" if "with time zone" in typ else ""}) AS "{col}"'
                if typ.startswith("timestamp(0)") else f'"{col}"'
                for col, typ, *_ in tr.rows(f"DESCRIBE {c}.{s}.{t}")
            ]
            tr.execute(f"CREATE OR REPLACE VIEW {CAT}.federated.{name} AS SELECT {', '.join(cols)} FROM {c}.{s}.{t}")
            made.append(f"{CAT}.federated.{name}")
        except TrinoError as e:
            log(f"  federated {name} failed: {e}")
    return made


# ------------------------------------------------------------------ control-plane steps


def grant_writes(api: Api, pairs: set[tuple[str, str]], log: Callable[[str], None]) -> None:
    try:
        have = {(g["team"], g["catalog"], g["schema_name"]) for g in items(api.call("GET", "/api/v1/workflow_rbac/grants"))}
    except ApiError:
        return
    for team, schema in sorted(pairs):
        if (team, CAT, schema) not in have:
            api.call("POST", "/api/v1/workflow_rbac/grants", {"team": team, "catalog": CAT, "schema_name": schema, "allow_write": True})
            log(f"  grant {team} write on {CAT}.{schema}")


def apply_mvs(api: Api, log: Callable[[str], None], wait_s: float) -> dict[str, int]:
    grant_writes(api, {(m["team"], m["schema"]) for m in MV_SPECS}, log)
    existing = {(m["schema_name"], m["name"]): m for m in items(api.call("GET", "/api/v1/managed_mv/mvs"))}
    created, refreshed = 0, 0
    for spec in MV_SPECS:
        key = (spec["schema"], spec["name"])
        mv = existing.get(key)
        if mv is None:
            body = {"catalog": CAT, "schema_name": spec["schema"], "name": spec["name"], "definition_sql": spec["sql"],
                    "refresh_mode": "replace", "owner": spec["owner"], "team": spec["team"], "description": spec["description"]}
            if spec["cron"]:
                body["refresh_cron"] = spec["cron"]
            try:
                mv = api.call("POST", "/api/v1/managed_mv/mvs", body)
            except ApiError as e:
                log(f"  MV {spec['name']} failed: {e}")
                continue
            created += 1
            log(f"  create managed mv {spec['schema']}.{spec['name']} ({spec['cron'] or 'manual'})")
        if not mv.get("live_version"):
            try:
                api.call("POST", f"/api/v1/managed_mv/mvs/{mv['id']}/refresh", {})
                refreshed += 1
            except ApiError as e:
                log(f"  MV refresh {spec['name']} failed: {e}")
    end = time.monotonic() + wait_s
    while time.monotonic() < end:
        live = [m for m in items(api.call("GET", "/api/v1/managed_mv/mvs")) if m["name"] in {s["name"] for s in MV_SPECS}]
        if live and all(m.get("live_version") for m in live):
            break
        time.sleep(3)
    return {"created": created, "refresh_queued": refreshed}


def apply_dbt(api: Api, pool: Pool, log: Callable[[str], None], run_timeout: float) -> str:
    batches = items(api.call("GET", "/api/v1/import_dbt/batches"))
    done = [b for b in batches if b.get("project") == DBT_PROJECT and b.get("state") == "applied"]
    if done:
        log(f"  dbt project {DBT_PROJECT}: already imported (batch {done[0]['id']})")
        return "exists"
    pool.trino().execute(f"CREATE SCHEMA IF NOT EXISTS {CAT}.{DBT_SCHEMA}")
    grant_writes(api, {("data-eng", DBT_SCHEMA)}, log)
    body = {"manifest": build_dbt_manifest(), "default_catalog": CAT, "team": "data-eng", "dag_name": "shared_dbt_nightly"}
    res = api.call("POST", "/api/v1/import_dbt/apply", body)
    log(f"  dbt import: {res['summary']['managed_mvs']} MVs, {res['summary']['jobs']} jobs, DAG {res['dag_name']}")
    dag_id = res["dag_id"]
    try:
        sched = f"{res['dag_name']}_schedule"
        if sched not in {s["name"] for s in items(api.call("GET", "/api/v1/schedules/schedules"))}:
            api.call("POST", "/api/v1/schedules/schedules", {"name": sched, "target_type": "dag", "target_id": str(dag_id),
                                                              "target_name": res["dag_name"], "cron": "0 3 * * *", "timezone": "UTC"})
        run = api.call("POST", f"/api/v1/dags/dags/{dag_id}/run", {})
        rid = run.get("run_id") or run.get("id")
        end = time.monotonic() + run_timeout
        state = "?"
        while time.monotonic() < end:
            state = api.call("GET", f"/api/v1/dags/runs/{rid}").get("state", "?")
            if state in ("succeeded", "failed", "cancelled"):
                break
            time.sleep(3)
        log(f"  dbt DAG run {rid}: {state}")
    except ApiError as e:
        log(f"  dbt schedule/run skipped: {e}")
    return "imported"


def apply_metadata(api: Api, pool: Pool, objs: list[Obj], log: Callable[[str], None]) -> dict[str, int]:
    """Schema-level contacts (inherited) + per-object contacts and tags for ~86% of objects."""
    for s in sorted({o.schema for o in objs}):
        o = next(x for x in objs if x.schema == s)
        team = o.team
        api.call("PUT", f"/api/v1/gov_tags/objects/{CAT}.{s}/contacts", {
            "owner": _owner(team, s), "team": team, "oncall": f"{team}-oncall@example.com", "support_channel": f"#data-{o.domain}"})
        api.call("PUT", f"/api/v1/gov_tags/objects/{CAT}.{s}/tags", {"tags": {"domain": o.domain, "layer": o.layer}})

    def one(o: Obj) -> int:
        if o.skip_meta:
            return 0
        tags = {"domain": o.domain, "layer": o.layer, "tier": o.tier, "source_system": "tpch" if o.layer == "raw" else "warehouse"}
        if o.entity == "customer":
            tags["contains_pii"] = "true"
        if o.role == "hot":
            tags["certified"] = "true"
        try:
            api.call("PUT", f"/api/v1/gov_tags/objects/{o.fqn}/contacts", {
                "owner": o.owner, "team": o.team, "oncall": f"{o.team}-oncall@example.com", "support_channel": f"#data-{o.domain}"})
            api.call("PUT", f"/api/v1/gov_tags/objects/{o.fqn}/tags", {"tags": tags})
            return 1
        except ApiError:
            return -1
    res = pool.map(one, objs)
    return {"tagged": sum(r == 1 for r in res), "inherit_only": sum(r == 0 for r in res), "failed": sum(r == -1 for r in res)}


def post_events(api_url: str, events: list[dict[str, Any]], concurrency: int, log: Callable[[str], None]) -> int:
    """POST completed events with backoff on 503 (bounded ingest queue). Returns the number of permanent failures."""
    import asyncio

    import httpx

    url = api_url.rstrip("/") + "/api/v1/events/trino"

    async def run() -> int:
        bad = 0
        sem = asyncio.Semaphore(concurrency)
        async with httpx.AsyncClient(timeout=30.0) as client:
            async def one(body: dict[str, Any]) -> None:
                nonlocal bad
                async with sem:
                    for attempt in range(12):
                        try:
                            r = await client.post(url, json=body)
                        except httpx.HTTPError:
                            await asyncio.sleep(0.5)
                            continue
                        if r.status_code < 300:
                            return
                        if r.status_code == 503:
                            await asyncio.sleep(min(0.25 * 2**attempt, 5))
                            continue
                        break
                    bad += 1
            chunk = 1000
            for i in range(0, len(events), chunk):
                await asyncio.gather(*(one(e) for e in events[i:i + chunk]))
                if (i // chunk) % 5 == 4 or i + chunk >= len(events):
                    log(f"  posted {min(i + chunk, len(events))}/{len(events)}")
        return bad
    return asyncio.run(run())


def seeded_event_count(api: Api) -> int:
    try:
        return int(api.call("GET", f"/api/v1/query_events?tag={SEED_TAG}&limit=1").get("total", 0))
    except ApiError:
        return 0


# ------------------------------------------------------------------ main


def backfill_capacity(api: Api, log: Callable[[str], None]) -> int:
    """Roll the seeded events up, then write 30 days of simulated cluster capacity (platform_metrics). Returns problems."""
    try:
        api.call("POST", "/api/v1/platform_metrics/refresh")
        res = api.call("POST", "/api/v1/platform_metrics/capacity/backfill", {"days": 30, "seed": 7})
    except ApiError as e:
        log(f"  capacity backfill skipped: {e}")
        return 0 if e.status in (404, 405) else 1  # 404: the platform_metrics feature is not installed
    log(f"  {res['hours']} simulated hours, {len(res['episodes'])} autoscale/churn episodes (simulated=true; charts say 'seeded history')")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--api", default="http://localhost:8700")
    ap.add_argument("--trino", default=None)
    ap.add_argument("--queries", type=int, default=20000, help="usage queries over the last 90 days")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--skip-events", action="store_true")
    ap.add_argument("--skip-mvs", action="store_true")
    ap.add_argument("--skip-dbt", action="store_true")
    ap.add_argument("--skip-metadata", action="store_true")
    ap.add_argument("--skip-capacity", action="store_true", help="skip the simulated 30-day capacity history (platform_metrics)")
    ap.add_argument("--force-events", action="store_true", help="post events even when seeded events already exist")
    ap.add_argument("--anchor", default=None,
                    help="ISO time the usage history ends at (default now). An earlier run's anchor with the same "
                         "--queries/--seed regenerates identical query ids, so consumers that dedupe by query id skip them")
    ap.add_argument("--before", default=None,
                    help="ISO time: post only events created before it (restores history purged by event retention)")
    ap.add_argument("--dry-run", action="store_true", help="build and summarise the catalog and events without writing anything")
    ap.add_argument("--timeout", type=float, default=240.0)
    args = ap.parse_args()
    t0 = time.monotonic()
    log = print
    objs = build_catalog(args.seed)
    log(f"shared_catalog: plan {summarize(objs)}")
    if args.dry_run:
        evs = generate_events(objs, min(args.queries, 2000), datetime.now(UTC), args.seed)
        log(f"  dry-run: generated {len(evs)} sample events")
        return 0
    api = Api(args.api, "admin")
    pool = Pool(args.workers, args.trino)
    problems = 0

    log("== catalog")
    t = time.monotonic()
    res = apply_catalog(pool, objs, log)
    problems += res["failed"]
    log(f"  {res} in {time.monotonic() - t:.1f}s")
    fed = setup_federated(pool, log)

    if not args.skip_mvs:
        log("== managed MVs")
        log(f"  {apply_mvs(api, log, args.timeout)}")
    if not args.skip_dbt:
        log("== dbt import")
        try:
            apply_dbt(api, pool, log, args.timeout)
        except ApiError as e:
            log(f"  dbt import failed: {e}")
            problems += 1
    if not args.skip_metadata:
        log("== governance metadata")
        t = time.monotonic()
        m = apply_metadata(api, pool, objs, log)
        problems += m["failed"]
        log(f"  {m} in {time.monotonic() - t:.1f}s")

    nev = 0
    if not args.skip_events:
        log("== usage backfill")
        have = seeded_event_count(api)
        if have >= args.queries * 0.9 and not args.force_events:
            log(f"  {have} seeded events already present; skipping (use --force-events)")
        else:
            t = time.monotonic()
            anchor = datetime.fromisoformat(args.anchor) if args.anchor else datetime.now(UTC).replace(microsecond=0)
            evs = generate_events(objs, args.queries, anchor, args.seed)
            if args.before:
                cut = datetime.fromisoformat(args.before)
                evs = [e for e in evs if datetime.fromisoformat(e["createTime"]) < cut]
            log(f"  generated {len(evs)} events in {time.monotonic() - t:.1f}s")
            t = time.monotonic()
            bad = post_events(args.api, evs, 16, log)
            problems += bad
            nev = len(evs)
            log(f"  posted in {time.monotonic() - t:.1f}s ({bad} failed)")
            end, last = time.monotonic() + 300, -1
            while time.monotonic() < end:  # the ingest queue drains after the last 202
                got = seeded_event_count(api)
                if got >= nev + (have if args.before else 0) or got == last:
                    break
                last = got
                time.sleep(5)
            log(f"  stored {seeded_event_count(api)}/{nev} events")
            log("  NOTE: query_events retention defaults to 30 days; set CONSOLE_EVENT_RETENTION_DAYS=200 on the api to keep 90-day history")
    if not args.skip_capacity:
        log("== capacity history (platform_metrics; every row flagged simulated)")
        problems += backfill_capacity(api, log)
    s = summarize(objs)
    log(f"shared_catalog: {s['schemas']} schemas, {s['tables']} tables, {s['views']} views, {len(MV_SPECS)} managed MVs, "
        f"{len(fed)} federated views, {nev} events, {len(all_users())} users, {len(TOOLS)} tools, "
        f"{time.monotonic() - t0:.1f}s" + (f", {problems} problem(s)" if problems else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ApiError, TrinoError) as e:
        print(f"ERROR {e}", file=sys.stderr)
        sys.exit(1)

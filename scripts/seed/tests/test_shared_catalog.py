"""Unit tests for scripts/seed/shared_catalog.py (pure generators; no Trino or API needed)."""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
import shared_catalog as sc
import sqlglot

ANCHOR = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def tables_of(e: dict) -> list[str]:
    return [f"{t['catalog']}.{t['schema']}.{t['table']}" for t in e["metadata"]["tables"]]


@pytest.fixture(scope="module")
def objs() -> list[sc.Obj]:
    return sc.build_catalog(7)


@pytest.fixture(scope="module")
def events(objs: list[sc.Obj]) -> list[dict]:
    return sc.generate_events(objs, 2500, ANCHOR, 7)


def test_catalog_size_and_mix(objs):
    s = sc.summarize(objs)
    assert s["objects"] >= 1000
    assert s["schemas"] == len(sc.DOMAINS) * 3
    assert 0.62 <= s["tables"] / s["objects"] <= 0.80
    assert 0.18 <= s["views"] / s["objects"] <= 0.35
    assert len({o.fqn for o in objs}) == len(objs)
    assert s["abandoned"] >= 30 and s["huge_cold"] == 3 and s["hot"] >= 10


def test_catalog_is_deterministic():
    assert [o.fqn for o in sc.build_catalog(7)] == [o.fqn for o in sc.build_catalog(7)]


def test_every_create_statement_parses_and_dependencies_exist(objs):
    names = {o.fqn for o in objs}
    for o in objs:
        sqlglot.parse_one(o.create_sql, read="trino")
        for d in o.deps:
            assert d in names, f"{o.fqn} depends on missing {d}"
        assert o.phys and all(p in names for p in o.phys)
        assert all(next(x for x in objs if x.fqn == p).kind != "view" for p in o.phys)


def test_layers_read_the_previous_layer(objs):
    by = {o.fqn: o for o in objs}
    for o in objs:
        if o.layer == "stg":
            assert by[o.deps[0]].layer == "raw"
        if o.layer == "mart":
            assert by[o.deps[0]].layer == "stg"


def test_roles(objs):
    legacy_raw = [o for o in objs if o.variant == "legacy" and o.layer == "raw"]
    assert legacy_raw and all(o.role == "abandoned" for o in legacy_raw)
    assert sum(o.role == "huge_cold" for o in objs) == 3
    assert all(o.rows > 1_000_000 for o in objs if o.role == "huge_cold")


def test_mv_specs_have_varied_crons_owners_and_parse():
    assert len(sc.MV_SPECS) == 10
    crons = {m["cron"] for m in sc.MV_SPECS if m["cron"]}
    assert len(crons) >= 6 and "*/15 * * * *" in crons and "0 * * * *" in crons and "0 6 * * *" in crons
    assert len({m["team"] for m in sc.MV_SPECS}) >= 6
    assert any(m["cron"] is None for m in sc.MV_SPECS)
    for m in sc.MV_SPECS:
        sqlglot.parse_one(m["sql"], read="trino")
        assert len(m["cron"].split()) == 5 if m["cron"] else True


def test_dbt_manifest_shape():
    m = sc.build_dbt_manifest()
    nodes = m["nodes"]
    kinds = Counter(n["resource_type"] for n in nodes.values())
    assert kinds["model"] >= 10 and kinds["test"] >= 4
    assert all(n["compiled_code"] for n in nodes.values())
    assert Counter(n["config"].get("materialized") for n in nodes.values() if n["resource_type"] == "model") >= Counter(
        {"view": 3, "table": 4, "ephemeral": 1, "incremental": 1})
    for n in nodes.values():
        for d in n["depends_on"]["nodes"]:
            assert d in nodes


def test_events_are_deterministic_and_unique(objs):
    a = sc.generate_events(objs, 300, ANCHOR, 7)
    b = sc.generate_events(objs, 300, ANCHOR, 7)
    assert a == b
    ids = [e["metadata"]["queryId"] for e in a]
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"\d{8}_\d{6}_\d{5}_[a-z0-9]{5}", i) for i in ids)


def test_event_sql_parses_and_has_inputs(events):
    joins = 0
    for e in events:
        sql = e["metadata"]["query"]
        sqlglot.parse_one(sql, read="trino")
        assert e["metadata"]["tables"]
        if "failureInfo" not in e:
            assert e["ioMetadata"]["inputs"], sql
        joins += " JOIN " in sql
    assert joins > len(events) * 0.08


def test_joins_use_real_keys(events):
    pat = re.compile(r"ON l\.(\w+) = r\.(\w+)")
    pairs = Counter()
    for e in events:
        m = pat.search(e["metadata"]["query"])
        if m:
            assert m.group(1) == m.group(2)
            pairs[m.group(1)] += 1
    assert set(pairs) <= {"custkey", "orderkey", "partkey", "suppkey", "nationkey"}
    assert pairs["custkey"] > 0


def test_users_teams_tools_counts(events):
    users = {e["context"]["user"] for e in events}
    tools = {e["context"]["source"] for e in events}
    teams = {t.split(":", 1)[1] for e in events for t in e["context"]["clientTags"] if t.startswith("team:")}
    assert len(sc.all_users()) >= 40 and len(sc.TEAMS) == 12 and len(sc.TOOLS) >= 15
    assert len(users) >= 38 and len(teams) == 12 and len(tools) >= 15
    assert all(sc.SEED_TAG in e["context"]["clientTags"] for e in events)


def test_power_law_and_time_window(objs, events):
    reads = Counter()
    for e in events:
        for t in tables_of(e):
            reads[t] += 1
    top = sorted(reads.values(), reverse=True)
    assert top[0] > 10 * top[len(top) // 2] and len(reads) > 300
    ends = [datetime.fromisoformat(e["endTime"].rstrip("Z")[:26]).replace(tzinfo=UTC) for e in events]
    assert max(ends) <= ANCHOR + timedelta(seconds=30)
    assert (ANCHOR - min(ends)).days <= 180


def test_abandoned_tables_have_no_reads_in_the_last_120_days(objs, events):
    abandoned = {o.fqn for o in objs if o.role == "abandoned"}
    for e in events:
        end = datetime.fromisoformat(e["endTime"].rstrip("Z")[:26]).replace(tzinfo=UTC)
        if abandoned & set(tables_of(e)):
            assert end < ANCHOR - timedelta(days=120)

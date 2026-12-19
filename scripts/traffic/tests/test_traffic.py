import json
import random
from datetime import UTC, datetime, timedelta

import pytest

import backfill
import traffic
import trafficcfg
from events import make_trino_event

ANCHOR = datetime(2026, 12, 18, 12, tzinfo=UTC)


@pytest.fixture(scope="module")
def cfg():
    return trafficcfg.load_config()


@pytest.fixture(scope="module")
def registry():
    return trafficcfg.load_registry()


@pytest.fixture(scope="module")
def queries(cfg, registry):
    return backfill.generate(cfg, registry, 42, ANCHOR)


def test_config_shape(cfg):
    assert len(cfg["teams"]) == 5
    assert all(len(t["users"]) == 3 for t in cfg["teams"])
    assert {"dbt", "tableau", "superset", "jupyter", "airflow", "trino-cli", "app-orders"} == set(cfg["sources"])


def test_identity_labels(cfg):
    who = trafficcfg.pick_identity(cfg, random.Random(1))
    assert who.tags[0] == f"team:{who.team}" and who.tags[-1] == "prod"
    assert json.loads(who.client_info) == {"app": who.app, "group": who.team}


def test_teams_json(cfg):
    t = trafficcfg.build_teams_json(cfg)
    assert len(t["teams"]) == 5 and len(t["members"]) == 15
    assert {m["match_type"] for m in t["mappings"]} == {"client_info_group"}
    assert json.loads(trafficcfg.TEAMS_PATH.read_text()) == t  # committed file is in sync


def test_backfill_spans_30_days(queries):
    assert (queries[-1].start - queries[0].start) >= timedelta(days=29)
    assert queries[0].start >= ANCHOR - timedelta(days=30)
    assert queries[-1].end <= ANCHOR + timedelta(minutes=5)


def test_backfill_reproducible(cfg, registry, queries):
    again = backfill.generate(cfg, registry, 42, ANCHOR)
    assert [(q.start, q.sql, q.wall) for q in again] == [(q.start, q.sql, q.wall) for q in queries]
    other = backfill.generate(cfg, registry, 43, ANCHOR)
    assert [q.sql for q in other] != [q.sql for q in queries]


def test_no_unknown_fqns(queries, registry):
    known = backfill.Graph(registry).known
    seen = {t for q in queries for t in q.tables} | {i[0] for q in queries for i in q.inputs}
    seen |= {q.output[0] for q in queries if q.output}
    assert seen and seen <= known, seen - known


def test_users_sources_and_failures(queries):
    assert len({q.who.user for q in queries}) >= 5
    assert len({q.who.source for q in queries}) >= 4
    failed = [q for q in queries if q.failure]
    assert {q.failure[0] for q in failed} >= {"COLUMN_NOT_FOUND", "TABLE_NOT_FOUND", "EXCEEDED_TIME_LIMIT"}
    assert 0.02 < len(failed) / len(queries) < 0.2


def test_event_pairs_valid(queries):
    pairs = backfill.to_events(queries[:50], 42)
    ids = set()
    for created, completed in pairs:
        assert "statistics" not in created and "statistics" in completed
        assert created["metadata"]["queryId"] == completed["metadata"]["queryId"]
        ids.add(created["metadata"]["queryId"])
        assert completed["context"]["clientInfo"]
    assert len(ids) == 50


def test_diurnal_peak(queries):
    adhoc = [q for q in queries if q.scenario is None and q.query_type == "SELECT"]
    peak = sum(1 for q in adhoc if 9 <= q.start.hour <= 16)
    night = sum(1 for q in adhoc if q.start.hour < 5)
    assert peak > 4 * night


def test_one_scenario_per_cause(queries):
    by_cause = {c: [q for q in queries if q.scenario == c] for c in backfill.ANOMALY_CAUSES}
    assert all(by_cause.values())
    q = by_cause["queued_spike"][-1]
    assert q.stats["queuedTime"] >= 100
    assert len({q.sql for q in queries if q.scenario == "plan_flip"}) == 1
    pairs = {c: backfill.to_events(v, 1) for c, v in by_cause.items()}
    # alternate plan hash
    def from_plan(ev):
        return ev[1]["metadata"]["jsonPlan"]
    base = [q for q in queries if q.sql == by_cause["plan_flip"][0].sql and q.scenario is None]
    assert from_plan(backfill.to_events(base[:1], 1)[0]) != from_plan(pairs["plan_flip"][0])
    # input totalRecords +40%
    inp = [q for q in queries if q.sql == by_cause["input_growth"][0].sql]
    assert inp[-1].inputs[0][3] / inp[-2].inputs[0][3] > 1.35
    # slow operator, planning spike
    ops = [json.loads(o) for o in by_cause["slow_operator"][-1].stats["operatorSummaries"]]
    assert max(float(o["addInputWall"][:-2]) for o in ops) > 10 * min(float(o["addInputWall"][:-2]) for o in ops)
    assert by_cause["planning_spike"][-1].stats["planningTime"] >= 30
    # 4x slow with >= 20 normal runs
    runs = [q for q in queries if q.sql == by_cause["slow_4x"][0].sql]
    normal = [q.wall for q in runs if q.scenario is None]
    assert len(normal) >= 20
    assert runs[-1].wall > 3 * (sum(normal) / len(normal))


def test_snapshot_ids_grow(queries):
    snaps = [i[2] for q in queries if q.tables == ["iceberg.kpi.kpi_top_customers"] for i in q.inputs
             if i[0].endswith("mart_customer_ltv__v1")]
    assert snaps == sorted(snaps) and len(set(snaps)) > 5


def test_vendored_builder_matches_shape():
    ev = make_trino_event(inputs=[("a.b.c", ["x"], 5, 99)], client_info='{"g":1}')
    assert ev["ioMetadata"]["inputs"][0]["connectorInfo"] == {"snapshotId": 5, "totalRecords": "99"}
    assert ev["context"]["clientInfo"] == '{"g":1}'


def test_live_templates(cfg):
    rng = random.Random(3)
    who = trafficcfg.pick_identity(cfg, rng)
    for kind in cfg["weights"]:
        sql, _ = traffic.build_query(kind, rng, "sf1", 0.1, who)
        assert sql.strip()
    assert traffic.build_query("timeout", rng, "sf1", 0.1, who)[1] == {"query_max_run_time": "1s"}
    assert traffic.parse_days("30d") == 30

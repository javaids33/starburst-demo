"""Pure detection maths and one test per cause rule."""

from __future__ import annotations

import random

from starkey_api.features.anomalies import detect


def runs(n=20, center=10.0, jitter=0.4, seed=1, **extra):
    rnd = random.Random(seed)
    return [dict(wall_s=center + rnd.uniform(-jitter, jitter), queued_s=0.1, planning_s=0.2, cpu_s=center * 0.8,
                 physical_input_bytes=1_000_000, plan_hash="p1", **extra) for _ in range(n)]


def base_of(rs):
    return detect.compute_baseline(rs)


def test_slow_run_flagged_ratio_about_four():
    hit = detect.detect(40.0, base_of(runs()))
    assert hit and hit["direction"] == "slower" and 3.7 < hit["ratio"] < 4.3 and hit["zscore"] > 3.5


def test_small_deviation_not_flagged():
    assert detect.detect(10.5, base_of(runs())) is None


def test_under_min_runs_never_flagged():
    assert detect.detect(40.0, base_of(runs(n=9))) is None
    assert detect.detect(40.0, base_of(runs(n=10))) is not None


def test_min_wall_and_ratio_gates():
    b = base_of(runs(center=0.5, jitter=0.01))
    assert detect.detect(1.9, b) is None  # < 2s
    assert detect.detect(10.0, b)["direction"] == "slower"
    b2 = base_of(runs(center=10, jitter=0.01))
    assert detect.detect(14.0, b2) is None  # ratio 1.4 < 1.5


def test_faster_flagged():
    hit = detect.detect(3.0, base_of(runs()))
    assert hit and hit["direction"] == "faster" and hit["ratio"] <= 0.5


def test_mad_floor_prevents_zero_division():
    b = base_of([dict(wall_s=10.0)] * 12)
    assert b["mad_wall"] == 0
    assert detect.detect(11.0, b) is None
    assert detect.detect(30.0, b) is not None


def test_severity():
    assert detect.severity("slower", 4.0, 10) == "high"
    assert detect.severity("slower", 2.0, 5) == "medium"
    assert detect.severity("faster", 0.1, -9) == "low"


def causes(run, rs=None, prior=None):
    rs = rs or runs()
    full = dict(wall_s=40.0, queued_s=0.1, planning_s=0.2, cpu_s=32.0, physical_input_bytes=1_000_000, plan_hash="p1")
    full.update(run)
    return detect.find_causes(full, base_of(rs), prior if prior is not None else rs)


def names(cs):
    return [c["cause"] for c in cs]


def test_cause_queueing():
    cs = causes(dict(queued_s=25.0, cpu_s=5.0, resource_group="global.adhoc"))
    assert cs[0]["cause"] == "queueing" and cs[0]["resource_group"] == "global.adhoc"
    assert "connector_latency" not in names(cs)


def test_cause_queueing_vs_baseline_multiple():
    cs = causes(dict(queued_s=5.0, wall_s=40.0))  # 12% of wall but 50x baseline
    assert names(cs)[0] == "queueing"


def test_cause_plan_change():
    assert names(causes(dict(plan_hash="p2")))[0] == "plan_change"


def test_cause_data_growth_bytes():
    cs = causes(dict(physical_input_bytes=1_500_000))
    assert names(cs) == ["data_growth"] and cs[0]["bytes_ratio"] == 1.5


def test_cause_data_growth_snapshot_records():
    def io(snap, rec):
        return [{"fqn": "iceberg.s.t", "snapshotId": snap, "totalRecords": rec, "physicalInputRows": rec}]
    rs = [dict(r, io_inputs=io(1, 1000)) for r in runs()]
    cs = causes(dict(io_inputs=io(2, 1400)), rs)
    assert "data_growth" in names(cs)
    # same snapshot -> no growth cause; snapshot changed but only +10% -> none either
    assert "data_growth" not in names(causes(dict(io_inputs=io(1, 1400)), rs))
    assert "data_growth" not in names(causes(dict(io_inputs=io(2, 1100)), rs))


def test_cause_planning_slow():
    cs = causes(dict(planning_s=5.0, cpu_s=30.0))
    assert names(cs) == ["planning_slow"]


def test_cause_connector_latency_with_dominant_operator():
    ops = [
        {"operatorType": "TableScanOperator", "planNodeId": "3", "addInputWall": "1.00ms",
         "getOutputWall": "30.50s", "finishWall": "0.00ns"},
        {"operatorType": "FilterAndProjectOperator", "planNodeId": "2", "addInputWall": "2.00s",
         "getOutputWall": "0.1s"},
    ]
    cs = causes(dict(cpu_s=4.0, operator_summaries=ops))
    assert names(cs) == ["connector_latency"]
    assert cs[0]["dominant_operator"]["operator"] == "TableScanOperator"
    assert cs[0]["dominant_operator"]["wall_s"] > 30


def test_connector_latency_needs_stable_bytes_and_low_cpu():
    assert "connector_latency" not in names(causes(dict(cpu_s=30.0)))
    assert "connector_latency" not in names(causes(dict(cpu_s=4.0, physical_input_bytes=1_190_000 * 2)))


def test_unknown_when_nothing_matches():
    assert names(causes(dict())) == ["unknown"]


def test_all_matches_are_reported_in_order():
    cs = causes(dict(queued_s=30.0, plan_hash="p9", physical_input_bytes=2_000_000))
    assert names(cs) == ["queueing", "plan_change", "data_growth"]

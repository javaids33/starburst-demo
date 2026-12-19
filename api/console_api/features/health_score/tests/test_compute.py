from __future__ import annotations

from console_api.features.health_score.compute import (
    DEFAULT_WEIGHTS,
    normalize_weights,
    product_score,
    score_table,
)


def table(**kw):
    base = dict(sla_state="ok", checks=3, pass_rate=100.0, writes=10, failed=0, open_incident=False,
                queries_30d=5, weights=DEFAULT_WEIGHTS)
    base.update(kw)
    return score_table(**base)


def test_healthy_table_scores_at_least_95():
    s = table()
    assert s["score"] >= 95 and s["flags"] == []


def test_breach_drops_at_least_40():
    assert table()["score"] - table(sla_state="breached")["score"] >= 40


def test_missing_inputs_flag_not_error():
    s = table(sla_state=None, checks=0, pass_rate=None, writes=0)
    assert set(s["flags"]) == {"no_sla", "no_checks"}
    assert s["freshness_score"] == 70 and s["quality_score"] == 70 and s["reliability_score"] == 100


def test_reliability_failures_and_incident():
    s = table(writes=10, failed=5, open_incident=True)
    assert s["reliability_score"] == 30
    assert "open_incident" in s["flags"] and "write_failures" in s["flags"]
    assert table(writes=0, failed=0, open_incident=True)["reliability_score"] == 80


def test_weight_change_reflected():
    a = table(sla_state="breached")
    b = table(sla_state="breached", weights={"freshness": 0.0, "quality": 1, "reliability": 0})
    assert b["score"] == 100 and a["score"] < b["score"]
    assert normalize_weights({"freshness": 0, "quality": 0, "reliability": 0}) == DEFAULT_WEIGHTS


def test_product_usage_weighted_mean_and_worst():
    p = product_score([
        {"fqn": "a.b.c", "score": 100, "usage_weight": 3},
        {"fqn": "a.b.d", "score": 40, "usage_weight": 1},
    ])
    assert p["score"] == 85 and p["worst"] == {"fqn": "a.b.d", "score": 40}
    q = product_score([{"fqn": "x", "score": 100, "usage_weight": 0}, {"fqn": "y", "score": 50, "usage_weight": 0}])
    assert q["score"] == 75
    assert product_score([])["score"] is None


def test_upstream_breach_and_held_lower_freshness_and_reliability():
    from console_api.features.health_score.compute import score_table

    base = dict(sla_state="ok", checks=1, pass_rate=100.0, writes=4, failed=0, open_incident=False,
                queries_30d=1, weights={"freshness": 0.4, "quality": 0.4, "reliability": 0.2})
    healthy = score_table(**base)
    ub = score_table(**base, upstream_breached=["iceberg.a.src"])
    held = score_table(**base, held=True)
    assert healthy["score"] == 100.0 and healthy["flags"] == []
    assert ub["freshness_score"] == 60.0 and "upstream_breached" in ub["flags"]
    assert ub["details"]["upstream_breached"] == ["iceberg.a.src"]
    assert held["freshness_score"] == 60.0 and held["reliability_score"] == 85.0
    assert "held_by_upstream" in held["flags"] and held["score"] < ub["score"]


def test_breached_own_sla_not_raised_by_upstream_cap():
    from console_api.features.health_score.compute import freshness_component

    assert freshness_component("breached", 1, False)[0] == 0.0

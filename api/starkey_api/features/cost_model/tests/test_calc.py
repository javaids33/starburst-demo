from datetime import UTC, datetime

from starkey_api.features.cost_model.calc import cluster_cost, compute_cost, pick_pricing

P = {
    "id": 1,
    "effective_from": datetime(1970, 1, 1, tzinfo=UTC),
    "model": "vcpu_hour",
    "vcpu_hour_usd": 0.04,
    "node_hour_usd": 0.40,
    "vcpus_per_node": 8,
    "mem_gb_hour_usd": 0.005,
    "scan_tb_usd": 5.0,
    "cluster_nodes": 1,
}


def test_cpu_hour_costs_vcpu_price():
    c = compute_cost({"cpu_s": 3600, "wall_s": 10}, P)
    assert c["cost_cpu_usd"] == 0.04
    assert c["cost_total_usd"] == 0.04


def test_mem_and_scan():
    gb_hour = 1024**3 * 3600
    c = compute_cost({"cpu_s": 0, "wall_s": 1, "cumulative_memory": 2 * gb_hour, "physical_input_bytes": 2e12}, P)
    assert abs(c["cost_mem_usd"] - 0.01) < 1e-12
    assert abs(c["cost_scan_usd"] - 10.0) < 1e-9


def test_mem_fallback_to_peak_times_wall():
    c = compute_cost({"cpu_s": 0, "wall_s": 3600, "cumulative_memory": None, "peak_user_memory_bytes": 1024**3}, P)
    assert abs(c["cost_mem_usd"] - 0.005) < 1e-12


def test_node_hour_model_floor_and_cap():
    p = {**P, "model": "node_hour"}
    idle = compute_cost({"cpu_s": 0, "wall_s": 3600}, p)
    assert abs(idle["cost_total_usd"] - 0.40 * 0.05) < 1e-12
    busy = compute_cost({"cpu_s": 3600 * 100, "wall_s": 3600}, p)
    assert abs(busy["cost_total_usd"] - 0.40) < 1e-12
    assert compute_cost({"cpu_s": 1, "wall_s": 0}, p)["cost_total_usd"] == 0


def test_null_metrics_are_zero():
    assert compute_cost({}, P)["cost_total_usd"] == 0


def test_pick_pricing_effective_from():
    new = {**P, "id": 2, "effective_from": datetime(2026, 1, 1, tzinfo=UTC), "vcpu_hour_usd": 0.08}
    assert pick_pricing([new, P], datetime(2025, 6, 1, tzinfo=UTC))["id"] == 1
    assert pick_pricing([new, P], datetime(2026, 6, 1, tzinfo=UTC))["id"] == 2
    assert pick_pricing([], None) is None


def test_cluster_cost():
    assert abs(cluster_cost({"cluster_nodes": 3, "node_hour_usd": 0.4}, 10) - 12.0) < 1e-9
    assert cluster_cost(None, 5) == 0.0

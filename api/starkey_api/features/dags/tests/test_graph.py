from __future__ import annotations

import pytest

from starkey_api.features.dags.graph import DagError, layers, normalize_graph

from .conftest import edges, nodes


def test_cycle_path_reported() -> None:
    with pytest.raises(DagError) as ei:
        normalize_graph(nodes("a", "b", "c"), edges(("a", "b"), ("b", "c"), ("c", "a")))
    msg = str(ei.value)
    assert msg.startswith("cycle detected: ")
    path = msg.split(": ", 1)[1].split(" -> ")
    assert path[0] == path[-1] and set(path) == {"a", "b", "c"}
    # path follows real edges
    pairs = {("a", "b"), ("b", "c"), ("c", "a")}
    assert all((x, y) in pairs for x, y in zip(path, path[1:], strict=False))


def test_cycle_behind_acyclic_prefix() -> None:
    with pytest.raises(DagError, match="cycle detected"):
        normalize_graph(nodes("s", "a", "b"), edges(("s", "a"), ("a", "b"), ("b", "a")))


def test_structural_rules() -> None:
    with pytest.raises(DagError, match="self edge"):
        normalize_graph(nodes("a"), edges(("a", "a")))
    with pytest.raises(DagError, match="unknown node"):
        normalize_graph(nodes("a"), edges(("a", "z")))
    with pytest.raises(DagError, match="duplicate"):
        normalize_graph(nodes("a", "a"), [])
    with pytest.raises(DagError, match="at least one"):
        normalize_graph([], [])
    with pytest.raises(DagError, match="trigger_rule"):
        normalize_graph([{"key": "a", "job_name": "a", "trigger_rule": "nope"}], [])


def test_node_limit() -> None:
    ok = [{"key": f"n{i}", "job_name": "a"} for i in range(200)]
    assert len(normalize_graph(ok, [])[0]) == 200
    with pytest.raises(DagError, match="at most 200"):
        normalize_graph([*ok, {"key": "n200", "job_name": "a"}], [])


def test_layers_diamond() -> None:
    n, e = normalize_graph(nodes("a", "b", "c"), edges(("a", "c"), ("b", "c")))
    assert layers(n, e) == [["a", "b"], ["c"]]

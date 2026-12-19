"""Pure unit tests for the suggestion engine (no database)."""

from __future__ import annotations

from ..engine import suggest

A, B, C = (
    ("a", "11111111-1111-1111-1111-111111111111"),
    ("b", "22222222-2222-2222-2222-222222222222"),
    (
        "c",
        "33333333-3333-3333-3333-333333333333",
    ),
)


def nodes(*pairs: tuple[str, str]) -> list[dict]:
    return [{"key": k, "job_id": j} for k, j in pairs]


def edges(*pairs: tuple[str, str]) -> list[dict]:
    return [{"from": a, "to": b} for a, b in pairs]


def w(job: str, fqn: str, n: int = 1) -> dict:
    return {"job_id": job, "fqn": fqn, "direction": "write", "n": n}


def r(job: str, fqn: str, n: int = 1) -> dict:
    return {"job_id": job, "fqn": fqn, "direction": "read", "n": n}


def pairs(items: list[dict]) -> list[tuple[str, str]]:
    return [(i["from"], i["to"]) for i in items]


def test_ctas_then_read_suggests_edge() -> None:
    items = suggest(nodes(A, B), [], [w(A[1], "iceberg.s.x"), r(B[1], "iceberg.s.x")])
    assert pairs(items) == [("a", "b")]
    assert items[0]["from_job_id"] == A[1] and items[0]["to_job_id"] == B[1]
    assert items[0]["tables"] == ["iceberg.s.x"]
    assert items[0]["confidence"] == 1


def test_no_suggestion_without_shared_table_or_outside_dag() -> None:
    assert suggest(nodes(A, B), [], [w(A[1], "t.x"), r(B[1], "t.y")]) == []
    # B is not a node of this DAG
    assert suggest(nodes(A), [], [w(A[1], "t.x"), r(B[1], "t.x")]) == []


def test_existing_order_is_not_suggested() -> None:
    assert suggest(nodes(A, B), edges(("a", "b")), [w(A[1], "t.x"), r(B[1], "t.x")]) == []
    # already ordered transitively through C
    io = [w(A[1], "t.x"), r(B[1], "t.x")]
    assert suggest(nodes(A, B, C), edges(("a", "c"), ("c", "b")), io) == []


def test_cycle_creating_pairs_are_filtered() -> None:
    # existing B -> A; observation says A writes x and B reads x, so A -> B would close a cycle
    assert suggest(nodes(A, B), edges(("b", "a")), [w(A[1], "t.x"), r(B[1], "t.x")]) == []


def test_mutual_suggestions_keep_only_the_stronger_acyclic_one() -> None:
    io = [
        w(A[1], "t.x"),
        r(B[1], "t.x", n=5),  # A -> B confidence 5
        w(B[1], "t.y"),
        r(A[1], "t.y", n=2),  # B -> A confidence 2
    ]
    items = suggest(nodes(A, B), [], io)
    assert pairs(items) == [("a", "b")]
    assert items[0]["confidence"] == 5


def test_confidence_counts_distinct_reads_and_dismissed_are_skipped() -> None:
    io = [w(A[1], "t.x"), r(B[1], "t.x", n=3), w(C[1], "t.z"), r(B[1], "t.z", n=1)]
    items = suggest(nodes(A, B, C), [], io)
    assert pairs(items) == [("a", "b"), ("c", "b")]
    assert items[0]["confidence"] == 3
    assert pairs(suggest(nodes(A, B, C), [], io, dismissed=[("a", "b")])) == [("c", "b")]


def test_self_read_of_own_output_is_not_an_edge() -> None:
    assert suggest(nodes(A), [], [w(A[1], "t.x"), r(A[1], "t.x")]) == []

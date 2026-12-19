"""reachable(): distances prefer live paths over stale edges (no Postgres needed)."""

from __future__ import annotations

from typing import Any

from console_api.features.lineage import graph as g


class FakeDb:
    def __init__(self, walk_rows: list[dict[str, Any]]) -> None:
        self.walk_rows = walk_rows

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        if "WITH RECURSIVE" in sql:
            assert "path_stale" in sql
            return self.walk_rows
        return [{"id": i, "kind": "view"} for i in args[0]]


def _row(dst: str, distance: int, path: list[str], path_stale: bool) -> dict[str, Any]:
    return {"src": path[-2], "dst": dst, "edge_type": "view", "run_count": 1, "last_query_id": None,
            "stale": path_stale, "distance": distance, "path": path, "path_stale": path_stale}


async def test_stale_direct_edge_does_not_shorten_distance() -> None:
    # src -> mid -> top is live; an old src -> top edge (view since redefined) is stale
    rows = [
        _row("mid", 1, ["src", "mid"], False),
        _row("top", 1, ["src", "top"], True),
        _row("top", 2, ["src", "mid", "top"], False),
    ]
    out = await g.reachable(FakeDb(rows), "src", "down", 5)
    assert [(n["fqn"], n["distance"], n.get("stale", False)) for n in out] == [("mid", 1, False), ("top", 2, False)]


async def test_node_only_reachable_via_stale_edge_is_kept_and_flagged() -> None:
    rows = [_row("old", 1, ["src", "old"], True)]
    out = await g.reachable(FakeDb(rows), "src", "down", 5)
    assert out == [{"fqn": "old", "kind": "view", "distance": 1, "path": ["src", "old"], "stale": True}]

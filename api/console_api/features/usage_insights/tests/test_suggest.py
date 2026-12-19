from __future__ import annotations

import pytest

from console_api.features.usage_insights import suggest as sg
from console_api.features.usage_insights.tests.test_store_pg import CUS, ORD, seed
from console_api.testing import make_ctx


@pytest.mark.parametrize(
    "text,want",
    [
        ("SELECT * FROM a JOIN b ON ", "join_on"),
        ("SELECT * FROM a x JOIN b AS y ON x.id = y.id AND ", "join_on"),
        ("select * from a join b on x.", "join_on"),
        ("SELECT * FROM a JOIN b ON a.id = b.id WHERE ", "where"),
        ("SELECT * FROM a WHERE x = 1 AND ", "where"),
        ("SELECT * FROM a WHERE x = 1 AND y", "where"),
        ("SELECT * FROM a WHERE x = ", None),
        ("SELECT * FROM a WHERE x = 1 GROUP BY ", None),
        ("SELECT * FROM a JOIN b ON a.id = b.id ", None),
        ("SELECT 1; SELECT * FROM a WHERE ", "where"),
        ("SELECT ", None),
    ],
)
def test_context_detection(text, want):
    assert sg.context(text) == want


def test_sources_resolve_aliases_and_defaults():
    src = sg.sources("SELECT * FROM orders o JOIN iceberg.m.customer AS c ON ", "iceberg", "m")
    assert src == [
        {"fqn": ORD, "alias": "o", "ref": "o"},
        {"fqn": CUS, "alias": "c", "ref": "c"},
    ]
    src = sg.sources("SELECT * FROM iceberg.m.orders JOIN iceberg.m.customer ON ", None, None)
    assert [s["ref"] for s in src] == ["orders", "customer"] and all(s["alias"] == "" for s in src)


@pytest.mark.pg_features("usage_insights")
async def test_join_on_suggestion_uses_aliases_and_labels_people(pg_db):
    await seed(pg_db)
    ctx = make_ctx(db=pg_db, admins="root")
    sql = "SELECT * FROM iceberg.m.orders o JOIN iceberg.m.customer c ON "
    items = await sg.suggest(ctx, "u1", sql, len(sql), None, None)
    assert items[0]["label"] == "o.custkey = c.custkey"
    assert "used by 4 people" in items[0]["detail"] and items[0]["score"] > 1000
    # already typed conditions are not suggested again
    sql2 = sql + "o.custkey = c.custkey AND "
    assert await sg.suggest(ctx, "u1", sql2, len(sql2), None, None) == []
    # a user who cannot read the tables gets nothing
    assert await sg.suggest(ctx, "outsider", sql, len(sql), None, None) == []


@pytest.mark.pg_features("usage_insights")
async def test_where_suggestions_are_common_filters(pg_db):
    await seed(pg_db)
    ctx = make_ctx(db=pg_db, admins="root")
    sql = "SELECT * FROM iceberg.m.orders WHERE "
    items = await sg.suggest(ctx, "u1", sql, None, None, None)
    assert items[0]["label"] == "status = ?" and items[0]["insert_text"] == "status = "
    assert "used by 4 people" in items[0]["detail"]
    sql = "SELECT * FROM iceberg.m.orders o JOIN iceberg.m.customer c ON o.custkey = c.custkey WHERE "
    labels = [i["label"] for i in await sg.suggest(ctx, "u1", sql, len(sql), None, None)]
    assert "o.status = ?" in labels
    assert await sg.suggest(ctx, "u1", "SELECT 1", None, None, None) == []

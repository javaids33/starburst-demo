"""query_editor unit tests (no Postgres: FakeDb scripts the SQL layer)."""

from __future__ import annotations

from starkey_api.features.query_editor.router import like_pattern, normalize_tags
from starkey_api.testing import FakeDb, app_client

HISTORY_ROW = {
    "query_id": "20260101_000000_00001_x",
    "state": "FINISHED",
    "sql": "SELECT 1",
    "end_time": None,
    "wall_s": 0.5,
    "output_rows": 1,
    "error_code": None,
}


def test_normalize_tags_strips_drops_empty_and_dedupes_in_order():
    assert normalize_tags([" a ", "", "b", "a", "   ", "c", "b"]) == ["a", "b", "c"]


def test_like_pattern_escapes_wildcards_and_backslash():
    assert like_pattern("50%_\\x") == "%50\\%\\_\\\\x%"
    assert like_pattern("plain") == "%plain%"


async def test_history_filters_on_editor_source_and_caller():
    db = FakeDb().when(r"FROM query_events", [HISTORY_ROW])
    async with app_client(["query_editor"], db=db, user="alice") as client:
        r = await client.get("/api/v1/query_editor/history?limit=5")
    assert r.status_code == 200
    assert r.json()[0]["query_id"] == HISTORY_ROW["query_id"]
    (sql, args) = db.calls("FROM query_events")[0]
    assert "source = 'starkey-editor'" in sql
    assert args == ("alice", 5)


async def test_history_all_users_is_admin_only():
    db = FakeDb().when(r"FROM query_events", [])
    async with app_client(["query_editor"], db=db, user="bob", admins="alice") as client:
        denied = await client.get("/api/v1/query_editor/history?mine=false")
        assert denied.status_code == 403
    async with app_client(["query_editor"], db=db, user="alice", admins="alice") as client:
        ok = await client.get("/api/v1/query_editor/history?mine=false")
        assert ok.status_code == 200
    (_, args) = db.calls("FROM query_events")[-1]
    assert args == (50,)  # no user filter for the admin view


async def test_non_uuid_saved_id_is_404_without_touching_the_db():
    db = FakeDb()
    async with app_client(["query_editor"], db=db, user="alice") as client:
        r = await client.get("/api/v1/query_editor/saved/not-a-uuid")
    assert r.status_code == 404
    assert db.calls() == []


async def test_create_validates_title_and_sql():
    db = FakeDb()
    async with app_client(["query_editor"], db=db, user="alice") as client:
        r = await client.post("/api/v1/query_editor/saved", json={"title": "", "sql": "SELECT 1"})
        assert r.status_code == 422
        r = await client.post("/api/v1/query_editor/saved", json={"title": "t", "sql": ""})
        assert r.status_code == 422

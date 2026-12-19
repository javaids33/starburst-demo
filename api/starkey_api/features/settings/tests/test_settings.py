"""settings unit tests: preference validation and round trip (in-memory DB), SHOW SESSION listing, About."""

from __future__ import annotations

import json
from typing import Any

import pytest

from starkey_api.core.trino import TrinoError
from starkey_api.features.settings.service import (
    DEFAULT_PREFS,
    PrefsError,
    apply_patch,
    filter_items,
    session_rows_to_items,
    with_defaults,
)
from starkey_api.testing.db import FakeDb, app_client
from starkey_api.testing.trino import FakeTrino

SESSION_COLUMNS = ["Name", "Value", "Default", "Type", "Description"]


def _session_rows(n: int = 120) -> list[list[Any]]:
    rows: list[list[Any]] = [
        ["query_max_run_time", "100.00d", "100.00d", "varchar", "Maximum run time of a query"],
        ["query_max_execution_time", "100.00d", "100.00d", "varchar", "Maximum execution time"],
        ["join_distribution_type", "AUTOMATIC", "AUTOMATIC", "varchar", "Join distribution type"],
    ]
    for i in range(n):
        rows.append([f"prop_{i:03d}", "x", "x", "varchar", f"generated property {i}"])
    return rows


class MemDb(FakeDb):
    """FakeDb that remembers settings_prefs rows so PUT then GET round-trips."""

    def __init__(self) -> None:
        super().__init__()
        self.store: dict[str, Any] = {}

    async def fetchrow(self, sql: str, *args: Any):
        self.executed.append((sql, args))
        if "FROM settings_prefs" in sql:
            prefs = self.store.get(args[0])
            return {"prefs": prefs} if prefs is not None else None
        return None

    async def execute(self, sql: str, *args: Any) -> int:
        self.executed.append((sql, args))
        if "INSERT INTO settings_prefs" in sql:
            self.store[args[0]] = args[1].obj
            return 1
        return 0


class SessionTrino(FakeTrino):
    def __init__(self, *, down: bool = False, info_version: str | None = "484") -> None:
        super().__init__()
        self.down = down
        self.info_version = info_version
        self.when(r"^\s*SHOW SESSION", SESSION_COLUMNS, _session_rows())

    async def execute(self, sql: str, **kw: Any):
        if self.down:
            raise OSError("connection refused")
        return await super().execute(sql, **kw)

    async def rest_get(self, path: str, user: str | None = None):
        if self.down:
            raise OSError("connection refused")
        return {"nodeVersion": {"version": self.info_version}} if self.info_version else {}


# ---------------------------------------------------------------- unit: validation


def test_defaults_when_nothing_stored():
    prefs = with_defaults({})
    assert prefs == DEFAULT_PREFS
    assert prefs is not DEFAULT_PREFS  # callers get a copy


def test_apply_patch_sets_and_clears_keys():
    raw = apply_patch({}, {"theme": "dark", "editor_font_size": 16, "default_catalog": "iceberg"})
    assert raw == {"theme": "dark", "editor_font_size": 16, "default_catalog": "iceberg"}
    cleared = apply_patch(raw, {"theme": None, "default_catalog": ""})
    assert cleared == {"editor_font_size": 16}


def test_session_defaults_are_stringified_and_replaced():
    raw = apply_patch({}, {"session_defaults": {"query_max_run_time": "30m", "spill_enabled": True, "n": 3}})
    assert raw["session_defaults"] == {"query_max_run_time": "30m", "spill_enabled": "true", "n": "3"}
    again = apply_patch(raw, {"session_defaults": {"join_distribution_type": "BROADCAST"}})
    assert again["session_defaults"] == {"join_distribution_type": "BROADCAST"}


@pytest.mark.parametrize(
    "patch",
    [
        {"theme": "neon"},
        {"editor_font_size": 5},
        {"editor_font_size": 99},
        {"editor_font_size": True},
        {"default_catalog": 'a"b'},
        {"default_schema": "a;b"},
        {"session_defaults": {"a;b": "1"}},
        {"session_defaults": {"x": "1\n2"}},
        {"session_defaults": {"x": ""}},
        {"session_defaults": {"x": [1]}},
        {"session_defaults": {f"p{i}": "1" for i in range(201)}},
        {"unknown_key": 1},
    ],
)
def test_apply_patch_rejects_invalid(patch):
    with pytest.raises(PrefsError):
        apply_patch({}, patch)


def test_session_rows_and_filter():
    items = session_rows_to_items(SESSION_COLUMNS, _session_rows(3))
    assert items[0] == {
        "name": "query_max_run_time",
        "value": "100.00d",
        "default": "100.00d",
        "type": "varchar",
        "description": "Maximum run time of a query",
    }
    assert [i["name"] for i in filter_items(items, "MAX_RUN")] == ["query_max_run_time"]
    assert len(filter_items(items, "generated")) == 3
    assert filter_items(items, "") == items


# ---------------------------------------------------------------- API: prefs


async def test_prefs_round_trip_and_defaults():
    db = MemDb()
    async with app_client(["settings"], user="alice", db=db, trino=SessionTrino()) as c:
        first = await c.get("/api/v1/settings/prefs")
        assert first.status_code == 200
        assert first.json() == {"user": "alice", "prefs": DEFAULT_PREFS}

        put = await c.put(
            "/api/v1/settings/prefs",
            json={
                "theme": "dark",
                "default_catalog": "iceberg",
                "editor_font_size": 15,
                "session_defaults": {"query_max_run_time": "30m"},
            },
        )
        assert put.status_code == 200, put.text
        assert put.json()["prefs"]["session_defaults"] == {"query_max_run_time": "30m"}

        again = await c.get("/api/v1/settings/prefs")
    body = again.json()["prefs"]
    assert body["theme"] == "dark"
    assert body["default_catalog"] == "iceberg"
    assert body["default_schema"] is None
    assert body["editor_font_size"] == 15
    assert body["session_defaults"] == {"query_max_run_time": "30m"}
    # the stored row is per user and holds only explicit keys
    assert db.store["alice"] == {
        "theme": "dark",
        "default_catalog": "iceberg",
        "editor_font_size": 15,
        "session_defaults": {"query_max_run_time": "30m"},
    }


async def test_prefs_are_per_user():
    db = MemDb()
    async with app_client(["settings"], user="alice", db=db, trino=SessionTrino()) as c:
        await c.put("/api/v1/settings/prefs", json={"theme": "light"})
    async with app_client(["settings"], user="bob", db=db, trino=SessionTrino()) as c:
        r = await c.get("/api/v1/settings/prefs")
    assert r.json()["prefs"]["theme"] == "system"


async def test_put_rejects_bad_values_with_400():
    db = MemDb()
    async with app_client(["settings"], user="alice", db=db, trino=SessionTrino()) as c:
        bad_theme = await c.put("/api/v1/settings/prefs", json={"theme": "neon"})
        bad_name = await c.put("/api/v1/settings/prefs", json={"session_defaults": {"a;b": "1"}})
        unknown_field = await c.put("/api/v1/settings/prefs", json={"nope": 1})
    assert bad_theme.status_code == 400
    assert bad_name.status_code == 400
    assert unknown_field.status_code == 422
    assert db.store == {}


async def test_put_rejects_session_property_trino_does_not_know():
    db = MemDb()
    async with app_client(["settings"], user="alice", db=db, trino=SessionTrino()) as c:
        r = await c.put("/api/v1/settings/prefs", json={"session_defaults": {"not_a_real_prop": "1"}})
        ok = await c.put("/api/v1/settings/prefs", json={"session_defaults": {"query_max_run_time": "1h"}})
    assert r.status_code == 400 and "not_a_real_prop" in r.text
    assert ok.status_code == 200
    assert db.store["alice"]["session_defaults"] == {"query_max_run_time": "1h"}


async def test_put_saves_format_valid_session_defaults_when_trino_down():
    db = MemDb()
    async with app_client(["settings"], user="alice", db=db, trino=SessionTrino(down=True)) as c:
        r = await c.put("/api/v1/settings/prefs", json={"session_defaults": {"query_max_run_time": "1h"}})
    assert r.status_code == 200
    assert db.store["alice"]["session_defaults"] == {"query_max_run_time": "1h"}


# ---------------------------------------------------------------- API: session properties


async def test_session_properties_lists_more_than_100_including_query_max_run_time():
    t = SessionTrino()
    async with app_client(["settings"], user="alice", trino=t) as c:
        all_items = await c.get("/api/v1/settings/session-properties")
        filtered = await c.get("/api/v1/settings/session-properties?q=max_run")
    assert all_items.status_code == 200, all_items.text
    body = all_items.json()
    assert body["total"] == len(body["items"]) >= 100
    assert any(i["name"] == "query_max_run_time" for i in body["items"])
    assert [i["name"] for i in filtered.json()["items"]] == ["query_max_run_time"]
    sql_calls = [c["sql"] for c in t.calls]
    assert "SHOW SESSION" in sql_calls
    assert t.calls[0]["source"] == "starkey-settings"
    assert t.calls[0]["user"] == "alice"


async def test_session_properties_503_when_trino_down():
    async with app_client(["settings"], user="alice", trino=SessionTrino(down=True)) as c:
        r = await c.get("/api/v1/settings/session-properties")
    assert r.status_code == 503


async def test_session_properties_503_on_trino_error():
    t = FakeTrino().when(r"SHOW SESSION", error=TrinoError("boom", "X", "USER_ERROR"))
    async with app_client(["settings"], user="alice", trino=t) as c:
        r = await c.get("/api/v1/settings/session-properties")
    assert r.status_code == 503


# ---------------------------------------------------------------- API: about


async def test_about_lists_features_and_versions():
    async with app_client(["settings"], user="alice", trino=SessionTrino()) as c:
        r = await c.get("/api/v1/settings/about")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["versions"]["trino"] == "484"
    assert body["versions"]["starkey_api"]
    ids = {f["id"]: f for f in body["features"]}
    assert ids["settings"]["status"] == "ok"
    assert body["features_ok"] >= 1
    assert body["links"]["trino_ui"].endswith("/ui")
    json.dumps(body)  # JSON-serialisable


async def test_about_still_renders_when_trino_down():
    async with app_client(["settings"], user="alice", trino=SessionTrino(down=True)) as c:
        r = await c.get("/api/v1/settings/about")
    assert r.status_code == 200
    assert r.json()["versions"]["trino"] is None

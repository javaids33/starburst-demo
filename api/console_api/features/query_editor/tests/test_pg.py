"""query_editor against real Postgres (pg_db fixture; skipped when CONSOLE_TEST_DATABASE_URL is unset).

Acceptance: CRUD + ownership rules (403/404), duplicate, star toggle, history within seconds of ingest.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from console_api.core.event_mapping import map_event
from console_api.core.events import write_event
from console_api.testing import app_client
from console_api.testing.events import make_trino_event

pytestmark = pytest.mark.pg_features("query_editor")
BASE = "/api/v1/query_editor"


def _h(user: str) -> dict[str, str]:
    return {"X-Console-User": user}


async def _create(client, user: str, **over):
    body = {
        "title": "Top customers",
        "sql": "SELECT * FROM iceberg.demo.customers",
        "tags": ["  revenue ", "", "revenue"],
    }
    body.update(over)
    r = await client.post(f"{BASE}/saved", json=body, headers=_h(user))
    assert r.status_code == 200, r.text
    return r.json()


async def test_crud_and_ownership(pg_db):
    async with app_client(["query_editor"], db=pg_db) as client:
        row = await _create(client, "alice")
        sid = row["id"]
        assert row["owner"] == "alice" and row["shared"] is False and row["starred"] is False
        assert row["tags"] == ["revenue"]  # trimmed, deduped

        # private: other users get 404 on read and write
        assert (await client.get(f"{BASE}/saved/{sid}", headers=_h("bob"))).status_code == 404
        assert (await client.put(f"{BASE}/saved/{sid}", json={"title": "x"}, headers=_h("bob"))).status_code == 404
        assert (await client.delete(f"{BASE}/saved/{sid}", headers=_h("bob"))).status_code == 404

        # owner update
        r = await client.put(f"{BASE}/saved/{sid}", json={"title": "Renamed", "shared": True}, headers=_h("alice"))
        assert r.status_code == 200 and r.json()["title"] == "Renamed" and r.json()["shared"] is True

        # shared: readable by others, writes are 403
        assert (await client.get(f"{BASE}/saved/{sid}", headers=_h("bob"))).status_code == 200
        assert (await client.put(f"{BASE}/saved/{sid}", json={"title": "x"}, headers=_h("bob"))).status_code == 403
        assert (await client.delete(f"{BASE}/saved/{sid}", headers=_h("bob"))).status_code == 403

        # null on a NOT NULL field is rejected
        assert (await client.put(f"{BASE}/saved/{sid}", json={"title": None}, headers=_h("alice"))).status_code == 422

        r = await client.delete(f"{BASE}/saved/{sid}", headers=_h("alice"))
        assert r.status_code == 200 and r.json() == {"id": sid, "deleted": True}
        assert (await client.get(f"{BASE}/saved/{sid}", headers=_h("alice"))).status_code == 404


async def test_list_visibility_and_filters(pg_db):
    async with app_client(["query_editor"], db=pg_db) as client:
        a_private = await _create(client, "alice", title="alice private", description="secret")
        a_shared = await _create(client, "alice", title="alice shared", shared=True, tags=["ops"])
        b_shared = await _create(client, "bob", title="bob shared", shared=True, tags=["ops"])
        c_private = await _create(client, "carol", title="carol private")

        r = await client.get(f"{BASE}/saved", headers=_h("alice"))
        assert r.status_code == 200
        ids = {i["id"] for i in r.json()["items"]}
        assert ids == {a_private["id"], a_shared["id"], b_shared["id"]}
        assert r.json()["total"] == 3
        assert c_private["id"] not in ids

        mine = await client.get(f"{BASE}/saved?mine=true", headers=_h("alice"))
        assert {i["id"] for i in mine.json()["items"]} == {a_private["id"], a_shared["id"]}

        by_tag = await client.get(f"{BASE}/saved?tag=ops", headers=_h("alice"))
        assert {i["id"] for i in by_tag.json()["items"]} == {a_shared["id"], b_shared["id"]}

        by_q = await client.get(f"{BASE}/saved?q=SECRET", headers=_h("alice"))  # matches description, case-insensitive
        assert [i["id"] for i in by_q.json()["items"]] == [a_private["id"]]

        carol = await client.get(f"{BASE}/saved", headers=_h("carol"))
        assert {i["id"] for i in carol.json()["items"]} == {c_private["id"], a_shared["id"], b_shared["id"]}


async def test_duplicate_copies_to_caller(pg_db):
    async with app_client(["query_editor"], db=pg_db) as client:
        src = await _create(client, "alice", shared=True, description="d", catalog="iceberg", schema_name="demo")
        r = await client.post(f"{BASE}/saved/{src['id']}/duplicate", headers=_h("bob"))
        assert r.status_code == 200
        copy = r.json()
        assert copy["id"] != src["id"]
        assert copy["owner"] == "bob" and copy["shared"] is False and copy["starred"] is False
        assert copy["title"] == "Top customers (copy)" and copy["sql"] == src["sql"]
        assert copy["catalog"] == "iceberg" and copy["schema_name"] == "demo" and copy["tags"] == ["revenue"]

        private = await _create(client, "alice", title="hidden")
        assert (await client.post(f"{BASE}/saved/{private['id']}/duplicate", headers=_h("bob"))).status_code == 404


async def test_star_toggle_is_per_user(pg_db):
    async with app_client(["query_editor"], db=pg_db) as client:
        src = await _create(client, "alice", shared=True)
        sid = src["id"]
        r = await client.post(f"{BASE}/saved/{sid}/star", headers=_h("bob"))
        assert r.status_code == 200 and r.json()["starred"] is True
        assert (await client.get(f"{BASE}/saved/{sid}", headers=_h("alice"))).json()["starred"] is False
        assert (await client.get(f"{BASE}/saved/{sid}", headers=_h("bob"))).json()["starred"] is True
        r = await client.post(f"{BASE}/saved/{sid}/star", headers=_h("bob"))
        assert r.json()["starred"] is False
        assert r.json()["updated_at"] == src["updated_at"]  # starring does not bump updated_at

        private = await _create(client, "alice", title="hidden")
        assert (await client.post(f"{BASE}/saved/{private['id']}/star", headers=_h("bob"))).status_code == 404


async def test_history_shows_editor_run_immediately(pg_db):
    qid = f"20260101_000000_{uuid.uuid4().hex[:8]}_hist"
    ended = dt.datetime.now(dt.UTC)
    body = make_trino_event(
        "completed",
        query_id=qid,
        sql="SELECT 42 AS answer",
        user="alice",
        source="console-editor",
        state="FINISHED",
        end_time=ended,
        wall_s=0.25,
    )
    ev = map_event(body)
    assert ev is not None
    await write_event(pg_db, ev)
    # a run from another source must not appear in alice's editor history
    other = make_trino_event(
        "completed",
        query_id=qid + "_ui",
        sql="SELECT 7",
        user="alice",
        source="console-ui",
        state="FINISHED",
        end_time=ended,
    )
    await write_event(pg_db, map_event(other))

    async with app_client(["query_editor"], db=pg_db) as client:
        r = await client.get(f"{BASE}/history", headers=_h("alice"))
        assert r.status_code == 200
        items = r.json()
        assert [i["query_id"] for i in items] == [qid]
        assert items[0]["state"] == "FINISHED" and items[0]["sql"] == "SELECT 42 AS answer"
        assert items[0]["wall_s"] == pytest.approx(0.25)
        assert (await client.get(f"{BASE}/history?q=answer", headers=_h("alice"))).json()[0]["query_id"] == qid
        assert (await client.get(f"{BASE}/history", headers=_h("bob"))).json() == []
        assert (await client.get(f"{BASE}/history?mine=false", headers=_h("bob"))).status_code == 403

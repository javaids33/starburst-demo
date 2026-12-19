from datetime import UTC, datetime, timedelta
from typing import Any

from console_api.features.gov_owner_inference.service import OwnerInferenceService, canonical_fqn, process_once
from console_api.testing import FakeDb, app_client, make_ctx

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _ev(seq: int, user: str, out: str | None = "iceberg.demo.orders", state: str = "FINISHED", **kw: Any) -> dict:
    return {
        "completed_seq": seq,
        "state": state,
        "user_name": user,
        "output_table": out,
        "end_time": NOW + timedelta(seconds=seq),
        "create_time": NOW,
        "groups": kw.get("groups", ["grp-a"]),
    }


class FakeGov:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def add_suggestion(self, fqn, field, value, source, confidence=None, rationale=None):
        self.calls.append((fqn, field, value, source, confidence, rationale))
        return len(self.calls)


class FakeTeams:
    def __init__(self, mapping: dict[str, str]) -> None:
        self.mapping = mapping

    async def team_of_user(self, user: str):
        return self.mapping.get(user)


def _ctx(rows: list[dict], *, sa: list[str] = (), writers: list[dict] = (), contacts_owner: bool = False):
    db = FakeDb()
    db.when(r"FROM query_events_completed", rows)
    db.when(r"FROM gov_owner_inference_service_accounts", [{"user_name": u} for u in sa])
    db.when(r"FROM gov_owner_inference_writers w", list(writers))
    ctx = make_ctx(db=db)
    return ctx, db


async def test_insert_by_alice_counts_as_writer_and_is_consumed_once():
    ctx, db = _ctx([_ev(1, "alice")])
    n = await OwnerInferenceService(ctx).consume()
    assert n == 1
    upserts = db.calls("INSERT INTO gov_owner_inference_writers")
    assert len(upserts) == 1
    fqn, user, writes, _ts, groups = upserts[0][1]
    assert (fqn, user, writes, groups) == ("iceberg.demo.orders", "alice", 1, ["grp-a"])


async def test_created_only_and_non_finished_events_are_ignored():
    ctx, db = _ctx([_ev(1, "alice", state="RUNNING"), _ev(2, "bob", out=None), _ev(3, "carol", out="")])
    await OwnerInferenceService(ctx).consume()
    assert db.calls("INSERT INTO gov_owner_inference_writers") == []


async def test_service_accounts_are_skipped_as_writers():
    ctx, db = _ctx([_ev(1, "etl-bot"), _ev(2, "alice")], sa=["etl-bot"])
    await OwnerInferenceService(ctx).consume()
    users = [c[1][1] for c in db.calls("INSERT INTO gov_owner_inference_writers")]
    assert users == ["alice"]


async def test_suggest_top_writer_owner_with_confidence_share_and_team_fallback():
    gov = FakeGov()
    writers = [
        {"fqn": "iceberg.demo.orders", "user_name": "alice", "writes": 3, "last_groups": ["grp-a"]},
        {"fqn": "iceberg.demo.orders", "user_name": "bob", "writes": 1, "last_groups": ["grp-b"]},
        {"fqn": "iceberg.demo.solo", "user_name": "alice", "writes": 2, "last_groups": []},
    ]
    ctx, _ = _ctx([], writers=writers)
    ctx.registry.register("service", "gov_tags", gov)
    ctx.registry.register("service", "teams", FakeTeams({"alice": "data-eng"}))
    counts = await process_once(ctx)
    assert counts["tables"] == 2
    owners = {c[0]: c for c in gov.calls if c[1] == "contact.owner"}
    assert owners["iceberg.demo.orders"][2] == "alice"
    assert owners["iceberg.demo.orders"][3] == "inferred"
    assert owners["iceberg.demo.orders"][4] == 0.75
    assert owners["iceberg.demo.solo"][4] == 1.0
    teams = {c[0]: c[2] for c in gov.calls if c[1] == "contact.team"}
    assert teams == {"iceberg.demo.orders": "data-eng", "iceberg.demo.solo": "data-eng"}


async def test_team_falls_back_to_first_group_when_no_team_membership():
    gov = FakeGov()
    writers = [{"fqn": "iceberg.demo.t", "user_name": "dave", "writes": 1, "last_groups": ["ops", "x"]}]
    ctx, _ = _ctx([], writers=writers)
    ctx.registry.register("service", "gov_tags", gov)
    await OwnerInferenceService(ctx).suggest()
    assert ("iceberg.demo.t", "contact.team", "ops", "inferred", 1.0, "1 of 1 writes in the last 90 days") in gov.calls


async def test_suggest_without_gov_tags_is_a_noop():
    ctx, _ = _ctx([], writers=[{"fqn": "a.b.c", "user_name": "x", "writes": 1, "last_groups": []}])
    assert await OwnerInferenceService(ctx).suggest() == {"tables": 0, "owner": 0, "team": 0}


def test_canonical_fqn_rejects_bad_names():
    assert canonical_fqn("Iceberg.Demo.Orders") == "iceberg.demo.orders"
    for bad in ("", "a..b", "a b.c", "1.2.3.4.5"):
        try:
            canonical_fqn(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} accepted")


async def test_writers_endpoint_and_invalid_fqn():
    rows = [{"fqn": "iceberg.demo.orders", "user_name": "alice", "writes": 2, "last_write_at": NOW, "last_groups": []}]
    db = FakeDb().when(r"FROM gov_owner_inference_writers WHERE fqn", rows)
    async with app_client(["gov_tags", "gov_owner_inference"], db=db, user="alice") as c:
        r = await c.get("/api/v1/gov_owner_inference/writers", params={"fqn": "Iceberg.Demo.Orders"})
        assert r.status_code == 200
        assert r.json()["items"][0]["user_name"] == "alice"
        assert (await c.get("/api/v1/gov_owner_inference/writers", params={"fqn": "a b"})).status_code == 422


async def test_admin_guards_on_run_and_service_accounts():
    db = FakeDb()
    async with app_client(["gov_tags", "gov_owner_inference"], db=db, user="bob", admins="alice") as c:
        assert (await c.post("/api/v1/gov_owner_inference/run")).status_code == 403
        assert (
            await c.post("/api/v1/gov_owner_inference/service-accounts", json={"user_name": "etl"})
        ).status_code == 403
        assert (await c.delete("/api/v1/gov_owner_inference/service-accounts/etl")).status_code == 403
        assert (await c.get("/api/v1/gov_owner_inference/service-accounts")).status_code == 200
    async with app_client(["gov_tags", "gov_owner_inference"], db=db, user="alice", admins="alice") as c:
        assert (
            await c.post("/api/v1/gov_owner_inference/service-accounts", json={"user_name": "etl"})
        ).status_code == 201
        assert (
            await c.post("/api/v1/gov_owner_inference/service-accounts", json={"user_name": "a b"})
        ).status_code == 422
        assert (await c.post("/api/v1/gov_owner_inference/run")).status_code == 200

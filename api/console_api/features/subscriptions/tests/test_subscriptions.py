from typing import Any

from console_api.features.subscriptions import service
from console_api.testing import FakeDb, app_client, make_ctx

T, V = "iceberg.s.t", "iceberg.s.v"
FEATS = ["incidents", "notify", "subscriptions"]


class StubLineage:
    async def downstream(self, fqn: str, depth: int = 5) -> list[dict[str, Any]]:
        if fqn == T:
            return [{"fqn": V, "kind": "view", "distance": 1, "path": [T, V]}]
        return []


class StubNotify:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send(self, **kw: Any) -> list[int]:
        self.sent.append(kw)
        return [1]


def sub(id: int, subject: str, who: str = "u", **kw: Any) -> dict[str, Any]:
    return {"id": id, "subject_fqn": subject, "subscriber": who, "channel_id": None,
            "include_upstream": True, "kinds": [], "min_severity": "info", **kw}


def setup(subs: list[dict[str, Any]], claimed: bool = True):
    db = FakeDb()
    db.when("FROM subscriptions_subs WHERE subject_fqn", lambda sql, a: [s for s in subs if s["subject_fqn"] in a[0]])
    db.when("INSERT INTO subscriptions_deliveries", [{"sub_id": 1}] if claimed else [])
    ctx = make_ctx(db=db)
    notify = StubNotify()
    ctx.registry.register("service", "lineage", StubLineage())
    ctx.registry.register("service", "notify", notify)
    return ctx, notify, db


EVT = {"id": 7, "fqn": T, "kind": "write_failed", "severity": "warning", "title": "x", "detail": {"error": "boom"}}


async def test_view_subscriber_gets_path_once() -> None:
    ctx, notify, _ = setup([sub(1, V)])
    assert await service.on_incident_opened(ctx, EVT) == [1]
    m = notify.sent[0]
    assert f"{T} -> {V}" in m["body"] and "boom" in m["body"]
    assert m["recipients"] == ["u"] and m["fqn"] == V and m["dedup_key"] == "sub:1:7"
    assert m["title"] == f"Upstream {T} write_failed"


async def test_duplicate_delivery_suppressed() -> None:
    ctx, notify, _ = setup([sub(1, V)], claimed=False)
    assert await service.on_incident_opened(ctx, EVT) == []
    assert notify.sent == []


async def test_run_failed_on_output_follows_lineage() -> None:
    ctx, notify, _ = setup([sub(1, V)])
    await service.on_incident_opened(ctx, {**EVT, "kind": "run_failed", "detail": {"error": "job died"}})
    assert "job died" in notify.sent[0]["body"] and notify.sent[0]["kind"] == "run_failed"


async def test_unrelated_and_filters() -> None:
    ctx, notify, _ = setup([
        sub(1, "iceberg.s.other"),
        sub(2, V, include_upstream=False),
        sub(3, V, kinds=["run_failed"]),
        sub(4, V, min_severity="critical"),
        sub(5, T, who="direct", include_upstream=False),
    ])
    done = await service.on_incident_opened(ctx, EVT)
    assert done == [5]
    assert notify.sent[0]["recipients"] == ["direct"] and notify.sent[0]["body"].startswith(T)


async def test_deleted_sub_is_silent() -> None:
    ctx, notify, _ = setup([])
    assert await service.on_incident_opened(ctx, EVT) == []
    assert notify.sent == []


async def test_no_lineage_degrades_to_direct() -> None:
    ctx, notify, _ = setup([sub(1, V), sub(2, T)])
    class Boom:
        async def downstream(self, fqn: str, depth: int = 5) -> list[dict[str, Any]]:
            raise RuntimeError("down")

    ctx.registry.register("service", "lineage", Boom())
    done = await service.on_incident_opened(ctx, EVT)
    assert 2 in done


async def test_resolved_notifies_same_subscribers() -> None:
    ctx, notify, db = setup([sub(1, V)])
    db.when("FROM subscriptions_deliveries d JOIN", [sub(1, V)])
    assert await service.on_incident_resolved(ctx, {**EVT, "resolution": "fixed"}) == [1]
    assert notify.sent[0]["title"].startswith("Resolved") and notify.sent[0]["dedup_key"] == "sub:1:7:resolved"


async def test_simulate_matches_delivery() -> None:
    ctx, notify, _ = setup([sub(1, V)])
    async with app_client(FEATS, ctx=ctx, user="u") as c:
        r = await c.post("/api/v1/subscriptions/simulate", json={"fqn": T, "kind": "write_failed"})
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["subscriber"] == "u" and item["path"] == [T, V]
    assert (await service.on_incident_opened(ctx, EVT)) == [item["sub_id"]]


async def test_create_and_delete_permissions() -> None:
    db = FakeDb()
    row = sub(9, V, who="alice")
    db.when("INSERT INTO subscriptions_subs", [row])
    db.when(r"SELECT \* FROM subscriptions_subs WHERE id", [row])
    ctx = make_ctx(db=db)
    async with app_client(FEATS, ctx=ctx, user="alice") as c:
        r = await c.post("/api/v1/subscriptions/subs", json={"subject_fqn": V})
        assert r.status_code == 201
        assert db.calls("INSERT INTO subscriptions_subs")[0][1][1] == "alice"
        assert (await c.post("/api/v1/subscriptions/subs", json={"subject_fqn": "bad"})).status_code == 422
        assert (await c.delete("/api/v1/subscriptions/subs/9")).status_code == 200
    async with app_client(FEATS, ctx=make_ctx(db=db), user="mallory") as c:
        assert (await c.delete("/api/v1/subscriptions/subs/9")).status_code == 403


class UpLineage:
    async def upstream(self, fqn: str, depth: int = 5) -> list[dict[str, Any]]:
        return [{"fqn": T, "path": [T, V]}] if fqn == V else []


async def test_enrich_state_and_last_notified() -> None:
    db = FakeDb()
    inc = {"id": 7, "fqn": T, "kind": "write_failed", "severity": "warning", "title": "x", "opened_at": "t"}
    db.when("FROM incidents_incidents", [inc])
    db.when("FROM subscriptions_deliveries", [{"sub_id": 1, "incident_id": 7, "sent_at": "2026-01-01"}])
    ctx = make_ctx(db=db)
    ctx.registry.register("service", "lineage", UpLineage())
    out = await service.enrich(ctx, [sub(1, V), sub(2, T), sub(3, "iceberg.s.z")])
    assert out[0]["state"] == "upstream_failed" and out[0]["incident"]["id"] == 7
    assert out[0]["last_notified_at"] == "2026-01-01" and out[0]["cause_path"] == [T, V]
    assert out[1]["state"] == "failed"
    assert out[2]["state"] == "ok" and out[2]["incident"] is None and out[2]["last_notified_at"] is None

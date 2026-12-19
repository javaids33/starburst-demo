"""profile_to_check unit tests: FakeDb/FakeTrino, no Postgres or Trino needed."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from console_api.features.profile_to_check import service
from console_api.features.quality_checks import engine, templates
from console_api.features.quality_checks import service as qc_service
from console_api.testing import app_client
from console_api.testing.db import FakeDb, make_ctx
from console_api.testing.trino import FakeTrino

FP = "abcdef0123456789"
SELECT_ROW = {
    "user_name": "alice",
    "sql": "SELECT order_id, amount FROM iceberg.sales.orders WHERE amount > 10",
    "query_type": "SELECT",
    "end_time": datetime(2026, 12, 1, 8, 5, tzinfo=UTC),
    "input_tables": ["iceberg.sales.orders"],
    "tables": ["iceberg.sales.orders"],
}


class FakeQC:
    """Stands in for the quality_checks registry service; records the spec it was asked to create."""

    def __init__(self, conflict: bool = False, sched: Any = None) -> None:
        self.specs: list[dict[str, Any]] = []
        self.conflict = conflict
        self.sched = sched

    async def create(self, spec: dict[str, Any]) -> dict[str, Any]:
        if self.conflict:
            raise qc_service.Conflict("check already exists")
        self.specs.append(dict(spec))
        # normalize exactly as the real service does, so a bad mapping fails here
        d = qc_service.normalize(spec)
        if spec.get("cron") and self.sched is not None:  # the real service upserts the schedule too
            await self.sched.upsert_for_target("check", 7, spec["cron"], target_name=d["name"])
        return {"id": 7, "name": d["name"], "fqn": d["fqn"], "kind": d["kind"], "enabled": True, "sql": d["sql"]}


class FakeSchedules:
    def __init__(self) -> None:
        self.upserts: list[tuple[Any, ...]] = []

    async def list_for_target(self, target_type: str, target_id: Any) -> list[dict[str, Any]]:
        return [
            {"id": "11111111-1111-1111-1111-111111111111", "cron": u[2]} for u in self.upserts if u[1] == str(target_id)
        ]

    async def upsert_for_target(self, target_type: str, target_id: Any, cron: str, **opts: Any) -> dict[str, Any]:
        self.upserts.append((target_type, str(target_id), cron, opts))
        return {"id": "s"}


def ctx_with(rows_for_fp: list[dict[str, Any]] | None, admins: str = "admin", **regs: Any):
    db = FakeDb()
    db.when(
        r"query_events_completed WHERE NOT internal AND fingerprint = %s AND user_name",
        lambda sql, args: [r for r in (rows_for_fp or []) if r["user_name"] == args[1]][:1],
    )
    db.when(
        r"query_events_completed WHERE NOT internal AND fingerprint = %s ORDER BY",
        lambda sql, args: list(rows_for_fp or [])[:1],
    )
    db.when(r"SELECT 1 FROM query_events_completed", [{"x": 1}] if rows_for_fp else [])
    db.when(r"percentile_disc", [{"v": 8}])
    ctx = make_ctx(db=db, admins=admins)
    for kind, name in (("quality_checks", "qc"), ("schedules", "sched")):
        if name in regs:
            ctx.registry.register("service", kind, regs[name])
    return ctx


# ---------------------------------------------------------------- pure logic


def test_normalize_assertion_rules() -> None:
    assert service.normalize_assertion({"type": "non_empty"}) == {"type": "non_empty", "min": None, "max": None}
    assert service.normalize_assertion({"type": "row_count_between", "min": 1, "max": 5})["max"] == 5.0
    for bad in (
        {"type": "nope"},
        {"type": "row_count_between"},
        {"type": "scalar_threshold"},
        {"type": "scalar_threshold", "min": 1, "max": 2},
        {"type": "row_count_between", "min": 5, "max": 1},
        {"type": "row_count_between", "min": "3"},
        None,
    ):
        with pytest.raises(service.Rejected):
            service.normalize_assertion(bad)


def test_build_check_maps_assertions_to_compilable_checks() -> None:
    sample = "SELECT 1 AS x"
    kind, params, sql = service.build_check(sample, service.normalize_assertion({"type": "non_empty"}))
    assert kind == "custom_sql" and "count(*) > 0" in sql and sample in sql
    kind, _, sql = service.build_check(
        sample, service.normalize_assertion({"type": "row_count_between", "min": 1, "max": 9})
    )
    assert "count(*) >= 1 AND count(*) <= 9" in sql
    kind, params, sql = service.build_check(sample, service.normalize_assertion({"type": "scalar_threshold", "max": 3}))
    assert kind == "scalar_threshold" and params == {"op": "lte", "value": 3.0} and sql == sample
    # every mapped check must compile through the real quality_checks normalizer
    for a in ({"type": "non_empty"}, {"type": "row_count_between", "min": 1}, {"type": "scalar_threshold", "min": 2}):
        k, p, s = service.build_check(sample, service.normalize_assertion(a))
        d = qc_service.normalize({"fqn": "iceberg.sales.orders", "name": "n", "kind": k, "params": p, "sql": s})
        assert d["sql"]


async def test_suggested_cron_uses_median_hour() -> None:
    ctx = ctx_with([])
    assert await service.suggested_cron(ctx, FP, "alice", None) == "0 8 * * *"


# ---------------------------------------------------------------- resolve / permissions


async def test_owner_gets_plan_with_suggested_cron() -> None:
    ctx = ctx_with([SELECT_ROW])
    plan = await service.resolve(ctx, FP, "alice")
    assert plan["owner"] == "alice" and plan["fqn"] == "iceberg.sales.orders"
    assert plan["suggested_cron"] == "0 8 * * *"


async def test_other_users_fingerprint_is_forbidden() -> None:
    ctx = ctx_with([SELECT_ROW], admins="admin")
    with pytest.raises(service.Forbidden):
        await service.resolve(ctx, FP, "bob")


async def test_admin_may_resolve_other_users_fingerprint() -> None:
    ctx = ctx_with([SELECT_ROW], admins="admin")
    plan = await service.resolve(ctx, FP, "admin")
    assert plan["owner"] == "alice"


async def test_unknown_fingerprint_is_not_found() -> None:
    with pytest.raises(service.NotFound):
        await service.resolve(ctx_with([]), FP, "alice")


async def test_non_select_is_rejected() -> None:
    row = {**SELECT_ROW, "query_type": "INSERT", "sql": "INSERT INTO iceberg.sales.orders SELECT 1"}
    with pytest.raises(service.Rejected):
        await service.resolve(ctx_with([row]), FP, "alice")


async def test_select_with_multiple_statements_is_rejected() -> None:
    row = {**SELECT_ROW, "sql": "SELECT 1; DELETE FROM iceberg.sales.orders"}
    with pytest.raises(service.Rejected):
        await service.resolve(ctx_with([row]), FP, "alice")


async def test_query_without_tables_is_rejected() -> None:
    row = {**SELECT_ROW, "input_tables": [], "tables": [], "sql": "SELECT 1"}
    with pytest.raises(service.Rejected):
        await service.resolve(ctx_with([row]), FP, "alice")


# ---------------------------------------------------------------- create


async def test_create_uses_suggested_cron_and_returns_schedule() -> None:
    sched = FakeSchedules()
    qc = FakeQC(sched=sched)
    ctx = ctx_with([SELECT_ROW], qc=qc, sched=sched)
    out = await service.create_check(
        ctx, fingerprint=FP, caller="alice", assertion={"type": "row_count_between", "min": 1}
    )
    assert out["cron"] == "0 8 * * *"
    assert out["schedule_id"] == "11111111-1111-1111-1111-111111111111"
    spec = qc.specs[0]
    assert spec["fqn"] == "iceberg.sales.orders" and spec["owner"] == "alice"
    assert spec["kind"] == "custom_sql" and spec["source_fingerprint"] == FP
    assert out["warnings"] == []


async def test_create_without_quality_checks_is_unavailable() -> None:
    with pytest.raises(service.Unavailable):
        await service.create_check(
            ctx_with([SELECT_ROW]), fingerprint=FP, caller="alice", assertion={"type": "non_empty"}
        )


async def test_conflict_maps_to_422_not_a_crash() -> None:
    ctx = ctx_with([SELECT_ROW], qc=FakeQC(conflict=True))
    with pytest.raises(service.Rejected):
        await service.create_check(ctx, fingerprint=FP, caller="alice", assertion={"type": "non_empty"})


async def test_notify_channel_without_subscriptions_warns() -> None:
    ctx = ctx_with([SELECT_ROW], qc=FakeQC())
    out = await service.create_check(
        ctx, fingerprint=FP, caller="alice", assertion={"type": "non_empty"}, notify_channel_id=3
    )
    assert out["subscription_id"] is None and out["warnings"]


# ---------------------------------------------------------------- acceptance: violated check fails and opens incident


class FakeIncidents:
    def __init__(self) -> None:
        self.opened: list[dict[str, Any]] = []

    async def open(self, **kw: Any) -> dict[str, Any]:
        self.opened.append(kw)
        return kw

    async def resolve(self, **kw: Any) -> list[Any]:
        return []


@pytest.mark.parametrize(("rows", "expect"), [([[False]], "fail"), ([[True]], "pass")])
async def test_row_count_between_violation_opens_incident(rows: list[list[Any]], expect: str) -> None:
    spec = {
        "fqn": "iceberg.sales.orders",
        "name": "profile:abc",
        "kind": "custom_sql",
        "params": {},
        "sql": service.build_check(
            SELECT_ROW["sql"], service.normalize_assertion({"type": "row_count_between", "min": 1000000})
        )[2],
        "owner": "alice",
    }
    d = qc_service.normalize(spec)
    check = {
        "id": 9,
        "name": d["name"],
        "fqn": d["fqn"],
        "kind": d["kind"],
        "params": d["params"],
        "sql": d["sql"],
        "severity": d["severity"],
        "enabled": True,
    }
    trino = FakeTrino().when(r"profile_q", rows=rows)
    inc = FakeIncidents()
    ctx = make_ctx(db=FakeDb(), trino=trino, admins="admin")
    ctx.registry.register("service", "incidents", inc)
    row = await engine.run_check(ctx, check, trigger="manual")
    assert row["status"] == expect
    if expect == "fail":
        assert inc.opened and inc.opened[0]["kind"] == "quality_fail"
    else:
        assert not inc.opened


def test_custom_sql_semantics_used_for_boolean_checks() -> None:
    assert templates.evaluate("custom_sql", {}, [[False]])[0] == "fail"
    assert templates.evaluate("custom_sql", {}, [[True]])[0] == "pass"


# ---------------------------------------------------------------- HTTP


@pytest.fixture
async def client():
    async with app_client(
        ["quality_checks", "schedules", "profile_to_check"], run_migrations=False, db=FakeDb(), admins="admin"
    ) as c:
        yield c


async def test_http_post_403_for_other_user(client: Any) -> None:
    client.ctx.db.when(r"fingerprint = %s LIMIT 1", [{"x": 1}])
    client.ctx.db.when(r"user_name = %s ORDER BY", [])
    client.ctx.registry.register("service", "quality_checks", FakeQC())
    r = await client.post(
        "/api/v1/profile_to_check/from-fingerprint",
        json={"fingerprint": FP, "assertion": {"type": "non_empty"}},
        headers={"X-Console-User": "bob"},
    )
    assert r.status_code == 403


async def test_http_post_422_for_non_select(client: Any) -> None:
    row = {**SELECT_ROW, "query_type": "INSERT"}
    client.ctx.db.when(r"user_name = %s ORDER BY", [row])
    client.ctx.registry.register("service", "quality_checks", FakeQC())
    r = await client.post(
        "/api/v1/profile_to_check/from-fingerprint",
        json={"fingerprint": FP, "assertion": {"type": "non_empty"}},
        headers={"X-Console-User": "alice"},
    )
    assert r.status_code == 422


async def test_http_post_creates_check_and_schedule(client: Any) -> None:
    client.ctx.db.when(r"user_name = %s ORDER BY", [SELECT_ROW])
    client.ctx.db.when(r"percentile_disc", [{"v": 8}])
    sched = FakeSchedules()
    qc = FakeQC(sched=sched)
    client.ctx.registry.register("service", "quality_checks", qc)
    client.ctx.registry.register("service", "schedules", sched)
    r = await client.post(
        "/api/v1/profile_to_check/from-fingerprint",
        json={"fingerprint": FP, "assertion": {"type": "non_empty"}},
        headers={"X-Console-User": "alice"},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["check_id"] == 7 and body["cron"] == "0 8 * * *" and body["schedule_id"]

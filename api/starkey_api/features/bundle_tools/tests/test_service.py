"""Unit tests for bundle_tools: checklist, diff, and live (non-persisting) exports. No Trino, no Postgres."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from starkey_api.core.bundles import BundleFile, dump_json
from starkey_api.features.bundle_export import format as fmt
from starkey_api.features.bundle_tools import service
from starkey_api.testing.db import app_client, make_ctx

PROVIDERS = [{"id": "ddl", "order": 30}, {"id": "dummy", "order": 90}]
RULES = dump_json({"conn": {"$secret_ref": "svc.token"}, "n": 1})


class MemDb:
    """Only the bundle_export_history read used by bundle_export.service.get_blob."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, dict[str, Any]] = {}

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        assert "bundle_export_history" in sql, sql
        return self.rows.get(args[0])

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        return []

    async def execute(self, sql: str, *args: Any) -> int:
        raise AssertionError(f"bundle_tools must never write: {sql}")


class DummyProvider:
    id = "dummy"
    order = 90

    def __init__(self, view_sql: str) -> None:
        self.view_sql = view_sql

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        return [
            BundleFile("dummy/ddl.sql", self.view_sql.encode()),
            BundleFile("dummy/rules.json", RULES),
        ]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list:
        return []

    async def apply(self, ctx: Any, item: Any):
        raise NotImplementedError


def seed(db: MemDb, files: dict[str, bytes], required: list[str] | None = None) -> str:
    data, _ = fmt.build(
        files,
        source_env="dev",
        created_at="2026-01-01T00:00:00Z",
        trino_version="484",
        selection={},
        providers=PROVIDERS,
        required_secrets=required or [],
    )
    rid = uuid.uuid4()
    db.rows[rid] = {"id": rid, "created_at": datetime.now(UTC), "sha256": fmt.sha256_hex(data), "blob": data}
    return str(rid)


def base_files(view_sql: str = "CREATE VIEW iceberg.demo.v AS SELECT id FROM iceberg.demo.t\n") -> dict[str, bytes]:
    return {
        "ddl/iceberg/demo/v.sql": view_sql.encode(),
        "dummy/ddl.sql": view_sql.encode(),
        "dummy/rules.json": RULES,
        "schemas/iceberg/demo.sql": b"CREATE SCHEMA IF NOT EXISTS iceberg.demo;\n",
    }


@pytest.fixture
def db() -> MemDb:
    return MemDb()


@pytest.fixture
def ctx(db: MemDb):
    c = make_ctx(db=db, admins="admin", env="dev")
    c.registry.register("bundle_provider", "dummy", DummyProvider(base_files()["dummy/ddl.sql"].decode()))
    return c


def test_checklist_counts_and_secrets_from_manifest_and_scan(db: MemDb):
    files = base_files()
    manifest, _ = fmt.read(
        fmt.build(
            files,
            source_env="dev",
            created_at="x",
            trino_version="484",
            selection={},
            providers=PROVIDERS,
            required_secrets=["svc.token", "other.key"],
        )[0]
    )
    cl = service.build_checklist("e1", manifest, files)
    assert cl["items"] == [
        {"provider": "ddl", "files": 1},
        {"provider": "dummy", "files": 2},
        {"provider": "schemas", "files": 1},  # top-level dir not owned by a listed provider still counts
    ]
    assert cl["total_items"] == 4
    refs = {s["ref"]: s for s in cl["secrets"]}
    assert set(refs) == {"svc.token", "other.key"}
    assert refs["svc.token"]["files"] == ["dummy/rules.json"] and refs["svc.token"]["in_manifest"] is True
    assert refs["other.key"]["files"] == [] and refs["other.key"]["scope"] == "other"


def test_build_diff_statuses_and_unchanged():
    left = {"a.sql": b"x\n", "b.sql": b"same\n", "gone.sql": b"bye\n"}
    right = {"a.sql": b"y\n", "b.sql": b"same\n", "new.sql": b"hi\n"}
    out = service.build_diff("L", left, "R", right)
    assert out["summary"] == {"added": 1, "removed": 1, "changed": 1, "unchanged": 1}
    by = {f["path"]: f for f in out["files"]}
    assert by["a.sql"]["status"] == "changed" and "-x" in by["a.sql"]["diff"] and "+y" in by["a.sql"]["diff"]
    assert by["new.sql"]["status"] == "added" and by["new.sql"]["left"] is None
    assert by["gone.sql"]["status"] == "removed" and by["gone.sql"]["right_size"] is None
    assert "b.sql" not in by


def test_identical_bundles_zero_diff(db: MemDb):
    a = seed(db, base_files())
    b = seed(db, base_files())
    import asyncio

    ctx = make_ctx(db=db, admins="admin")
    out = asyncio.run(service.diff(ctx, {"export_id": a}, {"export_id": b}))
    assert out["summary"]["changed"] == 0 and out["summary"]["added"] == 0 and out["summary"]["removed"] == 0
    assert out["files"] == []


def test_live_side_matches_stored_and_does_not_persist(db: MemDb, ctx):
    import asyncio

    stored = seed(db, base_files("CREATE VIEW iceberg.demo.v AS SELECT id FROM iceberg.demo.t\n"))
    before = len(db.rows)
    out = asyncio.run(service.diff(ctx, {"export_id": stored}, {"live": {"providers": ["dummy"]}}))
    assert out["right"] == "live:dev"
    assert len(db.rows) == before  # nothing stored
    assert out["summary"] == {"added": 0, "removed": 2, "changed": 0, "unchanged": 2}  # ddl/ and schemas/ absent live
    ctx.registry.register("bundle_provider", "dummy", DummyProvider("CREATE VIEW iceberg.demo.v AS SELECT id, name\n"))
    out = asyncio.run(service.diff(ctx, {"export_id": stored}, {"live": {"providers": ["dummy"]}}))
    changed = [f for f in out["files"] if f["status"] == "changed"]
    assert [f["path"] for f in changed] == ["dummy/ddl.sql"]
    assert "+CREATE VIEW iceberg.demo.v AS SELECT id, name" in changed[0]["diff"]


def test_live_selection_validation():
    with pytest.raises(service.ToolError):
        service._clean_live({"schemas": ["demo"]})
    with pytest.raises(service.ToolError):
        service._clean_live({"schemas": ["iceberg.demo; drop"]})
    cleaned = service._clean_live({"catalogs": ["ICEBERG"], "schemas": ["Iceberg.Demo"], "providers": ["ddl"]})
    assert cleaned == {"catalogs": ["iceberg"], "schemas": ["iceberg.demo"], "providers": ["ddl"]}


async def test_both_or_neither_side_rejected(ctx):
    with pytest.raises(service.ToolError):
        await service._side(ctx, {"export_id": "x", "live": {}})
    with pytest.raises(service.ToolError):
        await service._side(ctx, {})


async def test_unknown_export_is_not_found(ctx):
    with pytest.raises(service.NotFound):
        await service.checklist(ctx, str(uuid.uuid4()))
    with pytest.raises(service.NotFound):
        await service.checklist(ctx, "not-a-uuid")


async def test_api_admin_only_checklist_and_diff(db: MemDb, ctx):
    sid = seed(db, base_files())
    async with app_client(["bundle_export", "bundle_tools"], ctx=ctx, user="alice") as c:
        assert (await c.get(f"/api/v1/bundle_tools/checklist/{sid}")).status_code == 403
        assert (
            await c.post("/api/v1/bundle_tools/diff", json={"left": {"export_id": sid}, "right": {"export_id": sid}})
        ).status_code == 403


async def test_api_checklist_and_diff_endpoints(db: MemDb, ctx):
    a = seed(db, base_files())
    b = seed(db, base_files("CREATE VIEW iceberg.demo.v AS SELECT id, name FROM iceberg.demo.t\n"))
    async with app_client(["bundle_export", "bundle_tools"], ctx=ctx, user="admin") as c:
        r = await c.get(f"/api/v1/bundle_tools/checklist/{a}")
        assert r.status_code == 200, r.text
        assert r.json()["required_secrets"] == ["svc.token"]
        assert (await c.get(f"/api/v1/bundle_tools/checklist/{uuid.uuid4()}")).status_code == 404
        r = await c.post("/api/v1/bundle_tools/diff", json={"left": {"export_id": a}, "right": {"export_id": b}})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["summary"]["changed"] == 2  # ddl/iceberg/demo/v.sql and dummy/ddl.sql
        view = next(f for f in body["files"] if f["path"] == "ddl/iceberg/demo/v.sql")
        assert "+CREATE VIEW iceberg.demo.v AS SELECT id, name" in view["diff"]
        assert view["left"].startswith("CREATE VIEW") and view["right"] != view["left"]
        assert (
            await c.post("/api/v1/bundle_tools/diff", json={"left": {}, "right": {"export_id": a}})
        ).status_code == 422
        bad = {"left": {"export_id": a}, "right": {"live": {"providers": ["nope"]}}}
        assert (await c.post("/api/v1/bundle_tools/diff", json=bad)).status_code == 422
        missing = {"left": {"export_id": str(uuid.uuid4())}, "right": {"export_id": a}}
        assert (await c.post("/api/v1/bundle_tools/diff", json=missing)).status_code == 404

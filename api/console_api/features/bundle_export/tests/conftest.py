from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from console_api.core.bundles import BundleFile, dump_json
from console_api.features.bundle_export import startup
from console_api.testing.db import make_ctx
from console_api.testing.trino import FakeTrino

CANARY = "CANARY-s3cr3t-value-123"

SHOW_CREATE_T = (
    "CREATE TABLE iceberg.demo.t (\n"
    "   id bigint COMMENT 'the id [console:{\"pii\":\"no\"}]',\n"
    "   name varchar COMMENT 'plain'\n"
    ")\n"
    "COMMENT 'Orders [console:{\"owner\":\"a\"}]'\n"
    "WITH (\n"
    "   format = 'PARQUET',\n"
    "   location = 's3://warehouse/demo/t-abc',\n"
    "   partitioning = ARRAY['id']\n"
    ")"
)
SHOW_CREATE_V = "CREATE VIEW iceberg.demo.v SECURITY DEFINER AS\nSELECT id FROM iceberg.demo.t"


class MemHistoryDb:
    """Implements the SQL shapes of bundle_export/service.py."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, dict[str, Any]] = {}

    async def execute(self, sql: str, *args: Any) -> int:
        assert "INSERT INTO bundle_export_history" in sql, sql
        rid, selection, sha, size, signed, actor, blob = args
        self.rows[rid] = {"id": rid, "created_at": datetime.now(UTC), "selection": selection, "sha256": sha,
                          "size": size, "signed": signed, "actor": actor, "blob": blob}
        return 1

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        rows = sorted(self.rows.values(), key=lambda r: r["created_at"], reverse=True)
        return [{k: v for k, v in r.items() if k != "blob"} for r in rows[: args[0]]]

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        return self.rows.get(args[0])


class DummyProvider:
    id = "business_logic"
    order = 60

    async def export(self, ctx: Any, selection: Any) -> list[BundleFile]:
        return [BundleFile("business_logic/rules.json", dump_json({"rule": 1, "conn": {"$secret_ref": "svc.token"}}))]

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list:
        return []

    async def apply(self, ctx: Any, item: Any):
        raise NotImplementedError


class FakeMv:
    async def managed_fqns(self) -> list[str]:
        return ["iceberg.demo.mv_phys__v1", "iceberg.demo.mv"]


@pytest.fixture
def trino() -> FakeTrino:
    t = FakeTrino()
    t.when(r"^SHOW SCHEMAS", rows=[["information_schema"], ["demo"]])
    t.when(r"^SHOW CATALOGS", rows=[["iceberg"], ["system"]])
    t.when(r"information_schema\.tables", rows=[["t", "BASE TABLE"], ["v", "VIEW"], ["mv_phys__v1", "BASE TABLE"],
                                               ["mv", "VIEW"], ["t$snapshots", "BASE TABLE"]])
    t.when(r"^SHOW CREATE TABLE .*\"t\"", rows=[[SHOW_CREATE_T]])
    t.when(r"^SHOW CREATE VIEW .*\"v\"", rows=[[SHOW_CREATE_V]])
    t.when(r"table_comments", rows=[["t", "Orders [console:{\"owner\":\"a\"}]"], ["v", None], ["mv", "x"]])
    t.when(r"information_schema\.columns", rows=[["t", "id", "the id [console:{\"pii\":\"no\"}]"],
                                                 ["t", "name", "it's plain"]])
    return t


@pytest.fixture
def db() -> MemHistoryDb:
    return MemHistoryDb()


@pytest.fixture
def ctx(db: MemHistoryDb, trino: FakeTrino, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("CONSOLE_BUNDLE_KEY", "unit-test-key")
    c = make_ctx(db=db, trino=trino, admins="admin", env="dev")
    c.registry.register("service", "managed_mv", FakeMv())
    c.registry.register("bundle_provider", DummyProvider.id, DummyProvider())
    return c


@pytest.fixture
async def started(ctx: Any) -> Any:
    await startup(ctx)
    return ctx


def strip_volatile(manifest: dict) -> dict:
    return {k: v for k, v in manifest.items() if k not in ("created_at", "signature")}



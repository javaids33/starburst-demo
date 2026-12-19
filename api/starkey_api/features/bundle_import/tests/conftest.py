from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from starkey_api.core.bundles import ApplyResult, PlanItem, dump_json
from starkey_api.core.trino import QueryResult
from starkey_api.features.bundle_export import format as fmt
from starkey_api.features.bundle_export.providers import BUILTIN
from starkey_api.testing.db import make_ctx
from starkey_api.testing.trino import FakeTrino

KEY = "unit-test-key"
SECRET_VALUE = "CANARY-secret-value-42"

DDL_T = (
    "CREATE TABLE iceberg.demo.t (\n   id bigint COMMENT 'the id',\n   name varchar\n)\n"
    "WITH (\n   format = 'PARQUET'\n);\n"
)
DDL_V = "CREATE VIEW iceberg.demo.v SECURITY DEFINER AS\nSELECT id FROM iceberg.demo.t;\n"
COMMENTS_T = (
    "COMMENT ON TABLE iceberg.demo.t IS 'Orders';\nCOMMENT ON COLUMN iceberg.demo.t.\"name\" IS 'it''s plain';\n"
)


def _parts(ref: str) -> list[str]:
    return [p.strip('"') for p in ref.split(".")]


class StatefulTrino(FakeTrino):
    """Tiny in-memory Trino: schemas, tables/views with their DDL and comments. Records every statement."""

    def __init__(self) -> None:
        super().__init__()
        self.schemas: set[tuple[str, str]] = set()
        self.objects: dict[tuple[str, str, str], tuple[str, str]] = {}  # fqn -> (kind, ddl)
        self.tcomments: dict[tuple[str, str, str], str] = {}
        self.ccomments: dict[tuple[str, str, str, str], str] = {}

    def statements(self) -> list[str]:
        return [c["sql"] for c in self.calls]

    def ddl_statements(self) -> list[str]:
        return [
            s for s in self.statements() if re.match(r"\s*(CREATE|COMMENT|DROP|ALTER|INSERT|DELETE|GRANT)", s, re.I)
        ]

    def _match(self, sql: str) -> QueryResult:
        rows: list[list[Any]] = []
        s = sql.strip()
        if m := re.match(r"SHOW SCHEMAS FROM (\S+) LIKE '([^']*)'", s):
            if (m.group(1).strip('"'), m.group(2)) in self.schemas:
                rows = [[m.group(2)]]
        elif m := re.match(
            r"SELECT 1 FROM (\S+)\.information_schema\.tables "
            r"WHERE table_schema = '([^']*)' AND table_name = '([^']*)'",
            s,
        ):
            if (m.group(1).strip('"'), m.group(2), m.group(3)) in self.objects:
                rows = [[1]]
        elif m := re.match(r"CREATE SCHEMA IF NOT EXISTS (\S+)", s):
            c, sc = _parts(m.group(1))
            self.schemas.add((c, sc))
        elif m := re.match(r"CREATE (?:OR REPLACE )?(TABLE|VIEW) (?:IF NOT EXISTS )?(\S+)", s, re.I):
            key = tuple(_parts(m.group(2)))
            if key not in self.objects:
                live = re.sub(r"CREATE (TABLE|VIEW)", lambda x: x.group(0).lower(), s).replace("\n", "\n  ")
                if m.group(1).upper() == "TABLE":
                    live += "\nwith (\n   location = 's3://wh/x-abc'\n)"
                self.objects[key] = (m.group(1).lower(), live)  # type: ignore[index]
        elif m := re.match(r"SHOW CREATE (TABLE|VIEW) (\S+)", s):
            key = tuple(_parts(m.group(2)))
            if key in self.objects:
                rows = [[self.objects[key][1]]]  # type: ignore[index]
            else:
                return super()._match("SELECT error_not_found")
        elif m := re.match(r"COMMENT ON (TABLE|VIEW) (\S+) IS '((?:[^']|'')*)'", s):
            self.tcomments[tuple(_parts(m.group(2)))] = m.group(3).replace("''", "'")  # type: ignore[index]
        elif m := re.match(r"COMMENT ON COLUMN (\S+?)\.(\"[^\"]+\"|\w+) IS '((?:[^']|'')*)'", s):
            self.ccomments[(*_parts(m.group(1)), m.group(2).strip('"'))] = m.group(3).replace("''", "'")  # type: ignore[index]
        elif "system.metadata.table_comments" in s:
            m = re.search(r"catalog_name = '([^']*)' AND schema_name = '([^']*)' AND table_name = '([^']*)'", s)
            c = self.tcomments.get((m.group(1), m.group(2), m.group(3))) if m else None
            rows = [[c + ' [starkey:{"owner":"a"}]']] if c is not None else []
        elif "information_schema.columns" in s:
            m = re.search(
                r"FROM (\S+)\.information_schema\.columns WHERE table_schema = '([^']*)' AND table_name = '([^']*)'", s
            )
            if m:
                c, sc, t = m.group(1).strip('"'), m.group(2), m.group(3)
                rows = [[k[3], v] for k, v in self.ccomments.items() if k[:3] == (c, sc, t)]
        return QueryResult(
            query_id=f"fake_{uuid.uuid4().hex[:8]}", state="FINISHED", rows=rows, stats={"elapsed_ms": 1}
        )


class MemDb:
    """Implements the SQL shapes used by bundle_import/service.py (and bundle_export history reads)."""

    def __init__(self) -> None:
        self.plans: dict[uuid.UUID, dict[str, Any]] = {}
        self.results: dict[tuple[uuid.UUID, str], dict[str, Any]] = {}
        self.exports: dict[uuid.UUID, dict[str, Any]] = {}
        self._seq = 0

    async def execute(self, sql: str, *args: Any) -> int:
        if "INSERT INTO bundle_import_plans" in sql:
            pid, sha, env, actor, items, blob = args
            self.plans[pid] = {
                "id": pid,
                "bundle_sha": sha,
                "source_env": env,
                "created_at": datetime.now(UTC),
                "status": "planned",
                "actor": actor,
                "items": json.loads(items),
                "blob": blob,
            }
            return 1
        if "UPDATE bundle_import_plans SET items" in sql:
            self.plans[args[1]]["items"] = json.loads(args[0])
            return 1
        if "SET status = 'applying'" in sql:
            p = self.plans[args[0]]
            if p["status"] == "applying":
                return 0
            p["status"] = "applying"
            return 1
        if "UPDATE bundle_import_plans SET status" in sql:
            self.plans[args[1]]["status"] = args[0]
            return 1
        if "INSERT INTO bundle_import_results" in sql:
            pid, item_id, status, sqls, error = args
            self._seq += 1
            self.results[(pid, item_id)] = {
                "item_id": item_id,
                "status": status,
                "sql": json.loads(sqls),
                "error": error,
                "ts": datetime.now(UTC),
                "seq": self._seq,
            }
            return 1
        raise AssertionError(sql)

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        if "FROM bundle_import_results" in sql:
            rows = [r for (p, _), r in self.results.items() if p == args[0]]
            return sorted(rows, key=lambda r: r["seq"])
        if "FROM bundle_import_plans" in sql:
            rows = sorted(self.plans.values(), key=lambda r: r["created_at"], reverse=True)
            return [{k: v for k, v in r.items() if k not in ("blob", "items")} for r in rows[: args[0]]]
        raise AssertionError(sql)

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        if "FROM bundle_export_history" in sql:
            return self.exports.get(args[0])
        if "SELECT blob FROM bundle_import_plans" in sql:
            p = self.plans.get(args[0])
            return {"blob": p["blob"]} if p else None
        if "FROM bundle_import_plans" in sql:
            p = self.plans.get(args[0])
            return {k: v for k, v in p.items() if k != "blob"} if p else None
        raise AssertionError(sql)


class FakeCatalogsAdmin:
    def __init__(self) -> None:
        self.secrets: dict[str, str] = {}

    async def store_secret(self, ref: str | None, value: str) -> int:
        assert ref
        self.secrets[ref] = value
        return len(self.secrets)

    async def has_secret_ref(self, ref: str) -> bool:
        return ref in self.secrets


class NotifyProvider:
    """Stand-in provider whose single item needs a secret; records apply order."""

    id = "notify"
    order = 80

    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.applied: set[str] = set()

    async def export(self, ctx: Any, selection: Any) -> list:
        return []

    async def plan(self, ctx: Any, files: dict[str, bytes]) -> list[PlanItem]:
        return [
            PlanItem(
                p,
                self.id,
                "channel",
                p.split("/", 1)[1],
                "noop" if p in self.applied else "create",
                needs_secrets=["notify.slack_url"],
                payload={"file": p},
            )
            for p in sorted(files)
        ]

    async def apply(self, ctx: Any, item: PlanItem) -> ApplyResult:
        self.log.append(f"notify:{item.item_id}")
        self.applied.add(item.item_id)
        return ApplyResult("ok", sql=[])


def make_bundle(
    extra: dict[str, bytes] | None = None, *, key: str | None = KEY, providers: list[tuple[str, int]] | None = None
) -> bytes:
    files = {
        "schemas/iceberg/demo.sql": b"CREATE SCHEMA IF NOT EXISTS iceberg.demo;\n",
        "ddl/iceberg/demo/t.sql": DDL_T.encode(),
        "ddl/iceberg/demo/v.sql": DDL_V.encode(),
        "comments/iceberg/demo/t.sql": COMMENTS_T.encode(),
    }
    files.update(extra or {})
    pids = providers or sorted(
        {
            (p.split("/")[0], {"schemas": 20, "ddl": 30, "comments": 35, "notify": 80}.get(p.split("/")[0], 90))
            for p in files
        },
        key=lambda x: x[1],
    )
    data, _ = fmt.build(
        files,
        source_env="dev",
        created_at="2025-01-01T00:00:00Z",
        trino_version="484",
        selection={},
        providers=[{"id": i, "order": o} for i, o in pids],
        required_secrets=[],
        key=key,
    )
    return data


NOTIFY_FILES = {"notify/slack.json": dump_json({"url": {"$secret_ref": "notify.slack_url"}})}


@pytest.fixture
def trino() -> StatefulTrino:
    return StatefulTrino()


@pytest.fixture
def db() -> MemDb:
    return MemDb()


@pytest.fixture
def apply_log() -> list[str]:
    return []


@pytest.fixture
def ctx(db: MemDb, trino: StatefulTrino, apply_log: list[str], monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("STARKEY_BUNDLE_KEY", KEY)
    c = make_ctx(db=db, trino=trino, admins="admin", env="prod")
    for cls in BUILTIN:
        c.registry.register("bundle_provider", cls.id, cls())
    c.registry.register("bundle_provider", "notify", NotifyProvider(apply_log))
    c.registry.register("service", "catalogs_admin", FakeCatalogsAdmin())
    return c

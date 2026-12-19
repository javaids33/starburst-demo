from __future__ import annotations

from typing import Any

import httpx
import pytest

from starkey_api.features.repl_cdc import config, connect, engine
from starkey_api.testing.db import make_ctx
from starkey_api.testing.trino import FakeTrino

TOPIC = "shop.public.orders"
TOPIC_REF = '"repl_cdc"."default"."shop.public.orders"'
JOB = {"name": "orders_cdc", "source_table": "src_pg.public.orders", "topic": TOPIC,
       "target_fqn": "iceberg.cdc.orders", "pk_columns": ["order_id"]}
COLS = [["order_id", "integer"], ["status", "varchar"], ["updated_at", "timestamp(6) with time zone"]]


class FakeCatalogs:
    """Minimal catalogs_admin service: records create/update calls."""

    def __init__(self, existing: dict[str, Any] | None = None) -> None:
        self.defs: dict[str, dict[str, Any]] = dict(existing or {})
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    async def get_definition(self, name: str, redacted: bool = True) -> dict[str, Any]:
        if name not in self.defs:
            e = Exception(f"catalog {name!r} is not managed")
            e.status = 404  # type: ignore[attr-defined]
            raise e
        return self.defs[name]

    async def create(self, name: str, connector: str, props: dict[str, Any], actor: str,
                     note: str | None = None) -> dict[str, Any]:
        self.calls.append(("create", name, dict(props)))
        self.defs[name] = {"name": name, "connector": connector, "properties": dict(props)}
        return self.defs[name]

    async def update(self, name: str, props: dict[str, Any], actor: str, note: str | None = None) -> dict[str, Any]:
        self.calls.append(("update", name, dict(props)))
        self.defs[name]["properties"] = dict(props)
        return self.defs[name]


class FakeConnect:
    """httpx.MockTransport handler emulating the Kafka Connect REST endpoints this feature uses."""

    def __init__(self, existing: dict[str, dict[str, Any]] | None = None, down: bool = False) -> None:
        self.connectors: dict[str, dict[str, Any]] = dict(existing or {})
        self.down = down
        self.requests: list[tuple[str, str, Any]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, request.url.path, body))
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        path = request.url.path
        if request.method == "GET" and path == "/connectors":
            return httpx.Response(200, json={n: {"info": {"name": n, "config": c}} for n, c in self.connectors.items()})
        name = path.split("/")[2] if path.count("/") >= 2 else ""
        if request.method == "PUT" and path.endswith("/config"):
            created = name not in self.connectors
            self.connectors[name] = body
            return httpx.Response(201 if created else 200, json={"name": name, "config": body})
        if request.method == "GET" and path.endswith("/status"):
            if name not in self.connectors:
                return httpx.Response(404, json={"message": "not found"})
            return httpx.Response(200, json={"connector": {"state": "RUNNING"}, "tasks": [{"id": 0,
                                                                                          "state": "RUNNING"}]})
        if request.method == "DELETE":
            return httpx.Response(204 if self.connectors.pop(name, None) is not None else 404)
        return httpx.Response(404)


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("STARKEY_CDC_CONNECT_URL", "STARKEY_CDC_KAFKA_NODES", "STARKEY_CDC_KAFKA_CATALOG",
              "STARKEY_CDC_POLL_S", "STARKEY_CDC_MAX_BATCH", "STARKEY_CDC_SOURCE_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    engine._setup_ok.clear()
    engine._columns.clear()
    engine._backoff.clear()


@pytest.fixture
def fake_connect(monkeypatch: pytest.MonkeyPatch) -> FakeConnect:
    fc = FakeConnect()
    monkeypatch.setattr(connect, "client_factory",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(fc), timeout=1))
    return fc


@pytest.fixture
def cfg() -> config.CdcConfig:
    return config.load()


@pytest.fixture
def trino() -> FakeTrino:
    return FakeTrino()


@pytest.fixture
def catalogs() -> FakeCatalogs:
    return FakeCatalogs()


@pytest.fixture
def ctx(pg_db: Any, trino: FakeTrino, catalogs: FakeCatalogs) -> Any:
    c = make_ctx(db=pg_db, trino=trino, admins="admin")
    c.registry.register("service", "catalogs_admin", catalogs)
    return c


def script(t: FakeTrino, *, target_exists: bool = True, topic_listed: bool = True,
           probe: list[list[Any]] | None = None, merged: int = 2, merge_error: str | None = None) -> FakeTrino:
    t.when(r"information_schema\.tables", ["x"], [[1]] if topic_listed else [])
    t.when(r"information_schema\.columns", ["column_name", "data_type"], COLS if target_exists else [])
    t.when(r"^SELECT _partition_id", ["p", "hi", "lo", "n", "ts"], probe or [])
    if merge_error:
        t.when(r"^MERGE", error=merge_error)
    else:
        t.when(r"^MERGE", ["rows"], [[merged]], update_type="MERGE")
    return t

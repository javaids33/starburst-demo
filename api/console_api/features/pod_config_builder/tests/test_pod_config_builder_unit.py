"""Unit tests: FakeTrino + FakeDb, no stack needed."""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi import FastAPI

from console_api.core.bus import EventBus
from console_api.core.context import Ctx
from console_api.core.deps import get_ctx
from console_api.core.registry import Registry
from console_api.core.settings import Settings
from console_api.features.pod_config_builder import FEATURE
from console_api.features.pod_config_builder.render import parse_size
from console_api.testing.db import FakeDb
from console_api.testing.trino import FakeTrino

BASE = "/api/v1/pod_config_builder"
USER = {"X-Console-User": "alice"}
TEAM_ALPHA_KEYS = {"tenant", "catalog", "s3", "refresh_interval_seconds", "tables"}
COLUMNS_SQL = "information_schema.columns"
FILES_SQL = r"demo\"\.\"t\$files"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv("CONSOLE_POD_MEMORY_BUDGET", raising=False)
    monkeypatch.delenv("CONSOLE_POD_IMAGE", raising=False)
    monkeypatch.delenv("CONSOLE_API_URL", raising=False)


@pytest.fixture
def trino() -> FakeTrino:
    t = FakeTrino()
    t.when(COLUMNS_SQL, columns=[("column_name", "varchar")], rows=[["id"], ["city"], ["ts"]])
    t.when(FILES_SQL, columns=[("sum", "bigint")], rows=[[1_500_000]])
    return t


@pytest.fixture
def db() -> FakeDb:
    return FakeDb()


@pytest.fixture
async def client(trino, db):
    app = FastAPI()
    app.include_router(FEATURE.router, prefix=BASE)
    ctx = Ctx(db=db, trino=trino, settings=Settings(), bus=EventBus(), registry=Registry())
    app.dependency_overrides[get_ctx] = lambda: ctx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        yield c


def _gen(tables=None, **extra):
    body = {"tenant": "team-alpha", "tables": tables or [{"schema": "demo", "table": "t"}], "target": "demo", **extra}
    return body


async def test_yaml_matches_team_alpha_keys(client, trino):
    r = await client.post(f"{BASE}/generate", json=_gen(), headers=USER)
    assert r.status_code == 200, r.text
    body = r.json()
    cfg = yaml.safe_load(body["output"])
    assert set(cfg) >= TEAM_ALPHA_KEYS
    assert cfg["tenant"] == "team-alpha"
    assert cfg["refresh_interval_seconds"] == 3
    assert cfg["tables"] == [{"namespace": "demo", "table": "t", "as": "t"}]
    assert set(cfg["s3"]) == {"endpoint", "region", "use_ssl", "url_style"}
    assert cfg["s3"]["endpoint"] == "minio:9000" and cfg["s3"]["use_ssl"] is False
    assert cfg["catalog"]["uri"] == "http://iceberg-rest:8181"
    assert cfg["console"]["api_url"] == "http://api:8700"
    assert body["size_estimate_bytes"] == 1_500_000
    assert body["warnings"] == []
    # the source tag marks user work and the query runs as the caller
    assert all(c["user"] == "alice" and c["source"] == "console-pod_config_builder" for c in trino.calls)


async def test_unknown_column_is_422_naming_the_column(client):
    r = await client.post(
        f"{BASE}/generate",
        json=_gen([{"schema": "demo", "table": "t", "columns": ["id", "nope"]}]),
        headers=USER,
    )
    assert r.status_code == 422
    assert "nope" in r.json()["detail"]


async def test_unknown_table_is_422(trino, client):
    trino.when(r"table_name = 'missing'", columns=[("column_name", "varchar")], rows=[])
    r = await client.post(f"{BASE}/generate", json=_gen([{"schema": "demo", "table": "missing"}]), headers=USER)
    assert r.status_code == 422
    assert "iceberg.demo.missing" in r.json()["detail"]


async def test_columns_subset_and_alias_are_rendered(client):
    r = await client.post(
        f"{BASE}/generate",
        json=_gen([{"schema": "demo", "table": "t", "alias": "trips", "columns": ["id", "city"]}]),
        headers=USER,
    )
    assert r.status_code == 200, r.text
    tbl = yaml.safe_load(r.json()["output"])["tables"][0]
    assert tbl == {"namespace": "demo", "table": "t", "as": "trips", "columns": ["id", "city"]}


async def test_duplicate_alias_is_422(client):
    tables = [{"schema": "demo", "table": "t", "alias": "x"}, {"schema": "demo", "table": "t", "alias": "x"}]
    r = await client.post(f"{BASE}/generate", json=_gen(tables), headers=USER)
    assert r.status_code == 422


async def test_filter_is_rendered_and_statements_rejected(client):
    ok = await client.post(
        f"{BASE}/generate",
        json=_gen([{"schema": "demo", "table": "t", "filter": "city <> 'CHI'"}]),
        headers=USER,
    )
    assert ok.status_code == 200, ok.text
    assert yaml.safe_load(ok.json()["output"])["tables"][0]["filter"] == "city <> 'CHI'"
    assert any("unfiltered" in w for w in ok.json()["warnings"])
    for bad in ["1=1; DROP TABLE demo.t", "id IN (SELECT id FROM iceberg.demo.other)", "city = "]:
        r = await client.post(
            f"{BASE}/generate", json=_gen([{"schema": "demo", "table": "t", "filter": bad}]), headers=USER
        )
        assert r.status_code == 422, bad


async def test_over_budget_warning(monkeypatch, trino, client):
    monkeypatch.setenv("CONSOLE_POD_MEMORY_BUDGET", "1MB")
    trino.when(FILES_SQL, columns=[("sum", "bigint")], rows=[[5 * 1024 * 1024]])
    r = await client.post(f"{BASE}/generate", json=_gen(), headers=USER)
    assert r.status_code == 200
    assert any("exceeds the pod memory budget" in w for w in r.json()["warnings"])


async def test_default_budget_is_2gb_no_warning_when_small(client):
    r = await client.post(f"{BASE}/generate", json=_gen(), headers=USER)
    assert r.json()["warnings"] == []


async def test_compose_and_helm_render_without_secrets(client):
    for fmt in ("compose", "helm"):
        r = await client.post(f"{BASE}/generate", json=_gen(format=fmt), headers=USER)
        assert r.status_code == 200, r.text
        out = r.json()["output"]
        doc = yaml.safe_load(out)
        assert "catalog:" in out and "refresh_interval_seconds" in out  # embedded config
        assert "AKIA" not in out and "password" not in out.lower()
        if fmt == "compose":
            svc = doc["services"]["team-alpha-sidecar"]
            assert svc["deploy"]["resources"]["limits"]["memory"] == "2g"
            assert svc["environment"]["AWS_SECRET_ACCESS_KEY"] == "${AWS_SECRET_ACCESS_KEY}"
            assert svc["image"] == "starkey:local"
            assert svc["environment"]["STARKEY_CONSOLE_URL"] == "http://api:8700"
        else:
            assert doc["resources"]["limits"]["memory"] == "2Gi"
            assert doc["sidecar"]["config"]["fileName"] == "team-alpha.yaml"


@pytest.mark.parametrize(
    "tenant, status",
    [("Team Alpha", 422), ("1abc", 422), ("", 422), ("team-alpha", 200)],
)
async def test_tenant_validation(client, tenant, status):
    r = await client.post(f"{BASE}/generate", json=_gen(tenant=tenant), headers=USER)
    assert r.status_code == status


async def test_refresh_bounds(client):
    r = await client.post(f"{BASE}/generate", json=_gen(refresh_seconds=0), headers=USER)
    assert r.status_code == 422


async def test_save_config_validates_yaml_and_tenant(client, db):
    bad = await client.post(f"{BASE}/configs", json={"tenant": "team-alpha", "yaml": "a: [1"}, headers=USER)
    assert bad.status_code == 422
    mismatch = await client.post(
        f"{BASE}/configs", json={"tenant": "team-alpha", "yaml": "tenant: other"}, headers=USER
    )
    assert mismatch.status_code == 422
    db.when(
        "INSERT INTO pod_config_builder_configs",
        rows=[
            {
                "id": 7,
                "tenant": "team-alpha",
                "yaml": "tenant: team-alpha\n",
                "created_by": "alice",
                "created_at": "2026-12-18T00:00:00Z",
            }
        ],
    )
    ok = await client.post(
        f"{BASE}/configs", json={"tenant": "team-alpha", "yaml": "tenant: team-alpha\n"}, headers=USER
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["created_by"] == "alice" and ok.json()["id"] == 7
    inserted = db.calls("INSERT INTO pod_config_builder_configs")[0][1]
    assert inserted == ("team-alpha", "tenant: team-alpha\n", "alice")


async def test_list_configs_returns_items_and_total(client, db):
    db.when("count\\(\\*\\)", rows=lambda sql, args: [{"count": 1}])
    db.when(
        "SELECT id, tenant",
        rows=[
            {"id": 1, "tenant": "team-alpha", "yaml": "tenant: team-alpha\n", "created_by": "alice", "created_at": "t"}
        ],
    )
    r = await client.get(f"{BASE}/configs", params={"tenant": "team-alpha"}, headers=USER)
    assert r.status_code == 200
    assert r.json()["total"] == 1 and r.json()["items"][0]["id"] == 1
    assert "WHERE tenant" in db.calls("SELECT id, tenant")[0][0]


async def test_trailing_slash_root_route(client, db):
    db.when("count\\(\\*\\)", rows=lambda sql, args: [{"count": 0}])
    r = await client.get(f"{BASE}/configs/", headers=USER)
    assert r.status_code == 200 and r.json() == {"items": [], "total": 0}


def test_parse_size():
    assert parse_size("2GB") == 2 * 1024**3
    assert parse_size("512mb") == 512 * 1024**2
    assert parse_size("1024") == 1024
    with pytest.raises(ValueError):
        parse_size("lots")


# ---- real Starkey target ------------------------------------------------------------------

SETTINGS_PY = Path(__file__).resolve().parents[5] / "sidecar" / "src" / "starkey" / "config.py"


# read straight from the environment by starkey.console_reporter, not a Settings field
ENV_ONLY = {"console_url"}


def _starkey_fields() -> set[str]:
    tree = ast.parse(SETTINGS_PY.read_text(encoding="utf-8"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Settings")
    return {n.target.id for n in cls.body if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}


def _skgen(**extra):
    return _gen(target="starkey", **extra)


def _load_real_settings(env: dict[str, str]):
    pytest.importorskip("pydantic_settings")
    spec = importlib.util.spec_from_file_location("starkey_config_under_test", SETTINGS_PY)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod.Settings(
        **{
            k.removeprefix("STARKEY_").lower(): v
            for k, v in env.items()
            if k.startswith("STARKEY_") and k.removeprefix("STARKEY_").lower() not in ENV_ONLY
        }
    )


async def test_starkey_is_default_target_and_read_only(client):
    body = {"tenant": "team-alpha", "tables": [{"schema": "demo", "table": "t"}]}
    r = await client.post(f"{BASE}/generate", json=body, headers=USER)
    assert r.status_code == 200, r.text
    cfg = yaml.safe_load(r.json()["output"])["config"]
    assert cfg["tenant_id"] == "team-alpha" and cfg["mode"] == "dev"
    assert cfg["starburst_enabled"] is False and cfg["iceberg_enabled"] is False
    assert json.loads(cfg["policy_tables"]) == [{"schema": "demo", "table": "t"}]
    assert cfg["console_url"] == "http://api:8700"


@pytest.mark.parametrize("fmt", ["yaml", "compose", "helm"])
async def test_starkey_keys_are_real_settings_fields(client, fmt):
    fields = _starkey_fields()
    r = await client.post(
        f"{BASE}/generate",
        json=_skgen(
            format=fmt,
            mode="read-write",
            owned_namespaces=["team_alpha_db"],
            s3_buckets=["team-alpha-lake"],
            tables=[{"schema": "demo", "table": "t", "alias": "trips", "columns": ["id", "city"], "filter": "id > 1"}],
        ),
        headers=USER,
    )
    assert r.status_code == 200, r.text
    doc = yaml.safe_load(r.json()["output"])
    if fmt == "compose":
        svc = doc["services"]["team-alpha-sidecar"]
        env = svc["environment"]
        assert "SIDECAR_CONFIG" not in env and "configs" not in svc
        assert env["AWS_SECRET_ACCESS_KEY"] == "${AWS_SECRET_ACCESS_KEY}"
        keys = {k.removeprefix("STARKEY_").lower() for k in env if k.startswith("STARKEY_")}
        values = env
    else:
        cfg = doc["config"]
        keys = set(cfg)
        values = {f"STARKEY_{k.upper()}": v for k, v in cfg.items()}
    assert keys - ENV_ONLY <= fields, keys - ENV_ONLY - fields
    assert {"console_url", "tenant_id", "owned_namespaces", "policy_tables"} <= keys
    if fmt == "helm":
        assert doc["image"]["repository"] == "starkey" and doc["image"]["tag"] == "local"
    pol = json.loads(values["STARKEY_POLICY_TABLES"])
    assert pol == [{"schema": "demo", "table": "t", "alias": "trips", "select": "id, city", "filter": "id > 1"}]


async def test_starkey_read_write_loads_in_real_settings(client):
    r = await client.post(
        f"{BASE}/generate",
        json=_skgen(
            format="compose",
            mode="read-write",
            owned_namespaces=["team_alpha_db"],
            s3_buckets=["team-alpha-lake"],
            iceberg={"compaction": False, "target_file_size_mb": 64},
        ),
        headers=USER,
    )
    assert r.status_code == 200, r.text
    env = yaml.safe_load(r.json()["output"])["services"]["team-alpha-sidecar"]["environment"]
    s = _load_real_settings(env)
    assert s.tenant_id == "team-alpha" and s.owned_namespace_set == {"team_alpha_db"}
    assert s.iceberg_enabled and s.iceberg_catalog_type == "rest" and not s.iceberg_compaction_enabled
    assert s.iceberg_target_file_size_mb == 64 and s.iceberg_warehouse == "s3://team-alpha-lake/iceberg"
    assert s.table_policies[0].table == "t"


async def test_starkey_read_only_loads_in_real_settings(client):
    body = _skgen(format="compose", s3_buckets=["team-alpha-data"])
    r = await client.post(f"{BASE}/generate", json=body, headers=USER)
    env = yaml.safe_load(r.json()["output"])["services"]["team-alpha-sidecar"]["environment"]
    s = _load_real_settings(env)
    assert not s.starburst_enabled and not s.iceberg_enabled and s.s3_bucket_list == ["team-alpha-data"]


@pytest.mark.parametrize(
    "extra",
    [
        {"mode": "read-write", "s3_buckets": ["b-lake"]},
        {"mode": "read-write", "owned_namespaces": ["ns"]},
        {"mode": "read-write", "owned_namespaces": ["ns"], "s3_buckets": ["b-lake"], "environment": "prod"},
        {"s3_buckets": ["Bad_Bucket"]},
    ],
)
async def test_starkey_read_write_validation(client, extra):
    r = await client.post(f"{BASE}/generate", json=_skgen(**extra), headers=USER)
    assert r.status_code == 422, r.text


async def test_save_accepts_starkey_helm_yaml(client, db):
    db.when(
        "INSERT INTO pod_config_builder_configs",
        rows=[{"id": 1, "tenant": "team-alpha", "yaml": "x", "created_by": "alice", "created_at": "t"}],
    )
    cfg = "config:\n  tenant_id: {}\n"
    ok = await client.post(
        f"{BASE}/configs", json={"tenant": "team-alpha", "yaml": cfg.format("team-alpha")}, headers=USER
    )
    assert ok.status_code == 201, ok.text
    bad = await client.post(f"{BASE}/configs", json={"tenant": "team-alpha", "yaml": cfg.format("other")}, headers=USER)
    assert bad.status_code == 422

"""EnvironmentsService: ping never raises, tokens are read from env vars and never returned, local seed, URL lookup."""

import httpx
import pytest

from starkey_api.core.settings import Settings
from starkey_api.features.environments import service as service_mod
from starkey_api.features.environments.service import EnvironmentsService, seed_local
from starkey_api.testing.db import make_ctx

from .conftest import MemEnvDb


class FakeTrinoInfo:
    def __init__(self, url: str) -> None:
        self.url = url

    async def rest_get(self, path: str, user: str | None = None):
        assert path == "/v1/info"
        return {"nodeVersion": {"version": "484"}, "starting": False}


def _mock_http(monkeypatch, handler) -> None:
    """Route the service's outbound httpx calls (API feature probe) through a MockTransport."""
    real = httpx.AsyncClient
    monkeypatch.setattr(
        service_mod.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )


async def _svc(db: MemEnvDb) -> EnvironmentsService:
    ctx = make_ctx(db=db, settings=Settings(env="dev"))
    await seed_local(ctx)
    return EnvironmentsService(ctx)


async def test_seed_local_uses_settings_env_and_trino_url():
    db = MemEnvDb()
    ctx = make_ctx(db=db, settings=Settings(env="uat", trino_host="trino", trino_port=8080))
    await seed_local(ctx)
    row = db.rows["uat"]
    assert row["is_local"] is True and row["kind"] == "uat" and row["trino_url"] == "http://trino:8080"


async def test_seed_local_moves_the_local_flag_when_settings_change():
    db = MemEnvDb()
    await seed_local(make_ctx(db=db, settings=Settings(env="dev")))
    await seed_local(make_ctx(db=db, settings=Settings(env="prod")))
    assert [n for n, r in db.rows.items() if r["is_local"]] == ["prod"]


async def test_trino_and_api_url_lookup_and_unknown_is_none():
    db = MemEnvDb()
    svc = await _svc(db)
    assert await svc.trino_url("dev") == "http://trino:8080"
    assert await svc.trino_url("ghost") is None
    assert await svc.trino_url(None) is None
    assert await svc.api_url("dev") is None


async def test_ping_ok_reports_trino_version(monkeypatch):
    monkeypatch.setattr(service_mod, "get_trino", lambda url: FakeTrinoInfo(url))
    svc = await _svc(MemEnvDb())
    assert await svc.ping("dev") == {"ok": True, "version": "484", "features": []}


async def test_ping_unreachable_is_ok_false_not_an_exception():
    db = MemEnvDb()
    svc = await _svc(db)
    db.rows["down"] = {
        "name": "down",
        "kind": "uat",
        "trino_url": "http://127.0.0.1:9",
        "api_url": None,
        "token_env": None,
        "air_gapped": False,
        "is_local": False,
        "color": None,
    }
    res = await svc.ping("down")
    assert res["ok"] is False and res["version"] is None and res["features"] == []
    assert "trino unreachable" in res["error"]


async def test_air_gapped_env_is_not_pinged(monkeypatch):
    def boom(url):
        raise AssertionError("air-gapped environments must not be contacted")

    monkeypatch.setattr(service_mod, "get_trino", boom)
    db = MemEnvDb()
    svc = await _svc(db)
    db.rows["sealed"] = {
        "name": "sealed",
        "kind": "prod",
        "trino_url": "https://trino.sealed",
        "api_url": None,
        "token_env": None,
        "air_gapped": True,
        "is_local": False,
        "color": None,
    }
    res = await svc.ping("sealed")
    assert res["ok"] is False and "air-gapped" in res["error"]


async def test_ping_reads_token_from_env_var_and_never_returns_it(monkeypatch):
    secret = "s3cr3t-value-xyz"
    monkeypatch.setenv("STARKEY_TEST_UAT_TOKEN", secret)
    monkeypatch.setattr(service_mod, "get_trino", lambda url: FakeTrinoInfo(url))
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx.Response(
            200,
            json={
                "items": [
                    {"id": "teams", "status": "ok"},
                    {"id": "jobs", "status": "ok"},
                    {"id": "dags", "status": "failed"},
                ]
            },
        )

    _mock_http(monkeypatch, handler)

    db = MemEnvDb()
    svc = await _svc(db)
    db.rows["uat"] = {
        "name": "uat",
        "kind": "uat",
        "trino_url": "https://trino.uat",
        "api_url": "https://starkey.uat",
        "token_env": "STARKEY_TEST_UAT_TOKEN",
        "air_gapped": False,
        "is_local": False,
        "color": None,
    }
    res = await svc.ping("uat")
    assert res == {"ok": True, "version": "484", "features": ["jobs", "teams"]}
    assert seen == [f"Bearer {secret}"]
    assert secret not in repr(res)


async def test_ping_fails_when_api_probe_fails(monkeypatch):
    monkeypatch.setattr(service_mod, "get_trino", lambda url: FakeTrinoInfo(url))

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    _mock_http(monkeypatch, handler)
    db = MemEnvDb()
    svc = await _svc(db)
    db.rows["uat"] = {
        "name": "uat",
        "kind": "uat",
        "trino_url": "https://trino.uat",
        "api_url": "https://starkey.uat",
        "token_env": None,
        "air_gapped": False,
        "is_local": False,
        "color": None,
    }
    res = await svc.ping("uat")
    assert res["ok"] is False and res["version"] == "484" and "api unreachable" in res["error"]


@pytest.mark.parametrize("bad", ["not-a-url", "ftp://x.example.com"])
async def test_invalid_urls_are_rejected_by_the_request_model(bad):
    from pydantic import ValidationError

    from starkey_api.features.environments.router import EnvIn

    with pytest.raises(ValidationError):
        EnvIn(name="uat", kind="uat", trino_url=bad)

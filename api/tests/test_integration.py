"""Against the running stack (auto-skipped by the Trino Console pytest plugin when :8700 is down)."""

from __future__ import annotations

import os

import httpx
import pytest

API = os.environ.get("CONSOLE_API_URL", "http://localhost:8700")

pytestmark = pytest.mark.integration


async def test_health_and_features_live():
    async with httpx.AsyncClient(base_url=API, timeout=10) as c:
        r = await c.get("/api/v1/health")
        assert r.status_code == 200
        body = r.json()
        assert body["db"] == "ok" and body["status"] in ("ok", "degraded")
        if body["trino"] == "ok":
            assert body["trino_version"] == "484"
        feats = (await c.get("/api/v1/features")).json()
        assert isinstance(feats, list)
        for f in feats:
            assert set(f) == {"id", "title", "status", "error", "requires"}
        pub = (await c.get("/api/v1/settings/public")).json()
        assert set(pub) == {"env", "public_trino_url", "trino_version", "auth_mode"}

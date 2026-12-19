"""EnvironmentsService: registry CRUD, remote ping and URL lookup for the query API's env routing.

Registered as service 'environments' in on_startup. Ping never raises: unreachable endpoints return ok=false.
Tokens are never stored or returned: `token_env` is the NAME of an environment variable read at ping time.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import httpx

from console_api.core.trino import get_trino

log = logging.getLogger("console.environments")

TABLE = "environments_envs"  # search_path is console (set by core.db)
KINDS = ("dev", "uat", "prod")
PING_TIMEOUT_S = 5.0
COLUMNS = "name, kind, trino_url, api_url, token_env, air_gapped, is_local, color, created_at, updated_at"


class EnvError(Exception):
    status = 400


class EnvNotFound(EnvError):
    status = 404


class EnvConflict(EnvError):
    status = 409


class EnvInvalid(EnvError):
    status = 422


def _ping_fail(error: str) -> dict[str, Any]:
    return {"ok": False, "version": None, "features": [], "error": error}


class EnvironmentsService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    @property
    def db(self) -> Any:
        return self.ctx.db

    # ------------------------------------------------------------------ registry reads

    async def list(self) -> list[dict[str, Any]]:
        return await self.db.fetch(f"SELECT {COLUMNS} FROM {TABLE} ORDER BY is_local DESC, kind, name")

    async def get(self, name: str) -> dict[str, Any] | None:
        return await self.db.fetchrow(f"SELECT {COLUMNS} FROM {TABLE} WHERE name = %s", name)

    async def current(self) -> dict[str, Any] | None:
        """The local environment (the one this control plane runs against)."""
        return await self.db.fetchrow(f"SELECT {COLUMNS} FROM {TABLE} WHERE is_local ORDER BY name LIMIT 1")

    async def trino_url(self, name: str | None) -> str | None:
        """Used by query_api: Trino base URL for an environment name (None when unknown)."""
        if not name:
            return None
        row = await self.db.fetchrow(f"SELECT trino_url FROM {TABLE} WHERE name = %s", name)
        return row["trino_url"] if row else None

    async def api_url(self, name: str | None) -> str | None:
        if not name:
            return None
        row = await self.db.fetchrow(f"SELECT api_url FROM {TABLE} WHERE name = %s", name)
        return row["api_url"] if row else None

    # ------------------------------------------------------------------ writes

    async def create(self, data: dict[str, Any]) -> dict[str, Any]:
        if await self.get(data["name"]) is not None:
            raise EnvConflict(f"environment {data['name']!r} already exists")
        await self.db.execute(
            f"""INSERT INTO {TABLE} (name, kind, trino_url, api_url, token_env, air_gapped, color)
                VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            data["name"],
            data["kind"],
            data["trino_url"],
            data.get("api_url"),
            data.get("token_env"),
            bool(data.get("air_gapped", False)),
            data.get("color"),
        )
        return await self.must_get(data["name"])

    async def update(self, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        await self.must_get(name)
        allowed = ("kind", "trino_url", "api_url", "token_env", "air_gapped", "color")
        fields = {k: v for k, v in patch.items() if k in allowed}
        if fields:
            sets = ", ".join(f"{k} = %s" for k in fields)
            await self.db.execute(
                f"UPDATE {TABLE} SET {sets}, updated_at = now() WHERE name = %s",
                *fields.values(),
                name,
            )
        return await self.must_get(name)

    async def delete(self, name: str) -> None:
        row = await self.must_get(name)
        if row["is_local"]:
            raise EnvConflict("the local environment cannot be deleted")
        await self.db.execute(f"DELETE FROM {TABLE} WHERE name = %s", name)

    async def must_get(self, name: str) -> dict[str, Any]:
        row = await self.get(name)
        if row is None:
            raise EnvNotFound(f"environment {name!r} not found")
        return row

    # ------------------------------------------------------------------ ping

    async def ping(self, name: str) -> dict[str, Any]:
        """{ok, version, features} for a registered environment. Never raises for an unreachable endpoint."""
        row = await self.must_get(name)
        if row["air_gapped"]:
            return _ping_fail("air-gapped environment: remote ping disabled")

        errors: list[str] = []
        version: str | None = None
        trino_ok = False
        try:
            info = await asyncio.wait_for(get_trino(row["trino_url"]).rest_get("/v1/info"), PING_TIMEOUT_S)
            trino_ok = True
            if isinstance(info, dict):
                version = (info.get("nodeVersion") or {}).get("version")
        except Exception as e:  # unreachable, timeout, bad JSON, HTTP error
            errors.append(f"trino unreachable: {type(e).__name__}")

        features: list[str] = []
        api_ok: bool | None = None
        if row["api_url"]:
            api_ok, features, api_err = await self._probe_api(row["api_url"], row["token_env"])
            if api_err:
                errors.append(api_err)

        ok = trino_ok and (api_ok is not False)
        out: dict[str, Any] = {"ok": ok, "version": version, "features": features}
        if errors:
            out["error"] = "; ".join(errors)
        return out

    async def _probe_api(self, api_url: str, token_env: str | None) -> tuple[bool, list[str], str | None]:
        headers: dict[str, str] = {"Accept": "application/json"}
        token = os.environ.get(token_env) if token_env else None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            async with httpx.AsyncClient(timeout=PING_TIMEOUT_S) as http:
                r = await http.get(api_url.rstrip("/") + "/api/v1/features", headers=headers)
                r.raise_for_status()
                items = r.json()
        except Exception as e:
            return False, [], f"api unreachable: {type(e).__name__}"
        if isinstance(items, dict):
            items = items.get("items", [])
        ids = [str(f["id"]) for f in items if isinstance(f, dict) and f.get("status") == "ok" and f.get("id")]
        return True, sorted(ids), None


async def seed_local(ctx: Any) -> None:
    """Make the local environment (name = settings.env, trino_url = settings.trino_url) the only is_local row."""
    settings = ctx.settings
    name = settings.env
    kind = settings.env if settings.env in KINDS else "dev"
    try:
        await ctx.db.execute(f"UPDATE {TABLE} SET is_local = false WHERE is_local AND name <> %s", name)
        await ctx.db.execute(
            f"""INSERT INTO {TABLE} (name, kind, trino_url, is_local)
                VALUES (%s, %s, %s, true)
                ON CONFLICT (name) DO UPDATE SET trino_url = EXCLUDED.trino_url, kind = EXCLUDED.kind,
                    is_local = true, updated_at = now()""",
            name,
            kind,
            settings.trino_url,
        )
    except Exception:
        log.exception("could not seed the local environment %r", name)
        raise

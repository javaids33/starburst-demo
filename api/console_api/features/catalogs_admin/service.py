"""CatalogsAdminService: versioned dynamic catalogs with drop+create apply, rollback, secrets and reconcile.

Trino 484 has no ALTER CATALOG / CREATE OR REPLACE CATALOG: an edit is DROP + CREATE (brief outage). Managed
catalogs are created with LITERAL values; secrets are decrypted at apply time only and never leave this module
except inside the CREATE CATALOG statement sent to Trino.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from psycopg.types.json import Jsonb

from ...core.sqlsafe import quote_ident, sql_literal
from .connectors import (
    NAME_RE,
    PROP_KEY_RE,
    READ_ONLY,
    REDACTED,
    TEMPLATES,
    connector_id,
    is_secret_key,
)

log = logging.getLogger("console.catalogs_admin")
SOURCE = "console-catalogs_admin"
_LOCK = asyncio.Lock()


class CatalogError(Exception):
    def __init__(self, status: int, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.extra = extra


def _template_secret_keys(connector: str) -> set[str]:
    t = TEMPLATES.get(connector)
    return {f["key"] for f in t[1] if f["secret"]} if t else set()


def _lit(v: Any) -> str:
    if isinstance(v, bool):
        return sql_literal("true" if v else "false")
    return sql_literal(str(v))


def build_create_sql(name: str, connector: str, props: dict[str, Any]) -> str:
    """CREATE CATALOG with literal, escaped values (o'brien -> 'o''brien')."""
    cid = connector_id(connector)
    if not NAME_RE.match(cid.replace("-", "_")):
        raise CatalogError(400, f"invalid connector {connector!r}")
    items = []
    for k, v in sorted(props.items()):
        if not PROP_KEY_RE.match(k):
            raise CatalogError(400, f"invalid property key {k!r}")
        items.append(f'"{k}" = {_lit(v)}')
    with_clause = f" WITH ({', '.join(items)})" if items else ""
    return f"CREATE CATALOG {quote_ident(name)} USING {cid}{with_clause}"


class CatalogsAdminService:
    def __init__(self, ctx: Any):
        self.ctx = ctx
        self.db = ctx.db

    # ------------------------------------------------------------ secrets
    async def store_secret(self, ref: str | None, value: str) -> int:
        """Encrypt `value`; when `ref` is given it moves to this newest row (older rows keep their id, lose the ref)."""
        token = self.ctx.settings.fernet().encrypt(str(value).encode()).decode()
        async with self.db.transaction() as tx:
            if ref:
                await tx.execute("UPDATE catalogs_admin_secrets SET ref = NULL WHERE ref = %s", ref)
            row = await tx.fetchrow(
                "INSERT INTO catalogs_admin_secrets (ref, ciphertext) VALUES (%s, %s) RETURNING id", ref, token
            )
        return int(row["id"])

    async def has_secret_ref(self, ref: str) -> bool:
        return bool(await self.db.fetchval("SELECT 1 FROM catalogs_admin_secrets WHERE ref = %s", ref))

    async def _decrypt(self, secret_id: int) -> str:
        ct = await self.db.fetchval("SELECT ciphertext FROM catalogs_admin_secrets WHERE id = %s", secret_id)
        if ct is None:
            raise CatalogError(500, f"secret {secret_id} missing")
        return self.ctx.settings.fernet().decrypt(ct.encode()).decode()

    async def _resolve(self, props: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        out: dict[str, Any] = {}
        secrets: list[str] = []
        for k, v in props.items():
            if isinstance(v, dict) and "$secret" in v:
                val = await self._decrypt(int(v["$secret"]))
                secrets.append(val)
                out[k] = val
            else:
                out[k] = v
        return out, secrets

    @staticmethod
    def _redact_text(text: str, secrets: list[str]) -> str:
        for s in secrets:
            if s:
                text = text.replace(s, REDACTED)
        return text

    @staticmethod
    def redact(props: dict[str, Any]) -> dict[str, Any]:
        return {k: (REDACTED if isinstance(v, dict) else v) for k, v in sorted(props.items())}

    async def _store_props(self, name: str, connector: str, incoming: dict[str, Any],
                           previous: dict[str, Any] | None) -> dict[str, Any]:
        """Turn user-supplied props into stored form: secret keys become {"$secret": id}."""
        secret_keys = _template_secret_keys(connector)
        out: dict[str, Any] = {}
        for k, v in incoming.items():
            if not isinstance(k, str) or not PROP_KEY_RE.match(k):
                raise CatalogError(400, f"invalid property key {k!r}")
            if isinstance(v, dict) and "$secret_ref" in v:
                row = await self.db.fetchrow("SELECT id FROM catalogs_admin_secrets WHERE ref = %s", v["$secret_ref"])
                if not row:
                    raise CatalogError(400, f"unknown secret ref {v['$secret_ref']!r}")
                out[k] = {"$secret": int(row["id"])}
            elif isinstance(v, dict) and "$secret" in v:
                if not (previous and previous.get(k) == v):
                    raise CatalogError(400, "raw $secret ids are not accepted")
                out[k] = v
            elif v is None:
                continue
            elif isinstance(v, (dict, list)):
                raise CatalogError(400, f"property {k!r} must be a scalar")
            elif is_secret_key(k) or k in secret_keys:
                if v == REDACTED or v == "":
                    if previous and isinstance(previous.get(k), dict):
                        out[k] = previous[k]
                        continue
                    if v == REDACTED:
                        raise CatalogError(400, f"secret {k!r} has no previous value to keep")
                    continue
                out[k] = {"$secret": await self.store_secret(f"catalogs.{name}.{k}", str(v))}
            else:
                out[k] = v
        # secret keys omitted entirely from an update keep their previous value
        if previous:
            for k, v in previous.items():
                if k not in incoming and isinstance(v, dict):
                    out[k] = v
        return out

    # ------------------------------------------------------------ trino
    async def _trino_catalogs(self) -> dict[str, str]:
        res = await self.ctx.trino.execute(
            "SELECT catalog_name, connector_name FROM system.metadata.catalogs", source=SOURCE
        )
        if res.error:
            raise CatalogError(502, f"trino: {res.error.message}")
        return {str(r[0]): str(r[1]) for r in res.rows}

    async def _run_ddl(self, sql: str, secrets: list[str]) -> str | None:
        try:
            res = await self.ctx.trino.execute(sql, source=SOURCE)
        except Exception as e:  # noqa: BLE001
            return self._redact_text(str(e), secrets)
        if res.error:
            return self._redact_text(res.error.message, secrets)
        return None

    async def apply_version(self, name: str, version: int) -> str | None:
        """DROP IF EXISTS + CREATE CATALOG for a stored version. Returns an error string (secrets redacted) or None."""
        cat = await self.db.fetchrow("SELECT connector FROM catalogs_admin_catalogs WHERE name = %s", name)
        ver = await self.db.fetchrow(
            "SELECT properties FROM catalogs_admin_versions WHERE name = %s AND version = %s", name, version
        )
        if not cat or not ver:
            raise CatalogError(404, f"catalog {name!r} version {version} not found")
        props, secrets = await self._resolve(ver["properties"])
        try:
            create_sql = build_create_sql(name, cat["connector"], props)
        except CatalogError as e:
            return str(e)
        err = await self._run_ddl(f"DROP CATALOG IF EXISTS {quote_ident(name)}", secrets)
        if err:
            return err
        return await self._run_ddl(create_sql, secrets)

    async def _history(self, name: str, action: str, version: int | None, outcome: str,
                       error: str | None, actor: str | None) -> None:
        await self.db.execute(
            "INSERT INTO catalogs_admin_history (name, action, version, outcome, error, actor) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            name, action, version, outcome, error, actor,
        )

    def _publish(self, name: str, action: str) -> None:
        self.ctx.bus.publish("catalog.changed", {"name": name, "action": action})

    # ------------------------------------------------------------ validation / lookup
    def _check_name(self, name: str) -> None:
        if not NAME_RE.match(name or ""):
            raise CatalogError(400, "catalog name must match ^[a-z][a-z0-9_]*$")
        if name in READ_ONLY:
            raise CatalogError(400, f"catalog {name!r} is read-only")

    async def _managed(self, name: str) -> dict[str, Any]:
        if name in READ_ONLY:
            raise CatalogError(400, f"catalog {name!r} is read-only")
        row = await self.db.fetchrow("SELECT * FROM catalogs_admin_catalogs WHERE name = %s", name)
        if row and row["managed"]:
            return row
        live = await self._trino_catalogs()
        if name in live:
            raise CatalogError(400, f"catalog {name!r} is not managed by Trino Console (read-only); adopt it first")
        raise CatalogError(404, f"catalog {name!r} not found")

    async def _version_props(self, name: str, version: int) -> dict[str, Any]:
        row = await self.db.fetchrow(
            "SELECT properties FROM catalogs_admin_versions WHERE name = %s AND version = %s", name, version
        )
        if not row:
            raise CatalogError(404, f"catalog {name!r} version {version} not found")
        return row["properties"]

    # ------------------------------------------------------------ operations
    async def create(self, name: str, connector: str, props: dict[str, Any], actor: str,
                     note: str | None = None) -> dict[str, Any]:
        self._check_name(name)
        if not connector:
            raise CatalogError(400, "connector is required")
        async with _LOCK:
            if await self.db.fetchval("SELECT 1 FROM catalogs_admin_catalogs WHERE name = %s", name) or \
                    name in await self._trino_catalogs():
                raise CatalogError(409, f"catalog {name!r} already exists")
            stored = await self._store_props(name, connector, props or {}, None)
            async with self.db.transaction() as tx:
                await tx.execute(
                    "INSERT INTO catalogs_admin_catalogs (name, connector, current_version, managed, desired_state) "
                    "VALUES (%s, %s, 1, true, 'active')", name, connector)
                await tx.execute(
                    "INSERT INTO catalogs_admin_versions (name, version, properties, created_by, note) "
                    "VALUES (%s, 1, %s, %s, %s)", name, Jsonb(stored), actor, note)
            err = await self.apply_version(name, 1)
            if err:
                await self._run_ddl(f"DROP CATALOG IF EXISTS {quote_ident(name)}", [])
                await self.db.execute("DELETE FROM catalogs_admin_versions WHERE name = %s", name)
                await self.db.execute("DELETE FROM catalogs_admin_catalogs WHERE name = %s", name)
                await self._history(name, "create", 1, "failed", err, actor)
                raise CatalogError(400, f"create failed: {err}", outcome="failed", error=err)
            await self._history(name, "create", 1, "ok", None, actor)
        self._publish(name, "create")
        return await self.get_definition(name)

    async def _new_version(self, name: str, action: str, stored: dict[str, Any], actor: str,
                           note: str | None) -> dict[str, Any]:
        cat = await self._managed(name)
        prev_v = cat["current_version"]
        new_v = int(await self.db.fetchval(
            "SELECT COALESCE(max(version), 0) + 1 FROM catalogs_admin_versions WHERE name = %s", name))
        await self.db.execute(
            "INSERT INTO catalogs_admin_versions (name, version, properties, created_by, note) "
            "VALUES (%s, %s, %s, %s, %s)", name, new_v, Jsonb(stored), actor, note)
        active = cat["desired_state"] == "active"
        err = await self.apply_version(name, new_v) if active else None
        if err:
            restore = await self.apply_version(name, prev_v)
            msg = err if not restore else f"{err} (restoring v{prev_v} also failed: {restore})"
            await self._history(name, action, new_v, "rolled_back" if not restore else "failed", msg, actor)
            raise CatalogError(
                400, f"{action} failed, previous version v{prev_v} "
                + ("restored" if not restore else "could not be restored") + f": {err}",
                outcome="rolled_back" if not restore else "failed", error=err, version=new_v)
        await self.db.execute("UPDATE catalogs_admin_catalogs SET current_version = %s WHERE name = %s", new_v, name)
        await self._history(name, action, new_v, "ok", None, actor)
        self._publish(name, action)
        return await self.get_definition(name)

    async def update(self, name: str, props: dict[str, Any], actor: str, note: str | None = None) -> dict[str, Any]:
        async with _LOCK:
            cat = await self._managed(name)
            prev = await self._version_props(name, cat["current_version"])
            stored = await self._store_props(name, cat["connector"], props or {}, prev)
            return await self._new_version(name, "update", stored, actor, note)

    async def rollback(self, name: str, version: int, actor: str) -> dict[str, Any]:
        async with _LOCK:
            await self._managed(name)
            old = await self._version_props(name, version)
            return await self._new_version(name, "rollback", old, actor, f"rollback to v{version}")

    async def disable(self, name: str, actor: str = "system") -> dict[str, Any]:
        async with _LOCK:
            cat = await self._managed(name)
            err = await self._run_ddl(f"DROP CATALOG IF EXISTS {quote_ident(name)}", [])
            if err:
                await self._history(name, "disable", cat["current_version"], "failed", err, actor)
                raise CatalogError(400, f"disable failed: {err}")
            await self.db.execute("UPDATE catalogs_admin_catalogs SET desired_state = 'disabled' WHERE name = %s", name)
            await self._history(name, "disable", cat["current_version"], "ok", None, actor)
        self._publish(name, "disable")
        return await self.get_definition(name)

    async def enable(self, name: str, actor: str = "system") -> dict[str, Any]:
        async with _LOCK:
            cat = await self._managed(name)
            err = await self.apply_version(name, cat["current_version"])
            if err:
                await self._history(name, "enable", cat["current_version"], "failed", err, actor)
                raise CatalogError(400, f"enable failed: {err}")
            await self.db.execute("UPDATE catalogs_admin_catalogs SET desired_state = 'active' WHERE name = %s", name)
            await self._history(name, "enable", cat["current_version"], "ok", None, actor)
        self._publish(name, "enable")
        return await self.get_definition(name)

    async def delete(self, name: str, confirm: str | None, actor: str) -> None:
        if confirm != name:
            raise CatalogError(400, "pass ?confirm=<catalog name> to delete")
        async with _LOCK:
            await self._managed(name)
            err = await self._run_ddl(f"DROP CATALOG IF EXISTS {quote_ident(name)}", [])
            if err:
                await self._history(name, "delete", None, "failed", err, actor)
                raise CatalogError(400, f"delete failed: {err}")
            await self.db.execute(
                "DELETE FROM catalogs_admin_secrets WHERE ref LIKE %s", f"catalogs.{name}.%")
            await self.db.execute("DELETE FROM catalogs_admin_versions WHERE name = %s", name)
            await self.db.execute("DELETE FROM catalogs_admin_catalogs WHERE name = %s", name)
            await self._history(name, "delete", None, "ok", None, actor)
        self._publish(name, "delete")

    async def adopt(self, name: str, connector: str, props: dict[str, Any], actor: str) -> dict[str, Any]:
        self._check_name(name)
        async with _LOCK:
            live = await self._trino_catalogs()
            if name not in live:
                raise CatalogError(404, f"catalog {name!r} does not exist in Trino")
            if await self.db.fetchval("SELECT 1 FROM catalogs_admin_catalogs WHERE name = %s", name):
                raise CatalogError(409, f"catalog {name!r} is already managed")
            stored = await self._store_props(name, connector or live[name], props or {}, None)
            async with self.db.transaction() as tx:
                await tx.execute(
                    "INSERT INTO catalogs_admin_catalogs (name, connector, current_version, managed, desired_state) "
                    "VALUES (%s, %s, 1, true, 'active')", name, connector or live[name])
                await tx.execute(
                    "INSERT INTO catalogs_admin_versions (name, version, properties, created_by, note) "
                    "VALUES (%s, 1, %s, %s, 'adopted')", name, Jsonb(stored), actor)
            await self._history(name, "adopt", 1, "ok", None, actor)
        self._publish(name, "adopt")
        return await self.get_definition(name)

    async def test(self, name: str) -> dict[str, Any]:
        t0 = time.monotonic()
        try:
            res = await self.ctx.trino.execute(f"SHOW SCHEMAS FROM {quote_ident(name)}", source=SOURCE)
            err = res.error.message if res.error else None
            n = len(res.rows)
        except Exception as e:  # noqa: BLE001
            err, n = str(e), 0
        return {"name": name, "ok": err is None, "schemas": n, "error": err,
                "latency_ms": int((time.monotonic() - t0) * 1000)}

    # ------------------------------------------------------------ reads
    async def get_definition(self, name: str, redacted: bool = True) -> dict[str, Any]:
        cat = await self.db.fetchrow("SELECT * FROM catalogs_admin_catalogs WHERE name = %s", name)
        if not cat:
            raise CatalogError(404, f"catalog {name!r} is not managed")
        props = await self._version_props(name, cat["current_version"])
        if not redacted:
            props, _ = await self._resolve(props)
        else:
            props = self.redact(props)
        return {"name": name, "connector": cat["connector"], "current_version": cat["current_version"],
                "managed": cat["managed"], "desired_state": cat["desired_state"], "properties": props,
                "created_at": cat["created_at"]}

    async def list_versions(self, name: str) -> list[dict[str, Any]]:
        rows = await self.db.fetch(
            "SELECT version, properties, created_by, created_at, note FROM catalogs_admin_versions "
            "WHERE name = %s ORDER BY version DESC", name)
        if not rows:
            raise CatalogError(404, f"catalog {name!r} is not managed")
        return [{**r, "properties": self.redact(r["properties"])} for r in rows]

    async def history(self, name: str, limit: int = 100) -> list[dict[str, Any]]:
        return await self.db.fetch(
            "SELECT id, name, action, version, outcome, error, actor, ts FROM catalogs_admin_history "
            "WHERE name = %s ORDER BY id DESC LIMIT %s", name, limit)

    async def list_catalogs(self) -> list[dict[str, Any]]:
        live = await self._trino_catalogs()
        defs = {r["name"]: r for r in await self.db.fetch("SELECT * FROM catalogs_admin_catalogs ORDER BY name")}
        out = []
        for name in sorted(set(live) | set(defs)):
            d = defs.get(name)
            if d is None:
                drift = "unmanaged"
            elif d["managed"] and d["desired_state"] == "active" and name not in live:
                drift = "missing"
            elif d["desired_state"] == "disabled" and name in live:
                drift = "unmanaged"
            else:
                drift = "in_sync"
            out.append({
                "name": name,
                "connector": (d["connector"] if d else live.get(name)),
                "live": name in live,
                "managed": bool(d and d["managed"]),
                "read_only": name in READ_ONLY or d is None,
                "desired_state": d["desired_state"] if d else None,
                "current_version": d["current_version"] if d else None,
                "drift": drift,
            })
        return out

    # ------------------------------------------------------------ reconcile
    async def reconcile(self) -> list[dict[str, Any]]:
        """Re-create managed, active catalogs that vanished from Trino. Returns what was done."""
        done = []
        async with _LOCK:
            live = await self._trino_catalogs()
            rows = await self.db.fetch(
                "SELECT name, current_version FROM catalogs_admin_catalogs WHERE managed AND desired_state = 'active'")
            for r in rows:
                if r["name"] in live:
                    continue
                err = await self.apply_version(r["name"], r["current_version"])
                await self._history(r["name"], "reconcile", r["current_version"], "failed" if err else "ok",
                                    err, "reconciler")
                if err:
                    log.warning("reconcile of %s failed: %s", r["name"], err)
                else:
                    self._publish(r["name"], "reconcile")
                done.append({"name": r["name"], "error": err})
        return done

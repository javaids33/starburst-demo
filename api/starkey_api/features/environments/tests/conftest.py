"""Shared in-memory stand-in for the environments table (unit tests only; pg tests use the real schema)."""

from __future__ import annotations

import re
from typing import Any


class MemEnvDb:
    """Implements the handful of SQL shapes environments/service.py issues, backed by a dict."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _copy(row: dict[str, Any] | None) -> dict[str, Any] | None:
        return dict(row) if row else None

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        assert "FROM environments_envs" in sql, sql
        return [dict(r) for r in sorted(self.rows.values(), key=lambda r: r["name"])]

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        if "WHERE is_local" in sql:
            return self._copy(next((r for r in self.rows.values() if r["is_local"]), None))
        if sql.lstrip().startswith("SELECT trino_url"):
            row = self.rows.get(args[0])
            return {"trino_url": row["trino_url"]} if row else None
        if sql.lstrip().startswith("SELECT api_url"):
            row = self.rows.get(args[0])
            return {"api_url": row["api_url"]} if row else None
        if "WHERE name = %s" in sql:
            return self._copy(self.rows.get(args[0]))
        raise AssertionError(f"unexpected fetchrow: {sql}")

    async def execute(self, sql: str, *args: Any) -> int:
        s = " ".join(sql.split())
        if s.startswith("INSERT INTO environments_envs") and "ON CONFLICT" in s:
            name, kind, url, is_local = args[0], args[1], args[2], True
            row = self.rows.setdefault(
                name, {"name": name, "api_url": None, "token_env": None, "air_gapped": False, "color": None}
            )
            row.update(kind=kind, trino_url=url, is_local=is_local)
            return 1
        if s.startswith("INSERT INTO environments_envs"):
            name, kind, url, api_url, token_env, air_gapped, color = args
            self.rows[name] = {
                "name": name,
                "kind": kind,
                "trino_url": url,
                "api_url": api_url,
                "token_env": token_env,
                "air_gapped": air_gapped,
                "is_local": False,
                "color": color,
            }
            return 1
        if s.startswith("UPDATE environments_envs SET is_local = false"):
            for r in self.rows.values():
                if r["is_local"] and r["name"] != args[0]:
                    r["is_local"] = False
            return 1
        if s.startswith("UPDATE environments_envs SET"):
            head = s.split("SET", 1)[1].split(", updated_at", 1)[0]
            fields = re.findall(r"(\w+) = %s", head)
            name = args[-1]
            for k, v in zip(fields, args[:-1], strict=True):
                self.rows[name][k] = v
            return 1
        if s.startswith("DELETE FROM environments_envs"):
            return 1 if self.rows.pop(args[0], None) else 0
        raise AssertionError(f"unexpected execute: {sql}")

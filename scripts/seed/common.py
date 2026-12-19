"""Shared helpers for the Trino Console demo seeders.

Python stdlib + httpx only. Talks to Trino over its HTTP protocol (POST /v1/statement,
then follow nextUri) with the seeder identity: X-Trino-User: seed, X-Trino-Source: console-internal,
so every seeder query is excluded from the query_events watermark by the core.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

import httpx

TRINO_URL = os.environ.get("CONSOLE_TRINO_URL", "http://localhost:8080")
SEED_USER = "seed"
SEED_SOURCE = "console-internal"

REPO_ROOT = Path(__file__).resolve().parents[2]
GRAPH_DIR = REPO_ROOT / "deploy" / "seed" / "graph"

_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
_RETRY_STATUS = {502, 503, 504}


class TrinoError(RuntimeError):
    """A Trino query failed (returned an error object) or the HTTP call failed."""

    def __init__(
        self, message: str, sql: str | None = None, error_name: str | None = None
    ):
        super().__init__(message)
        self.sql = sql
        self.error_name = error_name


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]] = field(default_factory=list)

    def scalar(self) -> Any:
        return self.rows[0][0] if self.rows else None


class Trino:
    """Minimal synchronous Trino client over the statement protocol."""

    def __init__(
        self,
        url: str = TRINO_URL,
        *,
        user: str = SEED_USER,
        source: str = SEED_SOURCE,
        client: httpx.Client | None = None,
        timeout: float = 900.0,
    ) -> None:
        self.user = user
        self.source = source
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=url, timeout=timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _headers(self) -> dict[str, str]:
        return {"X-Trino-User": self.user, "X-Trino-Source": self.source}

    def _request(
        self, method: str, url: str, sql: str | None, attempts: int = 5
    ) -> dict[str, Any]:
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                if method == "POST":
                    resp = self._client.post(
                        url, content=(sql or "").encode(), headers=self._headers()
                    )
                else:
                    resp = self._client.get(url, headers=self._headers())
            except httpx.TransportError as exc:  # connection reset, timeout, ...
                last = exc
            else:
                if resp.status_code in _RETRY_STATUS:
                    last = TrinoError(f"HTTP {resp.status_code} from Trino", sql)
                elif resp.status_code >= 400:
                    raise TrinoError(
                        f"HTTP {resp.status_code} from Trino: {resp.text[:300]}", sql
                    )
                else:
                    return resp.json()
            time.sleep(min(2**attempt, 10))
        raise TrinoError(f"Trino request failed after {attempts} attempts: {last}", sql)

    def execute(self, sql: str) -> QueryResult:
        """Run one statement to completion and return its columns and rows."""
        payload = self._request("POST", "/v1/statement", sql)
        columns: list[str] = []
        rows: list[list[Any]] = []
        while True:
            if "error" in payload:
                err = payload["error"]
                raise TrinoError(
                    f"{err.get('errorName', 'ERROR')}: {err.get('message', '')}",
                    sql,
                    err.get("errorName"),
                )
            if payload.get("columns"):
                columns = [c["name"] for c in payload["columns"]]
            rows.extend(payload.get("data") or [])
            next_uri = payload.get("nextUri")
            if not next_uri:
                break
            payload = self._request("GET", next_uri, None)
        return QueryResult(columns, rows)

    def rows(self, sql: str) -> list[list[Any]]:
        return self.execute(sql).rows

    def scalar(self, sql: str) -> Any:
        return self.execute(sql).scalar()


# ---------------------------------------------------------------- identifiers


def fqn(catalog: str, schema: str, table: str | None = None) -> str:
    """Lowercase, unquoted, dot-joined name. Mirrors the core fqn() rule for seeder use."""
    parts = [catalog, schema] + ([table] if table is not None else [])
    for part in parts:
        if not _IDENT.match(part):
            raise ValueError(f"not a plain lowercase identifier: {part!r}")
    return ".".join(parts)


def quote_literal(text: str) -> str:
    """SQL string literal with single quotes doubled."""
    return "'" + text.replace("'", "''") + "'"


def split_fqn(name: str) -> tuple[str, str, str]:
    parts = name.split(".")
    if len(parts) != 3:
        raise ValueError(f"expected catalog.schema.table, got {name!r}")
    return parts[0], parts[1], parts[2]


# ---------------------------------------------------------------- catalog lookups


def list_schemas(trino: Trino, catalog: str = "iceberg") -> set[str]:
    res = trino.execute(
        f"SELECT schema_name FROM {catalog}.information_schema.schemata"
    )
    return {r[0] for r in res.rows}


def list_tables(trino: Trino, catalog: str, schema: str) -> dict[str, str]:
    """Map table name -> table_type ('BASE TABLE' or 'VIEW') in one schema."""
    res = trino.execute(
        f"SELECT table_name, table_type FROM {catalog}.information_schema.tables "
        f"WHERE table_schema = {quote_literal(schema)}"
    )
    return {r[0]: r[1] for r in res.rows}


def table_comments(trino: Trino, catalog: str, schema: str) -> dict[str, str]:
    res = trino.execute(
        "SELECT table_name, comment FROM system.metadata.table_comments "
        f"WHERE catalog_name = {quote_literal(catalog)} AND schema_name = {quote_literal(schema)}"
    )
    return {r[0]: (r[1] or "") for r in res.rows}


def column_comments(
    trino: Trino, catalog: str, schema: str, table: str
) -> dict[str, str]:
    res = trino.execute(
        f"SELECT column_name, remarks FROM system.jdbc.columns WHERE table_cat = {quote_literal(catalog)} "
        f"AND table_schem = {quote_literal(schema)} AND table_name = {quote_literal(table)}"
    )
    return {r[0]: (r[1] or "") for r in res.rows}


# ---------------------------------------------------------------- SQL files


@dataclass(frozen=True)
class Statement:
    sql: str  # statement text without the trailing semicolon and without full-line comments
    comments: tuple[str, ...]  # full-line comments that immediately preceded it


def split_statements(text: str) -> list[Statement]:
    """Split a SQL file into statements.

    Full-line ``--`` comments are removed from the statement text and kept as ``comments``
    for the statement that follows them (used for ``-- refresh: <cron>`` directives).
    Semicolons inside single-quoted literals do not end a statement.
    """
    statements: list[Statement] = []
    pending: list[str] = []
    buf: list[str] = []
    in_quote = False
    for line in text.splitlines():
        stripped = line.strip()
        if not in_quote and stripped.startswith("--"):
            pending.append(stripped[2:].strip())
            continue
        for ch in line + "\n":
            if ch == "'":
                in_quote = not in_quote
            if ch == ";" and not in_quote:
                body = "".join(buf).strip()
                if body:
                    statements.append(Statement(body, tuple(pending)))
                    pending = []
                buf = []
            else:
                buf.append(ch)
    leftover = "".join(buf).strip()
    if leftover:
        raise ValueError(f"statement without terminating semicolon: {leftover[:80]!r}")
    return statements


def load_graph_statements(graph_dir: Path = GRAPH_DIR) -> list[Statement]:
    """All statements from deploy/seed/graph/NN_*.sql in filename order."""
    out: list[Statement] = []
    for path in sorted(graph_dir.glob("[0-9][0-9]_*.sql")):
        out.extend(split_statements(path.read_text(encoding="utf-8")))
    return out

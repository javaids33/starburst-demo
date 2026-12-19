"""
Starburst / Trino source.

History: this module used to wrap a DuckDB ``ATTACH ... (TYPE TRINO)`` extension.
No such extension exists for DuckDB (neither core nor community), so against public
Trino 484 the attach always failed. This version speaks the Trino HTTP client
protocol directly (``POST /v1/statement`` + ``nextUri`` paging) with httpx, which is
already a starkey dependency, and plugs into DuckDBEngine so that plans routed to
Engine.TRINO_FEDERATED (path B hint, path D heavy compute, cross-team refs) run on
Trino and come back as Arrow tables.

Headers sent on every request (see sidecar/docs/oss-trino.md):
  X-Trino-User, X-Trino-Source ('starkey'), X-Trino-Client-Tags ('starkey,<tenant>'),
  X-Trino-Catalog / X-Trino-Schema, optional X-Trino-Session, and
  Authorization: Bearer <jwt> only when a JWT is loaded and auth mode is jwt.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
import pyarrow as pa

from starkey.config import settings
from starkey.sources.base import Source

logger = logging.getLogger("starkey.sources.starburst")

TRINO_SOURCE = "starkey"
_RETRY_STATUS = {502, 503, 504}
_DECIMAL_RE = re.compile(r"^decimal\((\d+),\s*(\d+)\)$")


class TrinoQueryError(RuntimeError):
    """A Trino query failed (error payload or HTTP failure)."""

    def __init__(self, message: str, *, query_id: str | None = None, error_name: str | None = None):
        super().__init__(message)
        self.query_id = query_id
        self.error_name = error_name


@dataclass
class TrinoResult:
    """Fully materialised Trino result, with a DuckDB-cursor-like surface (to_arrow_table/fetch_arrow_table/fetchall)."""

    columns: list[str] = field(default_factory=list)
    types: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    query_id: str | None = None
    pages: int = 0

    def fetchall(self) -> list[tuple]:
        return [tuple(r) for r in self.rows]

    def fetchone(self) -> tuple | None:
        return tuple(self.rows[0]) if self.rows else None

    def fetch_arrow_table(self) -> pa.Table:
        arrays = []
        for i, ttype in enumerate(self.types):
            values = [r[i] for r in self.rows]
            arrays.append(_to_arrow(values, ttype))
        return pa.Table.from_arrays(arrays, names=self.columns)

    def to_arrow_table(self) -> pa.Table:
        """DuckDB 2.x spelling of :meth:`fetch_arrow_table`."""
        return self.fetch_arrow_table()


def _to_arrow(values: list[Any], ttype: str) -> pa.Array:
    """Map a Trino JSON column to Arrow. Temporal/uuid/json types stay as strings (Trino sends text)."""
    base = ttype.split("(")[0].strip().lower()
    try:
        if base in ("bigint", "integer", "smallint", "tinyint"):
            return pa.array(values, type=pa.int64())
        if base in ("double", "real"):
            return pa.array(
                [float(v) if isinstance(v, str) else v for v in values], type=pa.float64()
            )  # NaN/Infinity arrive as strings
        if base == "boolean":
            return pa.array(values, type=pa.bool_())
        if base == "decimal":
            m = _DECIMAL_RE.match(ttype.strip().lower())
            if m:
                p, s = int(m.group(1)), int(m.group(2))
                if p <= 38:
                    return pa.array([None if v is None else Decimal(v) for v in values], type=pa.decimal128(p, s))
        if base in ("array", "map", "row", "varbinary"):
            return pa.array([None if v is None else str(v) for v in values], type=pa.string())
        return pa.array(values, type=pa.string())
    except (pa.ArrowInvalid, pa.ArrowTypeError, ValueError, TypeError):
        return pa.array([None if v is None else str(v) for v in values], type=pa.string())


def _parse_session(raw: str) -> dict[str, str]:
    """'a=1,b=2' -> {'a': '1', 'b': '2'}."""
    out: dict[str, str] = {}
    for part in raw.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


class TrinoHttpClient:
    """Minimal Trino HTTP client: POST /v1/statement then follow nextUri until done."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        tls: bool = False,
        ca_cert: str = "",
        user: str = "starkey",
        tenant: str = "default",
        catalog: str = "",
        schema: str = "",
        token: str | None = None,
        session: dict[str, str] | None = None,
        timeout: float = 600.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.scheme = "https" if tls else "http"
        self.base = f"{self.scheme}://{host}:{port}"
        self.user = user
        self.tenant = tenant
        self.catalog = catalog
        self.schema = schema
        self.token = token
        self.session = session or {}
        self.timeout = timeout
        verify: Any = ca_cert if (tls and ca_cert) else True
        kwargs: dict[str, Any] = {"timeout": httpx.Timeout(30.0, connect=10.0)}
        if transport is not None:
            kwargs["transport"] = transport
        else:
            kwargs["verify"] = verify
        self._http = httpx.Client(**kwargs)

    def headers(self) -> dict[str, str]:
        h = {
            "X-Trino-User": self.user,
            "X-Trino-Source": TRINO_SOURCE,
            "X-Trino-Client-Tags": f"{TRINO_SOURCE},{self.tenant}",
            "X-Trino-Time-Zone": "UTC",
            "Content-Type": "text/plain; charset=utf-8",
        }
        if self.catalog:
            h["X-Trino-Catalog"] = self.catalog
        if self.schema:
            h["X-Trino-Schema"] = self.schema
        if self.session:
            h["X-Trino-Session"] = ",".join(f"{k}={v}" for k, v in self.session.items())
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def close(self) -> None:
        self._http.close()

    def _rebase(self, uri: str) -> str:
        """Point nextUri at the host we dialled (Trino behind a router/LB advertises its own address)."""
        u, b = urlsplit(uri), urlsplit(self.base)
        return urlunsplit((b.scheme, b.netloc, u.path, u.query, ""))

    def _send(self, method: str, url: str, content: str | None = None) -> httpx.Response:
        delay = 0.05
        for attempt in range(6):
            try:
                resp = self._http.request(method, url, content=content, headers=self.headers())
            except httpx.TransportError as exc:
                if attempt == 5:
                    raise TrinoQueryError(f"Trino transport error: {exc}") from exc
            else:
                if resp.status_code not in _RETRY_STATUS and resp.status_code != 429:
                    return resp
                if attempt == 5:
                    return resp
            time.sleep(delay)
            delay = min(delay * 2, 1.0)
        raise TrinoQueryError("unreachable")  # pragma: no cover

    def execute(self, sql: str, max_rows: int | None = None) -> TrinoResult:
        stmt = sql.strip().rstrip(";").strip()
        deadline = time.monotonic() + self.timeout
        resp = self._send("POST", f"{self.base}/v1/statement", stmt)
        result = TrinoResult()
        next_uri: str | None = None
        try:
            while True:
                if resp.status_code != 200:
                    raise TrinoQueryError(
                        f"Trino HTTP {resp.status_code}: {resp.text[:300]}", query_id=result.query_id
                    )
                payload = resp.json()
                result.query_id = payload.get("id", result.query_id)
                result.pages += 1
                if payload.get("error"):
                    err = payload["error"]
                    raise TrinoQueryError(
                        err.get("message", "Trino query failed"),
                        query_id=result.query_id,
                        error_name=err.get("errorName"),
                    )
                if payload.get("columns") and not result.columns:
                    cols = payload["columns"]
                    result.columns = [c["name"] for c in cols]
                    result.types = [c["type"] for c in cols]
                next_uri = payload.get("nextUri")
                if payload.get("data"):
                    result.rows.extend(payload["data"])
                    if max_rows is not None and len(result.rows) > max_rows:
                        result.rows = result.rows[:max_rows]
                        break
                if not next_uri:
                    break
                if time.monotonic() > deadline:
                    raise TrinoQueryError(f"Trino query exceeded {self.timeout}s", query_id=result.query_id)
                next_uri = self._rebase(next_uri)
                resp = self._send("GET", next_uri)
        except BaseException:
            if next_uri:
                self._cancel(next_uri)
            raise
        else:
            if max_rows is not None and next_uri:
                self._cancel(self._rebase(next_uri))
        return result

    def _cancel(self, uri: str) -> None:
        try:
            self._http.delete(self._rebase(uri), headers=self.headers())
        except httpx.HTTPError as exc:  # best effort
            logger.debug("Trino cancel failed: %s", exc)


class StarburstSource(Source):
    """Starburst / Trino connectivity over the Trino HTTP protocol.

    On connect() it builds a TrinoHttpClient, verifies it with SELECT 1, and installs an
    executor on the DuckDBEngine so federated plans run on Trino (see _install_executor).
    """

    name = "starburst"

    def __init__(self, duckdb_engine):
        from starkey.engine.duckdb_engine import DuckDBEngine

        self._engine: DuckDBEngine = duckdb_engine
        self._catalog_name = "starburst"
        self._client: TrinoHttpClient | None = None
        self._jwt: str | None = None

    # ── lifecycle ────────────────────────────────────────────────────────

    def _build_client(self, token: str | None) -> TrinoHttpClient:
        auth_token = token if settings.starburst_auth_mode == "jwt" else None
        return TrinoHttpClient(
            host=settings.starburst_host,
            port=settings.starburst_port,
            tls=settings.starburst_tls_enabled,
            ca_cert=settings.starburst_tls_cert_path,
            user=os.environ.get("STARKEY_STARBURST_USER", "") or "starkey",
            tenant=settings.tenant_id,
            catalog=settings.starburst_catalog,
            schema=settings.starburst_schema,
            token=auth_token,
            session=_parse_session(os.environ.get("STARKEY_STARBURST_SESSION", "")),
            timeout=float(settings.starburst_query_timeout),
        )

    async def connect(self) -> None:
        self._jwt = self._read_jwt()
        self._client = self._build_client(self._jwt)
        probe = self._client.execute("SELECT 1")  # raises if unreachable / unauthorised
        logger.info("Trino reachable at %s (query %s)", self._client.base, probe.query_id)
        self._install_executor()

    async def disconnect(self) -> None:
        self._uninstall_executor()
        if self._client:
            self._client.close()
            self._client = None

    async def health_check(self) -> dict[str, Any]:
        if self._client is None:
            return {"healthy": False, "latency_ms": None, "error": "catalog not attached"}
        try:
            start = time.monotonic()
            self._client.execute("SELECT 1")
            return {"healthy": True, "latency_ms": round((time.monotonic() - start) * 1000, 2), "error": None}
        except Exception as exc:
            return {"healthy": False, "latency_ms": None, "error": str(exc)}

    async def list_tables(self) -> list[str]:
        if self._client is None:
            return []
        try:
            cat, sch = settings.starburst_catalog, settings.starburst_schema.replace("'", "''")
            res = self._client.execute(
                f"SELECT table_catalog, table_schema, table_name FROM {cat}.information_schema.tables "
                f"WHERE table_schema = '{sch}'"
            )
            return [f"{r[0]}.{r[1]}.{r[2]}" for r in res.rows]
        except Exception as exc:
            logger.error("Failed to list tables: %s", exc)
            return []

    def refresh_jwt(self, new_token: str) -> None:
        """Called by JWTManager on token refresh. Swaps the bearer on the live client (no re-attach)."""
        self._jwt = new_token
        if self._client is not None and settings.starburst_auth_mode == "jwt":
            self._client.token = new_token

    def run(self, sql: str, max_rows: int | None = None) -> TrinoResult:
        if self._client is None:
            raise TrinoQueryError("Starburst source is not connected")
        return self._client.execute(sql, max_rows=max_rows)

    def _read_jwt(self) -> str | None:
        path = Path(settings.starburst_jwt_token_path)
        if path.exists():
            return path.read_text().strip()
        logger.warning("JWT token file not found: %s", path)
        return None

    # ── DuckDBEngine integration ─────────────────────────────────────────
    # api/query.py sends every plan through DuckDBEngine.execute(..., engine_label=plan.engine.value).
    # Plans labelled 'trino_federated' are diverted to Trino here so no shared file has to change.

    def _install_executor(self) -> None:
        engine = self._engine
        if getattr(engine, "_starburst_orig_execute", None) is not None:
            return
        orig = engine.execute
        engine._starburst_orig_execute = orig
        source = self

        def execute(sql, params=None, *, engine_label="duckdb", **kw):
            if engine_label != "trino_federated" or source._client is None:
                return orig(sql, params, engine_label=engine_label, **kw)
            from starkey.engine.query_router import ENGINE_HINT_RE
            from starkey.governance.audit import audit_query
            from starkey.governance.metrics import QUERIES_TOTAL, QUERY_DURATION

            clean = ENGINE_HINT_RE.sub("", sql).strip()
            start = time.monotonic()
            with audit_query(
                clean,
                engine_label,
                tables_accessed=kw.get("tables_accessed"),
                engine_routed_reason=kw.get("engine_routed_reason"),
            ):
                try:
                    res = source.run(clean)
                except Exception:
                    QUERIES_TOTAL.labels(engine=engine_label, status="error", tenant=settings.tenant_id).inc()
                    raise
                QUERY_DURATION.labels(engine=engine_label, tenant=settings.tenant_id).observe(
                    time.monotonic() - start
                )
                QUERIES_TOTAL.labels(engine=engine_label, status="success", tenant=settings.tenant_id).inc()
                return res

        engine.execute = execute

    def _uninstall_executor(self) -> None:
        orig = getattr(self._engine, "_starburst_orig_execute", None)
        if orig is not None:
            self._engine.execute = orig
            self._engine._starburst_orig_execute = None

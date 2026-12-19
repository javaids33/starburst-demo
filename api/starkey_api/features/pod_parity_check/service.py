"""Pod vs Trino parity check.

For one pod table: Trino answers count(*) and sum/min/max of every numeric column FOR VERSION AS OF the pod's
served snapshot (with the pod's row_filter); the pod answers the same aggregates on its POST /query endpoint.
Logic adapted (copied, not imported) from sidecar/examples/iceberg-sidecar/scripts/validate.py.
An unreachable pod or a failed query yields an error row (ok=false), never an exception.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from starkey_api.core.sqlsafe import qualified, quote_ident, sql_literal, validate_ident
from starkey_api.core.tags import starkey_tags

log = logging.getLogger("starkey.pod_parity_check")

FEATURE_ID = "pod_parity_check"
SOURCE = f"starkey-{FEATURE_ID}"
CATALOG = "iceberg"
POD_TIMEOUT_S = 20.0
TRINO_TIMEOUT_S = 120.0
RUN_COLUMNS = "id, pod_id, table_name, snapshot_id, ok, diffs, error, ran_at"

_NUMERIC_RE = re.compile(r"^(tinyint|smallint|integer|bigint|real|double|decimal)\b", re.I)
_AGGS = ("sum", "min", "max")


class ParityError(Exception):
    """Raised for unknown pod / table (maps to 404); runtime failures are stored as error rows instead."""


def is_numeric_type(data_type: str) -> bool:
    return bool(_NUMERIC_RE.match(data_type.strip()))


def build_aggregate_sql(source: str, columns: list[str], where: str | None = None) -> str:
    """SELECT count(*), then sum/min/max per column. `source` is the already-quoted relation (+ version clause)."""
    parts = ["count(*)"]
    for c in columns:
        q = quote_ident(c)
        parts += [f"{fn}({q})" for fn in _AGGS]
    sql = f"SELECT {', '.join(parts)} FROM {source}"
    if where:
        sql += f" WHERE {where}"
    return sql


def metric_names(columns: list[str]) -> list[tuple[str, str | None]]:
    out: list[tuple[str, str | None]] = [("count", None)]
    for c in columns:
        out += [(fn, c) for fn in _AGGS]
    return out


def _num(v: Any) -> float | None:
    if v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def values_equal(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    fa, fb = _num(a), _num(b)
    if fa is None or fb is None:
        return str(a) == str(b)
    return math.isclose(fa, fb, rel_tol=1e-9, abs_tol=1e-9)


def compare_rows(columns: list[str], trino_row: list[Any], pod_row: list[Any]) -> list[dict[str, Any]]:
    """Diff list [{metric, column, trino, pod}] for every aggregate that differs."""
    diffs: list[dict[str, Any]] = []
    names = metric_names(columns)
    if len(trino_row) != len(names) or len(pod_row) != len(names):
        return [{"metric": "shape", "column": None, "trino": len(trino_row), "pod": len(pod_row)}]
    for (metric, col), t, p in zip(names, trino_row, pod_row, strict=True):
        if not values_equal(t, p):
            diffs.append({"metric": metric, "column": col, "trino": _jsonable(t), "pod": _jsonable(p)})
    return diffs


def _jsonable(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    return str(v)


def _match(t: dict[str, Any], table: str) -> bool:
    return table in (str(t["table"]), f"{t['schema']}.{t['table']}", str(t.get("alias") or "\0"))


class PodParityService:
    def __init__(
        self,
        ctx: Any,
        http: httpx.AsyncClient | None = None,
        now: Callable[[], datetime] | None = None,
    ):
        self.ctx = ctx
        self._http = http
        self._now = now or (lambda: datetime.now(UTC))

    # ---------------------------------------------------------------- helpers
    async def _trino_rows(self, sql: str) -> tuple[list[str], list[list[Any]]]:
        if self.ctx.trino is None:
            raise RuntimeError("trino client unavailable")
        res = await self.ctx.trino.execute(
            sql, source=SOURCE, client_tags=starkey_tags(FEATURE_ID), timeout_s=TRINO_TIMEOUT_S
        )
        if res.error is not None:
            raise RuntimeError(f"trino: {res.error.message}")
        return [c.name for c in res.columns], [list(r) for r in res.rows]

    async def _pod_query(self, endpoint: str, sql: str) -> tuple[list[str], list[list[Any]]]:
        url = endpoint.rstrip("/") + "/query"
        if self._http is not None:
            resp = await self._http.post(url, json={"sql": sql})
        else:
            async with httpx.AsyncClient(timeout=POD_TIMEOUT_S) as client:
                resp = await client.post(url, json={"sql": sql})
        if resp.status_code != 200:
            raise RuntimeError(f"pod /query returned HTTP {resp.status_code}: {resp.text[:200]}")
        body = resp.json()
        return list(body.get("columns") or []), [list(r) for r in body.get("rows") or []]

    async def _row_filter(self, pod_id: str, schema: str, table: str) -> str | None:
        row = await self.ctx.db.fetchrow(
            "SELECT row_filter FROM pod_registry_tables "
            "WHERE pod_id = %s::uuid AND schema_name = %s AND table_name = %s",
            pod_id, schema, table,
        )
        flt = row["row_filter"] if row else None
        return str(flt).strip() if flt and str(flt).strip() else None

    async def _find(self, pod_id: str, table: str) -> dict[str, Any]:
        registry = self.ctx.registry.get("service", "pod_registry")
        if registry is None:
            raise ParityError("pod_registry unavailable")
        tables = [t for t in await registry.list_tables() if str(t["pod_id"]) == pod_id]
        if not tables:
            raise ParityError(f"unknown pod {pod_id}")
        for t in tables:
            if _match(t, table):
                return t
        raise ParityError(f"pod {pod_id} does not serve table {table}")

    # ---------------------------------------------------------------- check
    async def _compare(self, t: dict[str, Any], pod_id: str) -> tuple[int | None, list[dict[str, Any]]]:
        schema, table = str(t["schema"]), str(t["table"])
        validate_ident(schema)
        validate_ident(table)
        snap = t.get("served_snapshot_id")
        if snap is None:
            raise RuntimeError("pod has not reported a served snapshot yet")
        snap = int(snap)
        if not t.get("endpoint"):
            raise RuntimeError("pod has no endpoint registered")
        pod_name = str(t.get("alias") or table)
        validate_ident(pod_name)

        _, cols = await self._trino_rows(
            f'SELECT column_name, data_type FROM "{CATALOG}".information_schema.columns '
            f"WHERE table_schema = {sql_literal(schema)} AND table_name = {sql_literal(table)} "
            "ORDER BY ordinal_position"
        )
        if not cols:
            raise RuntimeError(f"table {CATALOG}.{schema}.{table} not found in Trino")
        numeric = [str(c[0]) for c in cols if is_numeric_type(str(c[1]))]
        # columns the pod does not expose (denied by policy) are not comparable
        pod_cols, _ = await self._pod_query(str(t["endpoint"]), f"SELECT * FROM {quote_ident(pod_name)} LIMIT 0")
        if pod_cols:
            have = {c.lower() for c in pod_cols}
            numeric = [c for c in numeric if c.lower() in have]
        numeric = [c for c in numeric if _safe(c)]

        flt = await self._row_filter(pod_id, schema, table)
        trino_src = f"{qualified(CATALOG, schema, table)} FOR VERSION AS OF {snap}"
        _, trows = await self._trino_rows(build_aggregate_sql(trino_src, numeric, flt))
        _, prows = await self._pod_query(str(t["endpoint"]), build_aggregate_sql(quote_ident(pod_name), numeric))
        if not trows or not prows:
            raise RuntimeError("an aggregate query returned no rows")
        return snap, compare_rows(numeric, trows[0], prows[0])

    async def run(self, pod_id: str, table: str) -> dict[str, Any]:
        """Check one pod table and store the result. Raises ParityError only for unknown pod/table."""
        t = await self._find(pod_id, table)
        label = f"{t['schema']}.{t['table']}"
        snap: int | None = int(t["served_snapshot_id"]) if t.get("served_snapshot_id") is not None else None
        diffs: list[dict[str, Any]] = []
        error: str | None = None
        try:
            snap, diffs = await self._compare(t, pod_id)
        except Exception as e:  # unreachable pod, bad SQL, ...: an error row, never a 500
            log.warning("parity check %s/%s failed: %s", pod_id, label, e)
            error = f"{type(e).__name__}: {e}" if not str(e) else str(e)
        ok = error is None and not diffs
        ran_at = self._now()
        row_id = await self.ctx.db.fetchval(
            "INSERT INTO pod_parity_check_runs (pod_id, table_name, snapshot_id, ok, diffs, error, ran_at) "
            "VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s) RETURNING id",
            pod_id, label, snap, ok, json.dumps(diffs), error, ran_at,
        )
        return {"id": row_id, "pod_id": pod_id, "table": label, "snapshot_id": snap, "ok": ok,
                "diffs": diffs, "error": error, "ran_at": ran_at}

    async def run_all(self) -> dict[str, int]:
        registry = self.ctx.registry.get("service", "pod_registry")
        if registry is None:
            return {"checked": 0, "failed": 0}
        checked = failed = 0
        for t in await registry.list_tables():
            try:
                res = await self.run(str(t["pod_id"]), f"{t['schema']}.{t['table']}")
            except ParityError:
                continue
            checked += 1
            failed += 0 if res["ok"] else 1
        return {"checked": checked, "failed": failed}

    async def runs(self, pod_id: str | None = None, table: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        where, args = [], []
        if pod_id:
            where.append("pod_id = %s")
            args.append(pod_id)
        if table:
            where.append("table_name = %s")
            args.append(table)
        args.append(limit)
        clause = f"WHERE {' AND '.join(where)} " if where else ""
        rows = await self.ctx.db.fetch(
            f"SELECT {RUN_COLUMNS} FROM pod_parity_check_runs {clause}ORDER BY ran_at DESC, id DESC LIMIT %s", *args
        )
        out = []
        for r in rows:
            d = dict(r)
            d["table"] = d.pop("table_name")
            if isinstance(d.get("diffs"), str):
                d["diffs"] = json.loads(d["diffs"])
            out.append(d)
        return out


def _safe(name: str) -> bool:
    try:
        validate_ident(name)
        return True
    except ValueError:
        return False

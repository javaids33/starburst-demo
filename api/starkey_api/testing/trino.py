"""FakeTrino: same interface as TrinoClient, scripted by regex."""

from __future__ import annotations

import re
import uuid
from typing import Any

from starkey_api.core.trino import Column, QueryResult, TrinoError, TrinoQueryError


def _cols(columns: list[Any] | None) -> list[Column]:
    out = []
    for c in columns or []:
        if isinstance(c, Column):
            out.append(c)
        elif isinstance(c, str):
            out.append(Column(c, "varchar"))
        else:
            out.append(Column(c[0], c[1]))
    return out


class FakeTrino:
    def __init__(self) -> None:
        self._rules: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.cancelled: list[str] = []
        self._cursors: dict[str, dict[str, Any]] = {}

    def when(self, pattern: str, columns: list[Any] | None = None, rows: list[list[Any]] | None = None,
             error: TrinoError | str | None = None, **extra: Any) -> FakeTrino:
        """Script a response. Later rules win. extra: update_type, set_session, reset_session, query_id."""
        if isinstance(error, str):
            error = TrinoError(error, "GENERIC_USER_ERROR", "USER_ERROR")
        self._rules.append({"re": re.compile(pattern, re.I | re.S), "columns": _cols(columns),
                            "rows": rows or [], "error": error, **extra})
        return self

    def _record(self, sql: str, user: str | None, source: str | None, client_tags: Any, session: Any,
                **kw: Any) -> None:
        self.calls.append({"sql": sql, "user": user, "source": source, "tags": client_tags,
                           "session": session, **kw})

    def _match(self, sql: str) -> QueryResult:
        qid = f"fake_{uuid.uuid4().hex[:12]}"
        for rule in reversed(self._rules):
            if rule["re"].search(sql):
                return QueryResult(
                    query_id=rule.get("query_id") or qid,
                    state="FAILED" if rule["error"] else "FINISHED",
                    columns=list(rule["columns"]), rows=[list(r) for r in rule["rows"]],
                    error=rule["error"], update_type=rule.get("update_type"),
                    set_session=dict(rule.get("set_session") or {}),
                    reset_session=list(rule.get("reset_session") or []),
                    stats={"elapsed_ms": 1},
                )
        return QueryResult(query_id=qid, state="FINISHED", stats={"elapsed_ms": 1})

    async def execute(self, sql: str, *, user: str | None = None, source: str = "starkey",
                      catalog: str | None = None, schema: str | None = None,
                      client_tags: list[str] | None = None, session: dict[str, Any] | None = None,
                      max_rows: int | None = None, timeout_s: float | None = None) -> QueryResult:
        self._record(sql, user, source, client_tags, session, catalog=catalog, schema=schema)
        res = self._match(sql)
        if max_rows is not None:
            res.rows = res.rows[:max_rows]
        res.stats["rows"] = len(res.rows)
        return res

    async def execute_checked(self, sql: str, **kw: Any) -> QueryResult:
        res = await self.execute(sql, **kw)
        if res.error:
            raise TrinoQueryError(res.error, res)
        return res

    async def start(self, sql: str, *, user: str | None = None, source: str = "starkey",
                    catalog: str | None = None, schema: str | None = None,
                    client_tags: list[str] | None = None, session: dict[str, Any] | None = None,
                    max_rows: int = 1000) -> QueryResult:
        self._record(sql, user, source, client_tags, session, catalog=catalog, schema=schema)
        res = self._match(sql)
        return self._paginate(res, max_rows)

    def _paginate(self, res: QueryResult, max_rows: int) -> QueryResult:
        rest = res.rows[max_rows:]
        res.rows = res.rows[:max_rows]
        res.stats["rows"] = len(res.rows)
        if rest and res.query_id:
            token = uuid.uuid4().hex
            self._cursors[res.query_id] = {"token": token, "rows": rest, "proto": res}
            res.next_token = token
            res.state = "RUNNING"
        return res

    async def fetch_page(self, query_id: str, token: str, max_rows: int = 1000, **_: Any) -> QueryResult:
        cur = self._cursors.get(query_id)
        if not cur or cur["token"] != token:
            return QueryResult(query_id=query_id, state="FAILED",
                               error=TrinoError("unknown or expired token", "STARKEY_BAD_TOKEN", "USER_ERROR"))
        proto: QueryResult = cur["proto"]
        res = QueryResult(query_id=query_id, state="FINISHED", columns=list(proto.columns), rows=cur["rows"],
                          stats={"elapsed_ms": 1})
        del self._cursors[query_id]
        return self._paginate(res, max_rows)

    async def cancel(self, query_id: str) -> bool:
        self.cancelled.append(query_id)
        self._cursors.pop(query_id, None)
        return True

    async def get_query_info(self, query_id: str, user: str | None = None) -> dict[str, Any] | None:
        return {"query_id": query_id, "state": "FINISHED", "query": None, "stats": {}}

    async def rest_get(self, path: str, user: str | None = None) -> Any:
        if path.startswith("/v1/info"):
            return {"nodeVersion": {"version": "484"}, "environment": "starkey_dev", "starting": False}
        return {}

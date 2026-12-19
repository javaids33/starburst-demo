"""sql_lint service: validate, dry-run and warn for a batch of statements through Trino.

Nothing is scanned or written: EXPLAIN plans only. CTAS is inspected through its SELECT body so that the
memory connector does not create the target table during EXPLAIN (IO).
"""

from __future__ import annotations

import asyncio
from typing import Any

from console_api.core.context import Ctx
from console_api.core.tags import console_tags, source_for

from .analyze import Finding, analyze, parse_explain_io, strip_statement

FEATURE_ID = "sql_lint"
EXPLAIN_TIMEOUT_S = 30.0
VALIDATE_PREFIX = "EXPLAIN (TYPE VALIDATE) "


def _diag(idx: int, f: Finding) -> dict[str, Any]:
    return {"idx": idx, "severity": f.severity, "message": f.message, "line": f.line, "col": f.col}


class SqlLintService:
    def __init__(self, ctx: Ctx) -> None:
        self._ctx = ctx

    def _user(self, user: str | None) -> str:
        return user or self._ctx.settings.trino_user

    async def _explain(self, sql: str, *, user: str, catalog: str | None, schema: str | None) -> Any:
        return await self._ctx.trino.execute(
            sql,
            user=user,
            source=source_for(FEATURE_ID),
            catalog=catalog,
            schema=schema,
            client_tags=console_tags(FEATURE_ID),
            timeout_s=EXPLAIN_TIMEOUT_S,
        )

    async def _one(
        self, idx: int, sql: str, *, user: str, catalog: str | None, schema: str | None
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        text = strip_statement(sql)
        diags: list[dict[str, Any]] = []
        entry: dict[str, Any] = {"idx": idx, "reads": [], "writes": None}

        res = await self._explain(f"{VALIDATE_PREFIX}{text}", user=user, catalog=catalog, schema=schema)
        if res.error is not None:
            err = res.error
            line, col = err.line or 1, err.column or 1
            if line == 1:  # Trino counts columns from the EXPLAIN prefix on line 1; report the statement's own column
                col = max(1, col - len(VALIDATE_PREFIX))
            diags.append(_diag(idx, Finding("error", err.message, line, col)))
            return diags, entry

        analysis = analyze(sql, catalog, schema)
        diags.extend(_diag(idx, f) for f in analysis.warnings)
        entry["writes"] = analysis.write_target

        io_sql = analysis.body_sql or text
        io_res = await self._explain(
            f"EXPLAIN (TYPE IO, FORMAT JSON) {io_sql}", user=user, catalog=catalog, schema=schema
        )
        if io_res.error is None and io_res.rows:
            try:
                reads, out_table = parse_explain_io(str(io_res.rows[0][0]))
            except (ValueError, TypeError, AttributeError):
                reads, out_table = [], None
            entry["reads"] = reads
            if out_table:
                entry["writes"] = out_table
        return diags, entry

    async def check(
        self, statements: list[str], catalog: str | None = None, schema: str | None = None, user: str | None = None
    ) -> dict[str, Any]:
        """Validate each non-blank statement. Returns {diagnostics: [...], io: [...]}; idx is the statement index."""
        who = self._user(user)
        jobs = [
            self._one(i, s, user=who, catalog=catalog, schema=schema)
            for i, s in enumerate(statements)
            if strip_statement(s).strip()
        ]
        results = await asyncio.gather(*jobs)
        diagnostics: list[dict[str, Any]] = []
        io: list[dict[str, Any]] = []
        for diags, entry in results:
            diagnostics.extend(diags)
            io.append(entry)
        diagnostics.sort(key=lambda d: (d["idx"], d["line"], d["col"]))
        io.sort(key=lambda e: e["idx"])
        return {"diagnostics": diagnostics, "io": io}

    async def io(
        self, sql: str, catalog: str | None = None, schema: str | None = None, user: str | None = None
    ) -> dict[str, Any]:
        """Reads and writes for one statement (no validation diagnostics)."""
        result = await self.check([sql], catalog=catalog, schema=schema, user=user)
        entry = result["io"][0] if result["io"] else {"reads": [], "writes": None}
        return {"reads": entry["reads"], "writes": entry["writes"]}

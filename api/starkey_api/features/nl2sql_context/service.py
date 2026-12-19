"""Registry service 'nl2sql_context': prompt(question, catalog, schema, budget_tokens)."""

from __future__ import annotations

import json
from typing import Any

from .builder import build_context


def _jsonb(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) else v


class Nl2SqlContextService:
    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx

    async def prompt(
        self, question: str, catalog: str | None = None, schema: str | None = None, budget_tokens: int = 6000
    ) -> dict[str, Any]:
        db = self.ctx.db
        where, args = "", []
        if catalog:
            where = " WHERE split_part(fqn, '.', 1) = %s"
            args.append(catalog.lower())
            if schema:
                where += " AND split_part(fqn, '.', 2) = %s"
                args.append(schema.lower())
        rows = await db.fetch(
            "SELECT fqn, comment, columns, popularity, sample_rows FROM nl2sql_context_tables" + where, *args
        )
        for r in rows:
            r["columns"] = _jsonb(r.get("columns")) or []
            r["sample_rows"] = _jsonb(r.get("sample_rows"))
        joins = await db.fetch("SELECT a, b, count FROM nl2sql_context_joins")
        context, tables = build_context(rows, joins, question, budget_tokens)
        return {"context": context, "tables": tables}

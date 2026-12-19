"""The ask flow: context -> llm -> extract SQL -> guard -> EXPLAIN (TYPE VALIDATE) -> repair (<= 2).

Generated SQL is never executed."""

from __future__ import annotations

import time
import uuid
from typing import Any

from console_api.core.trino import TrinoError

from .guard import GuardResult, extract_sql, guard

MAX_REPAIRS = 2
SOURCE = "console-nl2sql_assistant"
HISTORY_TURNS = 3

SYSTEM_RULES = """You are a SQL assistant for Trino. Translate the user's question into ONE Trino SQL query.
Rules:
- Reply with a short explanation followed by exactly one fenced ```sql block containing a single statement.
- Only SELECT / WITH / SHOW / DESCRIBE / EXPLAIN statements. Never write DDL or DML.
- Trino dialect: use fully qualified catalog.schema.table names, double quotes for identifiers (never backticks),
  single quotes for strings, DATE '2024-01-01' literals, date_trunc('month', x), date_diff('day', a, b),
  LIMIT n (no TOP), CAST(x AS type), || for concatenation, approx_distinct for large distinct counts.
- Use only tables and columns that appear in the schema context below. Do not invent columns.
- Add a LIMIT to exploratory queries unless the question asks for everything.
"""


def build_system(context: str, catalog: str | None, schema: str | None) -> str:
    out = SYSTEM_RULES
    if catalog or schema:
        out += f"\nDefault catalog: {catalog or '(none)'}; default schema: {schema or '(none)'}.\n"
    out += "\nSchema context:\n" + (context.strip() or "(no schema context available)")
    return out


def _repair_message(err: str) -> str:
    return (
        f"That SQL failed validation with this error:\n{err}\n\n"
        "Fix the query and reply with a short explanation and one corrected ```sql block."
    )


async def _validate(ctx: Any, g: GuardResult, user: str, catalog: str | None, schema: str | None) -> TrinoError | None:
    res = await ctx.trino.execute(
        f"EXPLAIN (TYPE VALIDATE) {g.validate_sql}",
        user=user,
        source=SOURCE,
        catalog=catalog,
        schema=schema,
        timeout_s=30,
    )
    return res.error


async def _conversation_messages(ctx: Any, user: str, conversation_id: str | None) -> list[dict[str, str]]:
    if not conversation_id:
        return []
    rows = await ctx.db.fetch(
        "SELECT question, sql FROM nl2sql_assistant_history WHERE user_name = %s AND conversation_id = %s "
        "AND sql IS NOT NULL AND validated ORDER BY created_at DESC LIMIT %s",
        user,
        conversation_id,
        HISTORY_TURNS,
    )
    msgs: list[dict[str, str]] = []
    for r in reversed(rows):
        msgs.append({"role": "user", "content": r["question"]})
        msgs.append({"role": "assistant", "content": f"```sql\n{r['sql']}\n```"})
    return msgs


async def ask(
    ctx: Any,
    llm: Any,
    nl_ctx: Any,
    *,
    user: str,
    question: str,
    catalog: str | None = None,
    schema: str | None = None,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Raises LLMUnavailable / RateLimited from the llm service; returns the response dict (also stored in history)."""
    started = time.monotonic()
    context, tables = "", []
    if nl_ctx is not None:
        try:
            c = await nl_ctx.prompt(question, catalog, schema)
            context, tables = c.get("context", ""), list(c.get("tables", []))
        except Exception:  # context is best effort; the model can still answer from the question
            ctx.log.warning("nl2sql_context.prompt failed", exc_info=True)
    system = build_system(context, catalog, schema)
    messages = await _conversation_messages(ctx, user, conversation_id)
    messages.append({"role": "user", "content": question})

    sql, explanation, validated, attempts, tokens, provider = "", "", False, 0, 0, None
    error: str | None = None
    rejected = False
    for attempt in range(MAX_REPAIRS + 1):
        res = await llm.complete(system, messages, 1024, False, user=user)
        attempts += 1
        tokens += int(res.get("input_tokens", 0)) + int(res.get("output_tokens", 0))
        provider = res.get("provider") or provider
        text = res.get("text", "")
        sql, expl = extract_sql(text)
        explanation = expl or explanation
        g = guard(sql)
        if not g.ok:
            error, rejected = g.reason, True
            break  # unsafe or unusable SQL is never sent to Trino and not repaired
        verr = await _validate(ctx, g, user, catalog, schema)
        if verr is None:
            validated, error = True, None
            break
        error = verr.message
        if attempt < MAX_REPAIRS:
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": _repair_message(error)})

    if provider is None:
        st = await llm.status()
        provider = st.get("provider")
    out: dict[str, Any] = {
        "id": uuid.uuid4().hex,
        "sql": sql,
        "explanation": explanation,
        "validated": validated,
        "attempts": attempts,
        "tables": tables,
        "provider": provider,
        "latency_ms": int((time.monotonic() - started) * 1000),
        "conversation_id": conversation_id,
        "error": error,
        "rejected": rejected,
    }
    await ctx.db.execute(
        "INSERT INTO nl2sql_assistant_history "
        "(id, user_name, conversation_id, question, sql, validated, provider, latency_ms, tokens) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        out["id"], user, conversation_id, question, sql or None, validated, provider, out["latency_ms"], tokens,
    )
    return out

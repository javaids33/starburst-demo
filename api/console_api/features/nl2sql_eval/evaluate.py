"""Scoring engine: ask the assistant per case, run gold and generated SQL read-only, compare result sets.

Generated SQL is executed here (the assistant never executes it). Only one SELECT/WITH statement runs,
wrapped with LIMIT 1000 and source `console-nl2sql_eval`. Results are compared order-insensitively with a
float tolerance of 1e-6.
"""

from __future__ import annotations

import logging
import math
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from console_api.core import runs
from console_api.core.trino import Column, QueryResult

log = logging.getLogger("console.nl2sql_eval")

SOURCE = "console-nl2sql_eval"
ROW_LIMIT = 1000
FLOAT_TOL = 1e-6
TIMEOUT_S = 60.0
TARGET_TYPE = "nl2sql_eval"

# Asker: (ctx, question, catalog, schema, user) -> {sql, validated, provider, latency_ms, ...}
Asker = Callable[[Any, str, str | None, str | None, str], Awaitable[dict[str, Any]]]

_NUMERIC_TYPE = re.compile(r"^\s*(tinyint|smallint|integer|int|bigint|real|double|decimal)\b", re.I)
_NUMERIC_STR = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


# ---------------------------------------------------------------- read-only execution


def read_only_check(sql: str | None) -> tuple[str, str | None]:
    """-> (normalized statement, rejection reason or None). Only one SELECT / WITH / set-operation runs."""
    text = (sql or "").strip().rstrip(";").strip()
    if not text:
        return "", "no SQL was generated"
    try:
        stmts = [s for s in sqlglot.parse(text, dialect="trino") if s is not None]
    except SqlglotError as e:
        return text, f"SQL could not be parsed: {str(e)[:200]}"
    if len(stmts) != 1:
        return text, f"exactly one statement is executed, found {len(stmts)}"
    if not isinstance(stmts[0], (exp.Select, exp.SetOperation, exp.Subquery)):
        return text, f"only SELECT / WITH queries are executed, found {type(stmts[0]).__name__.upper()}"
    return text, None


def wrap_limited(text: str) -> str:
    return f"SELECT * FROM (\n{text}\n) AS nl2sql_eval_q LIMIT {ROW_LIMIT}"


async def run_read_only(
    ctx: Any, sql: str | None, *, user: str, catalog: str | None, schema: str | None
) -> tuple[QueryResult | None, str | None]:
    """-> (result, error). Errors are data, never raised: a failing case is scored, not fatal."""
    text, reason = read_only_check(sql)
    if reason:
        return None, reason
    try:
        res = await ctx.trino.execute(
            wrap_limited(text), user=user, source=SOURCE, catalog=catalog or None, schema=schema or None,
            max_rows=ROW_LIMIT, timeout_s=TIMEOUT_S,
        )
    except Exception as e:  # transport failures count as a failed case
        return None, f"trino: {str(e)[:300]}"
    if res.error is not None:
        return None, res.error.message
    return res, None


# ---------------------------------------------------------------- comparison


def _is_numeric_type(t: str | None) -> bool:
    return bool(t and _NUMERIC_TYPE.match(t))


def _as_number(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        return float(v)
    if isinstance(v, str) and _NUMERIC_STR.match(v.strip()):
        return float(v.strip())
    return None


def values_equal(a: Any, b: Any, numeric: bool) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if numeric or (isinstance(a, (int, float)) and isinstance(b, (int, float))):
        na, nb = _as_number(a), _as_number(b)
        if na is not None and nb is not None:
            return math.isclose(na, nb, rel_tol=FLOAT_TOL, abs_tol=FLOAT_TOL)
    return a == b


def _rows_equal(r1: Sequence[Any], r2: Sequence[Any], numeric: Sequence[bool]) -> bool:
    if len(r1) != len(r2):
        return False
    return all(values_equal(a, b, numeric[i]) for i, (a, b) in enumerate(zip(r1, r2, strict=True)))


def results_match(
    gold_cols: Sequence[Column], gold_rows: Sequence[Sequence[Any]],
    gen_cols: Sequence[Column], gen_rows: Sequence[Sequence[Any]],
) -> bool:
    """Order-insensitive multiset comparison. Column names are ignored (aliases differ); column count and
    row count must match. Floats and decimals compare with tolerance 1e-6."""
    if len(gold_cols) != len(gen_cols) or len(gold_rows) != len(gen_rows):
        return False
    numeric = [_is_numeric_type(g.type) or _is_numeric_type(n.type) for g, n in zip(gold_cols, gen_cols, strict=False)]
    remaining = [list(r) for r in gen_rows]
    for row in gold_rows:
        for j, cand in enumerate(remaining):
            if _rows_equal(row, cand, numeric):
                del remaining[j]
                break
        else:
            return False
    return True


# ---------------------------------------------------------------- scoring


async def assistant_asker(
    ctx: Any, question: str, catalog: str | None, schema: str | None, user: str
) -> dict[str, Any]:
    """Default asker: the real nl2sql_assistant flow (llm_gateway + nl2sql_context), resolved lazily."""
    from console_api.features.nl2sql_assistant.assistant import ask

    llm = ctx.registry.service("llm")
    if llm is None:
        raise RuntimeError("llm_gateway is not available; set CONSOLE_LLM_PROVIDER")
    return await ask(
        ctx, llm, ctx.registry.service("nl2sql_context"),
        user=user, question=question, catalog=catalog, schema=schema, conversation_id=None,
    )


async def _gold(ctx: Any, case: dict[str, Any], run_as: str) -> tuple[QueryResult | None, str | None]:
    return await run_read_only(ctx, case["gold_sql"], user=run_as, catalog=case["catalog"], schema=case["schema"])


async def score_case(ctx: Any, case: dict[str, Any], asker: Asker, run_as: str) -> dict[str, Any]:
    started = time.monotonic()
    out: dict[str, Any] = {"case_id": case["id"], "generated_sql": None, "validated": False,
                           "match": False, "error": None, "latency_ms": None, "provider": None}
    try:
        ans = await asker(ctx, case["question"], case["catalog"], case["schema"], run_as)
    except Exception as e:  # an assistant failure is a scored outcome for this case
        out["error"] = f"assistant: {str(e)[:300]}"
        out["latency_ms"] = int((time.monotonic() - started) * 1000)
        return out
    out["latency_ms"] = int(ans.get("latency_ms") or (time.monotonic() - started) * 1000)
    out["provider"] = ans.get("provider")
    out["validated"] = bool(ans.get("validated"))
    gen_sql = ans.get("sql") or None
    out["generated_sql"] = gen_sql

    gold_res, gold_err = await _gold(ctx, case, run_as)
    if gold_err is not None:
        out["error"] = f"gold: {gold_err}"
        return out
    gen_res, gen_err = await run_read_only(ctx, gen_sql, user=run_as, catalog=case["catalog"], schema=case["schema"])
    if gen_err is not None:
        out["error"] = gen_err
        return out
    out["match"] = results_match(gold_res.columns, gold_res.rows, gen_res.columns, gen_res.rows)
    if not out["match"]:
        out["error"] = "result differs from gold"
    return out


class _NothingEvaluated(Exception):
    """Control flow: every case failed before any SQL was produced."""


def _now() -> datetime:
    return datetime.now(UTC)


async def _update_run(ctx: Any, run_id: str, **fields: Any) -> None:
    cols = ", ".join(f"{k} = %s" for k in fields)
    await ctx.db.execute(f"UPDATE nl2sql_eval_runs SET {cols} WHERE id = %s", *fields.values(), run_id)


async def execute_run(
    ctx: Any, run_id: str, *, run_as: str, asker: Asker, cases: list[dict[str, Any]]
) -> dict[str, Any]:
    """Score every case, persist per-case results as they finish, and publish run.finished exactly once."""
    started_at = _now()
    state, error = "succeeded", None
    results: list[dict[str, Any]] = []
    provider = model = None
    try:
        llm = ctx.registry.service("llm")
        if llm is not None:
            try:
                st = await llm.status()
                provider, model = st.get("provider"), st.get("model")
            except Exception:  # status is informational
                log.warning("llm status failed", exc_info=True)
        for case in cases:
            r = await score_case(ctx, case, asker, run_as)
            results.append(r)
            provider = provider or r.get("provider")
            await ctx.db.execute(
                "INSERT INTO nl2sql_eval_results (run_id, case_id, generated_sql, validated, match, error, latency_ms) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                run_id, r["case_id"], r["generated_sql"], r["validated"], r["match"], r["error"], r["latency_ms"],
            )
        total = len(results)
        if total and all((r["error"] or "").startswith("assistant:") for r in results):
            # the assistant never answered any case: nothing was evaluated, so report no accuracy
            await _update_run(ctx, run_id, provider=provider, model=model, total=total)
            state = "failed"
            error = ("Nothing was evaluated: " + results[0]["error"])[:500]
            raise _NothingEvaluated
        matched = sum(1 for r in results if r["match"])
        validated = sum(1 for r in results if r["validated"])
        lat = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
        await _update_run(
            ctx, run_id,
            provider=provider, model=model, total=total,
            accuracy=(matched / total) if total else 0.0,
            validated_rate=(validated / total) if total else 0.0,
            avg_latency_ms=(sum(lat) / len(lat)) if lat else 0.0,
        )
    except _NothingEvaluated:
        pass
    except Exception as e:
        log.exception("nl2sql_eval run %s failed", run_id)
        state, error = "failed", str(e)[:500]
    finished_at = _now()
    try:
        await _update_run(ctx, run_id, state=state, error=error, finished_at=finished_at)
    finally:
        await runs.finish(
            ctx, target_type=TARGET_TYPE, target_id=run_id, target_name="nl2sql_eval", run_id=run_id,
            state=state, trigger="manual", started_at=started_at, finished_at=finished_at, error=error, outputs=[],
        )
    return {"id": run_id, "state": state, "error": error, "results": results}

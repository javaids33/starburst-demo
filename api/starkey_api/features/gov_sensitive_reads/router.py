"""/api/v1/gov_sensitive_reads"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from starkey_api.core.context import Ctx
from starkey_api.core.deps import get_ctx, require_admin
from starkey_api.core.timeparse import parse_since

from .ingest import backfill, include_failed, reapply_tools

router = APIRouter()

_GROUPS = {
    "user": "COALESCE(user_name, '(unknown)')",
    "tool": "COALESCE(tool, 'other')",
    "column": "fqn || '.' || column_name",
    "day": "to_char((ts AT TIME ZONE 'UTC')::date, 'YYYY-MM-DD')",
}
GroupBy = Literal["user", "tool", "column", "day"]


def _t(value: str | None, default: datetime) -> datetime:
    if not value:
        return default
    try:
        return parse_since(value)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


def _where(
    frm: str | None, to: str | None, user: str | None, tool: str | None, fqn: str | None,
    column_name: str | None, sensitivity: str | None,
) -> tuple[str, list[Any], datetime, datetime]:
    now = datetime.now(UTC)
    t0 = _t(frm, now - timedelta(days=30))
    t1 = _t(to, now + timedelta(minutes=1))
    clauses, args = ["ts >= %s", "ts < %s"], [t0, t1]
    for col, val in (("user_name", user), ("tool", tool), ("fqn", fqn.lower() if fqn else None),
                     ("column_name", column_name.lower() if column_name else None), ("sensitivity", sensitivity)):
        if val:
            clauses.append(f"{col} = %s")
            args.append(val)
    return " AND ".join(clauses), args, t0, t1


def _iso(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in r.items()} for r in rows]


async def _summary(
    group_by: GroupBy = "user",
    frm: str | None = Query(None, alias="from"),
    to: str | None = None,
    user: str | None = None,
    tool: str | None = None,
    fqn: str | None = None,
    column_name: str | None = None,
    sensitivity: str | None = None,
    stack_by: Literal["tool", "user", "column"] | None = None,
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    where, args, t0, t1 = _where(frm, to, user, tool, fqn, column_name, sensitivity)
    key = _GROUPS[group_by]
    order = "key" if group_by == "day" else "rows_read DESC NULLS LAST, reads DESC, key"
    rows = await ctx.db.fetch(
        f"SELECT {key} AS key, count(*) AS reads, count(DISTINCT query_id) AS queries, "
        f"count(DISTINCT user_name) AS users, COALESCE(sum(rows_read), 0)::bigint AS rows_read, max(ts) AS last_read "
        f"FROM gov_sensitive_reads_reads WHERE {where} GROUP BY 1 ORDER BY {order}",
        *args,
    )
    totals = await ctx.db.fetchrow(
        "SELECT count(*) AS reads, count(DISTINCT query_id) AS queries, count(DISTINCT user_name) AS users, "
        f"COALESCE(sum(rows_read), 0)::bigint AS rows_read FROM gov_sensitive_reads_reads WHERE {where}",
        *args,
    )
    out: dict[str, Any] = {
        "group_by": group_by,
        "from": t0.isoformat(),
        "to": t1.isoformat(),
        "items": _iso(rows),
        "total": len(rows),
        "totals": totals or {"reads": 0, "queries": 0, "users": 0, "rows_read": 0},
    }
    if stack_by:  # per-key split of each group, e.g. reads/day stacked by tool
        out["stacks"] = await ctx.db.fetch(
            f"SELECT {key} AS key, {_GROUPS[stack_by]} AS stack, count(*) AS reads "
            f"FROM gov_sensitive_reads_reads WHERE {where} GROUP BY 1, 2 ORDER BY 1, 2",
            *args,
        )
    return out


router.add_api_route("/summary", _summary, methods=["GET"])


async def _reads(
    frm: str | None = Query(None, alias="from"),
    to: str | None = None,
    user: str | None = None,
    tool: str | None = None,
    fqn: str | None = None,
    column_name: str | None = None,
    sensitivity: str | None = None,
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    ctx: Ctx = Depends(get_ctx),
) -> dict[str, Any]:
    where, args, _, _ = _where(frm, to, user, tool, fqn, column_name, sensitivity)
    total = await ctx.db.fetchval(f"SELECT count(*) FROM gov_sensitive_reads_reads WHERE {where}", *args)
    rows = await ctx.db.fetch(
        f"SELECT * FROM gov_sensitive_reads_v WHERE {where} ORDER BY ts DESC, id DESC LIMIT %s OFFSET %s",
        *args, limit, offset,
    )
    return {"items": _iso(rows), "total": int(total or 0), "limit": limit, "offset": offset}


router.add_api_route("/reads", _reads, methods=["GET"])


# ------------------------------------------------------------------ client rules


class RuleBody(BaseModel):
    field: Literal["source", "user_agent", "client_tag"]
    pattern: str = Field(min_length=1, max_length=200)
    tool_name: str = Field(min_length=1, max_length=64)


async def _list_rules(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    rows = await ctx.db.fetch(
        "SELECT id, field, pattern, tool_name FROM gov_sensitive_reads_client_rules ORDER BY id"
    )
    return {"items": rows, "total": len(rows)}


async def _create_rule(body: RuleBody, ctx: Ctx = Depends(get_ctx), _: Any = Depends(require_admin)) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "INSERT INTO gov_sensitive_reads_client_rules (field, pattern, tool_name) VALUES (%s, %s, %s) "
        "ON CONFLICT (field, pattern) DO UPDATE SET tool_name = EXCLUDED.tool_name "
        "RETURNING id, field, pattern, tool_name",
        body.field, body.pattern, body.tool_name,
    )
    await reapply_tools(ctx.db)
    return row or {}


async def _update_rule(
    rule_id: int, body: RuleBody, ctx: Ctx = Depends(get_ctx), _: Any = Depends(require_admin)
) -> dict[str, Any]:
    row = await ctx.db.fetchrow(
        "UPDATE gov_sensitive_reads_client_rules SET field = %s, pattern = %s, tool_name = %s WHERE id = %s "
        "RETURNING id, field, pattern, tool_name",
        body.field, body.pattern, body.tool_name, rule_id,
    )
    if not row:
        raise HTTPException(404, "rule not found")
    await reapply_tools(ctx.db)
    return row


async def _delete_rule(rule_id: int, ctx: Ctx = Depends(get_ctx), _: Any = Depends(require_admin)) -> dict[str, Any]:
    n = await ctx.db.execute("DELETE FROM gov_sensitive_reads_client_rules WHERE id = %s", rule_id)
    if not n:
        raise HTTPException(404, "rule not found")
    await reapply_tools(ctx.db)
    return {"deleted": rule_id}


router.add_api_route("/client-rules", _list_rules, methods=["GET"])
router.add_api_route("/client-rules/", _list_rules, methods=["GET"], include_in_schema=False)
router.add_api_route("/client-rules", _create_rule, methods=["POST"], status_code=201)
router.add_api_route("/client-rules/", _create_rule, methods=["POST"], status_code=201, include_in_schema=False)
router.add_api_route("/client-rules/{rule_id}", _update_rule, methods=["PUT"])
router.add_api_route("/client-rules/{rule_id}", _delete_rule, methods=["DELETE"])


# ------------------------------------------------------------------ backfill and settings


async def _backfill(
    fqn: str | None = None,
    days: int = Query(30, ge=1, le=365),
    ctx: Ctx = Depends(get_ctx),
    _: Any = Depends(require_admin),
) -> dict[str, Any]:
    return {"fqn": fqn.lower() if fqn else None, "days": days, **await backfill(ctx, fqn, days)}


router.add_api_route("/backfill", _backfill, methods=["POST"])


class SettingsBody(BaseModel):
    include_failed: bool


async def _get_settings(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    return {"include_failed": await include_failed(ctx.db)}


async def _put_settings(
    body: SettingsBody, ctx: Ctx = Depends(get_ctx), _: Any = Depends(require_admin)
) -> dict[str, Any]:
    await ctx.db.execute(
        "INSERT INTO gov_sensitive_reads_settings (key, value) VALUES ('include_failed', %s) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
        "true" if body.include_failed else "false",
    )
    return {"include_failed": body.include_failed}


router.add_api_route("/settings", _get_settings, methods=["GET"])
router.add_api_route("/settings", _put_settings, methods=["PUT"])

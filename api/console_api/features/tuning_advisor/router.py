"""/api/v1/tuning_advisor: findings list, run, dismiss, apply (allowlisted maintenance only)."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from console_api.core import sqlsafe
from console_api.core.context import Ctx
from console_api.core.deps import get_ctx, require_admin

from .worker import DEFAULT_WINDOW_H, run_rules

router = APIRouter(tags=["tuning_advisor"])

STATUSES = ("open", "dismissed", "applied")
COLS = (
    "id, rule_id, severity, scope_type, scope_name, title, recommendation, evidence, suggested_change, "
    "status, first_seen, last_seen"
)
MIN_EXPIRE_DAYS = 7

_TABLE = r'((?:"[^"]+"|[A-Za-z_][A-Za-z0-9_]*)(?:\.(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_]*)){2})'
_OPTIMIZE_RE = re.compile(rf"^ALTER TABLE {_TABLE} EXECUTE optimize;?$", re.I)
_EXPIRE_RE = re.compile(
    rf"^ALTER TABLE {_TABLE} EXECUTE expire_snapshots\(\s*retention_threshold\s*=>\s*'(\d+)([dh])'\s*\);?$", re.I
)


def allowlisted(sql: str | None) -> bool:
    """Only ALTER TABLE .. EXECUTE optimize and expire_snapshots with retention >= 7d are auto-applied."""
    if not sql:
        return False
    s = sql.strip()
    m = _OPTIMIZE_RE.match(s)
    if m:
        return _idents_ok(m.group(1))
    m = _EXPIRE_RE.match(s)
    if m:
        days = int(m.group(2)) / (24 if m.group(3).lower() == "h" else 1)
        return days >= MIN_EXPIRE_DAYS and _idents_ok(m.group(1))
    return False


def _idents_ok(table: str) -> bool:
    try:
        for p in table.split("."):
            sqlsafe.validate_ident(p.strip('"'))
    except ValueError:
        return False
    return True


def copy_sql(finding: dict[str, Any]) -> str | None:
    """SQL the operator can copy for a change that is not auto-applied."""
    ch = finding.get("suggested_change") or {}
    if ch.get("sql"):
        return str(ch["sql"])
    if ch.get("kind") == "session_property" and ch.get("name") and ch.get("to") is not None:
        return f"SET SESSION {ch['name']} = '{ch['to']}'"
    return None


async def _get(ctx: Ctx, fid: int) -> dict[str, Any]:
    row = await ctx.db.fetchrow(f"SELECT {COLS} FROM tuning_advisor_findings WHERE id = %s", fid)
    if not row:
        raise HTTPException(404, f"finding {fid} not found")
    return row


@router.get("/findings")
async def list_findings(status: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    if status is not None and status not in STATUSES:
        raise HTTPException(400, f"status must be one of {', '.join(STATUSES)}")
    where, args = ("WHERE status = %s", (status,)) if status else ("", ())
    rows = await ctx.db.fetch(
        f"SELECT {COLS} FROM tuning_advisor_findings {where} "
        "ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, last_seen DESC",
        *args,
    )
    return {"items": rows, "total": len(rows)}


@router.post("/run")
async def run_now(window_hours: float = DEFAULT_WINDOW_H, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    if window_hours <= 0 or window_hours > 24 * 30:
        raise HTTPException(400, "window_hours must be in (0, 720]")
    return await run_rules(ctx, window_hours)


@router.post("/findings/{fid}/dismiss")
async def dismiss(fid: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    f = await _get(ctx, fid)
    await ctx.db.execute(
        "UPDATE tuning_advisor_findings SET status = 'dismissed', baseline_severity = severity WHERE id = %s", fid
    )
    return {**f, "status": "dismissed"}


@router.post("/findings/{fid}/apply")
async def apply(fid: int, user: str = Depends(require_admin), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
    f = await _get(ctx, fid)
    sql = (f.get("suggested_change") or {}).get("sql")
    if not allowlisted(sql):
        raise HTTPException(
            400,
            detail={
                "message": "this change cannot be applied automatically; run the SQL below yourself",
                "sql": copy_sql(f),
            },
        )
    res = await ctx.trino.execute(str(sql), user=str(user), source="console-tuning_advisor")
    if res.error:
        raise HTTPException(502, detail={"message": res.error.message, "sql": sql})
    await ctx.db.execute(
        "UPDATE tuning_advisor_findings SET status = 'applied', baseline_severity = severity WHERE id = %s", fid
    )
    return {**f, "status": "applied", "query_id": res.query_id}
